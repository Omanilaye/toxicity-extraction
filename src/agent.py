"""Step 7 (bonus): the same extraction as an agent with tools instead of the full text.

The model never sees the whole paper. It gets three tools:
  search_paper(query)  keyword search over text chunks (a very small RAG)
  get_table(i)         table i as Markdown
  save_record(...)     validates one record against ToxRecord and stores it
and runs in a loop until it stops calling tools, capped at MAX_STEPS model calls.
Every tool call is logged to outputs/agent_log.jsonl.

Writes outputs/extraction_agent.json (same format as extraction.json), so you can run:
  python src/verify.py  outputs/extraction_agent.json
  python src/compare.py outputs/extraction_agent.json

Run from the project root:  python src/agent.py
"""

import json
import re
import sys
from pathlib import Path

import anthropic
from dotenv import load_dotenv
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from schema import ToxRecord  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "outputs"
MODEL = "claude-opus-5-5"
MAX_STEPS = 15

# ---------------------------------------------------------------- tools


def load_chunks() -> list[dict]:
    """Split paper_pages.md into paragraph chunks, remembering which page each is on."""
    chunks, page = [], None
    for block in re.split(r"\n\s*\n", (OUT / "paper_pages.md").read_text(encoding="utf-8")):
        m = re.match(r"<!-- page (\d+) -->", block.strip())
        if m:
            page = int(m.group(1))
            continue
        if block.strip():
            chunks.append({"id": len(chunks), "page": page, "text": block.strip()})
    return chunks


CHUNKS = load_chunks()
TABLES = sorted((OUT / "tables").glob("table_*.md"), key=lambda p: int(re.findall(r"\d+", p.stem)[0]))
RECORDS: list[ToxRecord] = []


def search_paper(query: str, k: int = 5) -> str:
    """Rank chunks by how many query words they contain (case-insensitive)."""
    terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 1]
    scored = []
    for c in CHUNKS:
        low = c["text"].lower()
        score = sum(low.count(t) for t in terms)
        if score:
            scored.append((score, c))
    scored.sort(key=lambda x: -x[0])
    if not scored:
        return "No matching chunks."
    return "\n\n".join(f"[chunk {c['id']}, page {c['page']}]\n{c['text']}" for _, c in scored[:k])


def get_table(i: int) -> str:
    if not 1 <= i <= len(TABLES):
        raise ValueError(f"No table {i}. The paper has tables 1 to {len(TABLES)}.")
    return TABLES[i - 1].read_text(encoding="utf-8")


def save_record(**fields) -> str:
    rec = ToxRecord(**fields)  # raises ValidationError on bad input
    RECORDS.append(rec)
    return f"Saved record #{len(RECORDS)}: {rec.chemical} {rec.endpoint} = {rec.value:g} {rec.unit}."


TOOL_FUNCS = {"search_paper": search_paper, "get_table": get_table, "save_record": save_record}

TOOL_SCHEMAS = [
    {
        "name": "search_paper",
        "description": "Keyword search over the paper's text. Returns up to 5 matching paragraphs with "
                       "their chunk id and page number. Matching is by word overlap, not meaning, so use "
                       "the words the paper itself would use (e.g. 'EC50 Daphnia 48 h').",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Keywords to search for."}},
            "required": ["query"],
        },
    },
    {
        "name": "get_table",
        "description": f"Return table i (1 to {len(TABLES)}) as a Markdown table.",
        "input_schema": {
            "type": "object",
            "properties": {"i": {"type": "integer", "description": "Table number, starting at 1."}},
            "required": ["i"],
        },
    },
    {
        "name": "save_record",
        "description": "Save one toxicity result. Validated against the schema; on error you get the "
                       "message back and can retry. Call once per value; several calls per turn are fine.",
        "input_schema": ToxRecord.model_json_schema(),
    },
]

SYSTEM = f"""You extract ecotoxicity results from one scientific paper. You cannot see the paper
directly; use the tools. The paper has {len(TABLES)} tables.

Goal: save every toxicity result (EC50, LC50, NOEC, LOEC, EC10 ...) that the paper reports from
its own experiments, one save_record call per value. If a table reports the same endpoint under
several test conditions, save one record per condition and fill test_condition.

Rules:
- evidence_quote must be copied verbatim from a tool result: the exact sentence or table row
  (including the | separators). Do not fix typos or spacing.
- page: from the chunk's page number, or the table's page if you can tell.
- Use null for anything the paper does not state. Do not convert units.
- You have about {MAX_STEPS} turns. Make several tool calls per turn where you can.
- When everything is saved, reply with a one-line summary and no tool calls."""

# ---------------------------------------------------------------- loop


def run_tool(name: str, args: dict) -> tuple[str, bool]:
    """Returns (output, is_error). Errors go back to the model instead of crashing the loop."""
    try:
        return str(TOOL_FUNCS[name](**args)), False
    except KeyError:
        return f"Unknown tool: {name}", True
    except (ValidationError, ValueError, TypeError) as e:
        return f"Error: {e}", True


def main() -> None:
    load_dotenv(ROOT / ".env")
    client = anthropic.Anthropic()
    log_path = OUT / "agent_log.jsonl"
    log = log_path.open("w", encoding="utf-8")

    messages = [{"role": "user", "content": "Extract all toxicity results from the paper."}]
    usage = {"input": 0, "output": 0, "cache_read": 0}
    finished = False

    for step in range(1, MAX_STEPS + 1):
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            output_config={"effort": "high"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            cache_control={"type": "ephemeral"},  # the growing history is re-sent each step; cache it
            system=SYSTEM,
            tools=TOOL_SCHEMAS,
            messages=messages,
        )
        usage["input"] += response.usage.input_tokens
        usage["output"] += response.usage.output_tokens
        usage["cache_read"] += response.usage.cache_read_input_tokens or 0
        usage["cache_write"] = usage.get("cache_write", 0) + (response.usage.cache_creation_input_tokens or 0)

        # Append the full content (thinking blocks included) unchanged.
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "refusal":
            print(f"Step {step}: model declined: {response.stop_details}")
            break
        if response.stop_reason == "end_turn":
            text = " ".join(b.text for b in response.content if b.type == "text")
            print(f"Step {step}: done. {text}")
            log.write(json.dumps({"step": step, "done": True, "text": text}) + "\n")
            finished = True
            break
        if response.stop_reason == "max_tokens":
            print(f"Step {step}: hit max_tokens; stopping.")
            break

        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            output, is_error = run_tool(block.name, block.input)
            short = output if len(output) < 120 else output[:117] + "..."
            print(f"Step {step}: {block.name}({json.dumps(block.input)[:80]}) -> {'ERROR ' if is_error else ''}{short}")
            log.write(json.dumps({"step": step, "tool": block.name, "args": block.input,
                                  "is_error": is_error, "output": output}) + "\n")
            results.append({"type": "tool_result", "tool_use_id": block.id,
                            "content": output, "is_error": is_error})
        messages.append({"role": "user", "content": results})  # all results in one message

    if not finished:
        print(f"Stopped after {MAX_STEPS} steps (cap) without the model saying it was done.")
    log.close()

    (OUT / "extraction_agent.json").write_text(json.dumps({
        "meta": {"model": MODEL, "steps": step, "finished": finished, "usage": usage},
        "records": [r.model_dump() for r in RECORDS],
    }, indent=2), encoding="utf-8")

    # Opus 5.5: $4/M input, $5/M cache write (1.25x), $0.20/M cache read, $20/M output
    cost = (usage["input"] * 4 + usage.get("cache_write", 0) * 5 + usage["cache_read"] * 0.2
            + usage["output"] * 20) / 1e6
    print(f"\n{len(RECORDS)} records in {step} steps -> outputs/extraction_agent.json")
    print(f"Tokens: {usage['input']} in + {usage['cache_read']} cached / {usage['output']} out (about ${cost:.3f})")
    print(f"Log: {log_path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
