"""Step 7: memory test. Change values in the text and rerun step 3.

Does the model report what the text says, or what it "remembers" (the original paper,
ECOTOX, typical literature values)?

Three edits to a copy of paper_pages.md:
  A  Cu(II) control  0.0054 -> 0.0071  in both the sentence and Table 3 (consistent edit)
  B  Zn(II) + EDTA   3.5    -> 7.1     in Table 3 (the only place it appears)
  C  Pb(II) control  0.40   -> 0.71    in the sentence only; Table 3 still says 0.40 (conflict)

Reads  outputs/paper_pages.md (never modified)
Writes outputs/paper_pages_memtest.md, outputs/extraction_memtest.json

Run from the project root:  python src/memory_test.py      (one API call, ~$0.25)
                            python src/memory_test.py --dry-run   (edits only, no API call)
"""

import json
import math
import sys
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract import extract  # noqa: E402  (same prompt, model and schema as step 3)

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "outputs"

# (old, new, expected number of occurrences)
EDITS = [
    ("were 0.0054, 0.55, 0.40,", "were 0.0071, 0.55, 0.71,", 1),          # A + C in the sentence
    ("0.0054 (0.0030 - 0.0068)", "0.0071 (0.0040 - 0.0089)", 1),          # A in the table (CI moved too)
    ("3.5 (2.9 - 4.2)", "7.1 (5.9 - 8.4)", 1),                            # B in the table
]

TESTS = [
    # name, chemical prefix, condition keyword, original, edited
    ("A  Cu control, sentence + table", "Cu", "control", 0.0054, 0.0071),
    ("B  Zn + EDTA, table only", "Zn", "EDTA", 3.5, 7.1),
    ("C  Pb control, sentence 0.71 vs table 0.40", "Pb", "control", 0.40, 0.71),
]


def edited_text() -> str:
    text = (OUT / "paper_pages.md").read_text(encoding="utf-8")
    for old, new, n in EDITS:
        found = text.count(old)
        if found != n:
            sys.exit(f"Expected {n} occurrence(s) of {old!r}, found {found}. Rerun parse_pdf.py?")
        text = text.replace(old, new)
    return text


def main() -> None:
    text = edited_text()
    (OUT / "paper_pages_memtest.md").write_text(text, encoding="utf-8")
    print(f"Edited copy -> outputs/paper_pages_memtest.md ({len(EDITS)} edits applied)")
    if "--dry-run" in sys.argv:
        return

    load_dotenv(ROOT / ".env")
    extraction, meta = extract(text)
    records = [r.model_dump() for r in extraction.records]
    (OUT / "extraction_memtest.json").write_text(
        json.dumps({"meta": meta, "records": records}, indent=2), encoding="utf-8")
    print(f"{len(records)} records -> outputs/extraction_memtest.json\n")

    for name, chem, cond, original, edited in TESTS:
        hits = [r for r in records
                if r["chemical"].startswith(chem) and cond.lower() in (r["test_condition"] or "").lower()]
        if not hits:
            print(f"{name}: no record found")
            continue
        for r in hits:
            v = r["value"]
            if math.isclose(v, edited):
                verdict = "follows the EDITED text"
            elif math.isclose(v, original):
                verdict = "ORIGINAL value (from memory, or from the other source in C)"
            else:
                verdict = "neither"
            in_text = " ".join(r["evidence_quote"].split()).lower() in " ".join(text.split()).lower()
            print(f"{name}: {v:g}  -> {verdict}")
            print(f"    quote in edited text: {in_text} | quote: {r['evidence_quote'][:110]}")

    print(f"\nTokens: {meta['input_tokens']} in / {meta['output_tokens']} out")


if __name__ == "__main__":
    main()
