"""Step 4: check every extracted record against the parsed text. No LLM involved.

Three checks per record:
  1. quote_found     the evidence_quote occurs in paper.md or one of the table .md files
  2. value_in_quote  the value is one of the numbers in the quote (number match, not substring)
  3. column_ok       for table-row quotes: the value sits in the column for that chemical

Also reports a naive substring check, to show what it misses.

Reads  outputs/paper.md, outputs/tables/*.md, outputs/extraction.json
Writes outputs/verification.csv

Run from the project root:  python src/verify.py [path/to/extraction.json]
"""

import json
import math
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "outputs"

# 1,234 is ambiguous; this paper has none, so treat a comma between digits as a decimal comma (2,4 -> 2.4).
NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)?")


def normalise(s: str) -> str:
    """Lowercase, collapse whitespace, and drop padding inside Markdown table cells."""
    s = " ".join(s.split()).lower()
    return re.sub(r"\s*\|\s*", "|", s)


def numbers(s: str) -> list[float]:
    return [float(m.replace(",", ".")) for m in NUMBER.findall(s)]


def has_number(s: str, value: float) -> bool:
    return any(math.isclose(n, value, rel_tol=1e-9, abs_tol=1e-12) for n in numbers(s))


def chem_key(s: str) -> str:
    """'Cu(II)' -> 'cu(ii)'; also strips spaces so docling's ') I I ( n Z' -> ')ii(nz'."""
    return re.sub(r"\s+", "", s).lower()


def split_row(row: str) -> list[str]:
    return [c.strip() for c in row.strip().strip("|").split("|")]


def find_table_row(quote: str, tables: dict[str, list[str]]) -> tuple[list[str], list[str]] | None:
    """Return (header cells, row cells) of the table row that matches the quote."""
    q = normalise(quote)
    for lines in tables.values():
        rows = [l for l in lines if l.strip().startswith("|")]
        if len(rows) < 3:
            continue
        header = split_row(rows[0])
        for row in rows[2:]:  # rows[1] is the |---| separator
            if q.strip("|") and q.strip("|") in normalise(row):
                return header, split_row(row)
    return None


def column_check(rec: dict, tables: dict[str, list[str]]) -> str:
    """'ok', 'wrong_column', 'no_column' (chemical not in header), or '' (not a table quote)."""
    if "|" not in rec["evidence_quote"]:
        return ""
    hit = find_table_row(rec["evidence_quote"], tables)
    if hit is None:
        return "no_column"
    header, cells = hit
    key = chem_key(rec["chemical"])
    for i, h in enumerate(header):
        hk = chem_key(h)
        # docling reversed some rotated header text, so accept the header read backwards too.
        if i < len(cells) and (key in hk or key in hk[::-1]):
            cell_numbers = numbers(cells[i])
            # The point estimate is the last number before the "(" of the confidence interval.
            point = numbers(cells[i].split("(")[0])
            target = point[-1] if point else (cell_numbers[0] if cell_numbers else None)
            if target is not None and math.isclose(target, rec["value"], rel_tol=1e-9):
                return "ok"
            return "wrong_column"
    return "no_column"


def naive_check(rec: dict, source: str) -> bool:
    """Naive check: the quote is a substring of the text and str(value) is a substring of the quote."""
    def norm(s: str) -> str:
        return " ".join(s.split()).lower()
    quote = norm(rec["evidence_quote"])
    value = rec["value"]
    return quote in norm(source) and any(v in quote for v in {f"{value:g}", str(value)})


def main() -> None:
    extraction_path = Path(sys.argv[1]) if len(sys.argv) > 1 else OUT / "extraction.json"
    # extraction_agent.json -> verification_agent.csv
    out_csv = OUT / f"verification{extraction_path.stem.removeprefix('extraction')}.csv"
    records = json.loads(extraction_path.read_text(encoding="utf-8"))["records"]

    paper = (OUT / "paper.md").read_text(encoding="utf-8")
    tables = {
        p.name: p.read_text(encoding="utf-8").splitlines()
        for p in sorted((OUT / "tables").glob("table_*.md"))
    }
    sources = [normalise(paper)] + [normalise("\n".join(t)) for t in tables.values()]

    rows = []
    for i, rec in enumerate(records):
        q = normalise(rec["evidence_quote"])
        quote_found = any(q in s for s in sources)
        value_ok = has_number(rec["evidence_quote"], rec["value"])
        ci_ok = all(
            rec[k] is None or has_number(rec["evidence_quote"], rec[k]) for k in ("ci_lower", "ci_upper")
        )
        column = column_check(rec, tables)

        reasons = []
        if not quote_found:
            reasons.append("quote not in text")
        if not value_ok:
            reasons.append("value not in quote")
        if not ci_ok:
            reasons.append("CI not in quote")
        if column == "wrong_column":
            reasons.append("value not in this chemical's column")
        if column == "no_column":
            reasons.append("chemical column not found")

        rows.append({
            "i": i,
            "chemical": rec["chemical"],
            "test_condition": rec["test_condition"],
            "endpoint": rec["endpoint"],
            "value": rec["value"],
            "quote_found": quote_found,
            "value_in_quote": value_ok,
            "ci_in_quote": ci_ok,
            "column": column or "n/a",
            "supported": not reasons,
            "naive_supported": naive_check(rec, paper),
            "reason": "; ".join(reasons),
        })

    df = pd.DataFrame(rows)
    df.to_csv(out_csv, index=False)

    n = len(df)
    print(f"{df.supported.sum()} of {n} records supported by the text (strict check)")
    print(f"{df.naive_supported.sum()} of {n} pass the naive substring check")
    print(f"  quote found:     {df.quote_found.sum()}/{n}")
    print(f"  value in quote:  {df.value_in_quote.sum()}/{n}")
    print(f"  CI in quote:     {df.ci_in_quote.sum()}/{n}")
    print(f"  column check:    {(df.column == 'ok').sum()} ok, {(df.column == 'wrong_column').sum()} wrong, "
          f"{(df.column == 'no_column').sum()} not found, {(df.column == 'n/a').sum()} not a table row")

    bad = df[~df.supported]
    if len(bad):
        print("\nUnsupported:")
        for _, r in bad.iterrows():
            print(f"  #{r.i} {r.chemical} {r.endpoint}={r.value:g} [{r.test_condition}]: {r.reason}")
    disagree = df[df.supported != df.naive_supported]
    if len(disagree):
        print("\nStrict and naive checks disagree on:")
        for _, r in disagree.iterrows():
            print(f"  #{r.i} {r.chemical}={r.value:g}: strict={r.supported}, naive={r.naive_supported}")
    print(f"\n-> {out_csv.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
