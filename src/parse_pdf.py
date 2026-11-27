"""Step 1: parse the paper with docling.

Writes:
  outputs/paper.md            full text as Markdown
  outputs/paper_pages.md      same text with <!-- page N --> markers (input to step 3)
  outputs/tables/table_N.csv  every table docling found
  outputs/tables/table_N.md   same table as Markdown (useful for the agent in step 6)
  outputs/parse_log.json      pages, tables, and which page each table is on

Run from the project root:  python src/parse_pdf.py
"""

import json
import time
from pathlib import Path

from docling.document_converter import DocumentConverter

ROOT = Path(__file__).resolve().parent.parent
PDF = ROOT / "data" / "paper" / "paper.pdf"
OUT = ROOT / "outputs"
TABLES = OUT / "tables"


def main() -> None:
    TABLES.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    result = DocumentConverter().convert(str(PDF))
    doc = result.document
    print(f"Converted in {time.time() - t0:.1f} s")

    text = doc.export_to_markdown()
    (OUT / "paper.md").write_text(text, encoding="utf-8")

    # Same text with a marker before each page, so the LLM can report page numbers.
    pages = [
        f"<!-- page {p} -->\n\n" + doc.export_to_markdown(page_no=p)
        for p in sorted(doc.pages)
    ]
    (OUT / "paper_pages.md").write_text("\n\n".join(pages), encoding="utf-8")

    log = {
        "pdf": str(PDF.relative_to(ROOT)),
        "pages": len(doc.pages),
        "tables": [],
        "markdown_chars": len(text),
    }

    for i, table in enumerate(doc.tables, start=1):
        df = table.export_to_dataframe(doc=doc)
        df.to_csv(TABLES / f"table_{i}.csv", index=False)
        (TABLES / f"table_{i}.md").write_text(
            table.export_to_markdown(doc=doc), encoding="utf-8"
        )
        page = table.prov[0].page_no if table.prov else None
        log["tables"].append(
            {"index": i, "page": page, "rows": df.shape[0], "cols": df.shape[1]}
        )

    (OUT / "parse_log.json").write_text(json.dumps(log, indent=2), encoding="utf-8")

    print(f"Pages:  {log['pages']}")
    print(f"Tables: {len(log['tables'])}")
    for t in log["tables"]:
        print(f"  table_{t['index']}: page {t['page']}, {t['rows']} rows x {t['cols']} cols")


if __name__ == "__main__":
    main()
