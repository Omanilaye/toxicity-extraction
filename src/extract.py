"""Step 4: extract toxicity records with one Claude call + structured outputs.

Reads  outputs/paper_pages.md  (from src/parse_pdf.py)
Writes outputs/extraction.json  (validated records + model/usage metadata)

Run from the project root:  python src/extract.py
Needs ANTHROPIC_API_KEY in .env.
"""

import json
import sys
from pathlib import Path

import anthropic
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from schema import Extraction  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PAPER = ROOT / "outputs" / "paper_pages.md"
OUT = ROOT / "outputs" / "extraction.json"
MODEL = "claude-opus-5-5"

SYSTEM = """You extract ecotoxicity results from scientific papers into structured records.

Rules:
- Extract every toxicity result (EC50, LC50, NOEC, LOEC, EC10 ...) reported in the paper's own
  results: text and tables. Ignore values the paper only cites from other studies.
- One record per value. If a table reports the same endpoint under several test conditions
  (e.g. with different additives), make one record per condition and fill test_condition.
- evidence_quote must be copied verbatim from the text: the exact sentence, or the exact
  table row as it appears (including the | separators). Do not fix typos or spacing.
- page: the number from the nearest preceding <!-- page N --> marker.
- Use null for anything the paper does not state. Do not infer or convert units."""


def extract(paper_text: str) -> tuple[Extraction, dict]:
    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
    response = client.beta.messages.parse(
        model=MODEL,
        max_tokens=16000,
        output_config={"effort": "high"},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # if the request is declined, the API retries on a fallback model
        system=SYSTEM,
        messages=[{
            "role": "user",
            "content": f"<paper>\n{paper_text}\n</paper>\n\nExtract all toxicity results.",
        }],
        output_format=Extraction,
    )

    if response.stop_reason == "refusal":
        raise RuntimeError(f"Model declined the request: {response.stop_details}")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("Output was cut off at max_tokens; raise max_tokens and rerun.")

    meta = {
        "model": response.model,
        "request_id": response._request_id,
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
    }
    return response.parsed_output, meta


def main() -> None:
    load_dotenv(ROOT / ".env")
    paper_text = PAPER.read_text(encoding="utf-8")

    try:
        extraction, meta = extract(paper_text)
    except anthropic.AuthenticationError:
        sys.exit("Invalid or missing ANTHROPIC_API_KEY. Put it in .env.")
    except anthropic.RateLimitError:
        sys.exit("Rate limited. Wait a minute and try again.")
    except anthropic.APIStatusError as e:
        sys.exit(f"API error {e.status_code}: {e.message}")
    except anthropic.APIConnectionError:
        sys.exit("Network error. Check your internet connection.")

    OUT.write_text(
        json.dumps({"meta": meta, "records": [r.model_dump() for r in extraction.records]}, indent=2),
        encoding="utf-8",
    )

    cost = meta["input_tokens"] * 4 / 1e6 + meta["output_tokens"] * 20 / 1e6
    print(f"{len(extraction.records)} records -> {OUT.relative_to(ROOT)}")
    print(f"Tokens: {meta['input_tokens']} in / {meta['output_tokens']} out (about ${cost:.3f})")
    for r in extraction.records:
        cond = f" [{r.test_condition}]" if r.test_condition else ""
        print(f"  p{r.page}  {r.chemical:10} {r.endpoint} = {r.value:g} {r.unit}{cond}")


if __name__ == "__main__":
    main()
