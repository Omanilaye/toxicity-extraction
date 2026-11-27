# Toxicity extraction from a paper, checked against ECOTOX

A small pipeline that pulls toxicity values (EC50 ...) out of one scientific paper into JSON,
with a verbatim evidence quote for every value, checks those quotes in code, and compares the
result with the US EPA ECOTOX database.

**Result:** all 5 ECOTOX values found, 0 wrong, 0 missed. All 35 extracted values have evidence
in the text. The interesting parts are the failure cases, which are under [What went wrong](#what-went-wrong).

## Why and how I built this

I built this in a few days before my interview for the master's thesis on AI agents for extracting
ecotoxicity data at Knightec, to try the problem in practice on one real paper. I used Claude Code as a
coding assistant throughout. I chose the paper from ECOTOX, ran every step, checked the outputs
against the PDF and the ECOTOX records, and wrote up what failed.

## The paper

Nakajima, T., Kawai, H., Minami, Y., Takanashi, H., Ohki, A. (2012). *Effect of the Addition of
Chelators on the Acute Toxicity of Some Heavy Metals to Freshwater Organisms.*
J. Water Environ. Technol. 10(4), 375-386. [doi:10.2965/jwet.2012.375](https://doi.org/10.2965/jwet.2012.375)

12 pages, free on J-STAGE. ECOTOX reference 170005 lists 5 records for *Daphnia magna*: one
48 h immobilisation EC50 each for Cu, Zn, Pb, Cd and As. The paper's Table 3 also gives the same EC50s
measured with eight different chelators added: 35 values in total.

The PDF and the full parsed text are not in this repo because the paper is free to read
but not openly licensed. Download the PDF to `data/paper/paper.pdf` to run the pipeline.

## Pipeline

```
paper.pdf ──docling──> Markdown + tables ──Claude──> JSON records ──verify──> supported? ──compare──> ECOTOX
             step 1                        step 3 / 6               step 4                 step 5
```

| Step | Script | What it does |
|---|---|---|
| 1 | [`src/parse_pdf.py`](src/parse_pdf.py) | docling: PDF to Markdown (with page markers) and one CSV/Markdown file per table |
| 2 | [`src/schema.py`](src/schema.py) | Pydantic `ToxRecord`; `evidence_quote` is required, plus `test_condition` and confidence-interval fields |
| 3 | [`src/extract.py`](src/extract.py) | One Claude Opus 5.5 call with structured outputs, validated against the schema |
| 4 | [`src/verify.py`](src/verify.py) | Deterministic checks, no LLM: quote found in the text, value and CI are numbers in the quote, value sits in the right table column |
| 5 | [`src/compare.py`](src/compare.py) | Match to ECOTOX on metal + species + endpoint + duration after unit conversion; found / wrong / missed / extra |
| 6 | [`src/agent.py`](src/agent.py) | Bonus: the same task as a tool-using agent (`search_paper`, `get_table`, `save_record`), at most 15 steps, every call logged |
| 7 | [`src/memory_test.py`](src/memory_test.py) | Edit values in the text and rerun step 3: does the output follow the text or the model's memory? |

### Run it

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env        # then put your ANTHROPIC_API_KEY in .env

python src/parse_pdf.py            # ~1 GB of docling models on first run
python src/extract.py              # one API call, ~$0.25
python src/verify.py
python src/compare.py

python src/agent.py                # bonus, ~$0.50
python src/verify.py  outputs/extraction_agent.json
python src/compare.py outputs/extraction_agent.json
python src/memory_test.py          # ~$0.25
```

The ECOTOX answer key is `data/ecotox/ecotox.txt` (ECOTOX "Delimited" export, search: species
*Daphnia magna*, author `Nakajima,T.`).

## Results

### Against ECOTOX (step 5)

| Metal | Endpoint | Duration | ECOTOX (mg/L) | Extracted (mg/L) | Status |
|---|---|---|---|---|---|
| Cu | EC50 | 48 h | 0.0054 | 0.0054 | found |
| Zn | EC50 | 48 h | 0.55 | 0.55 | found |
| Pb | EC50 | 48 h | 0.40 | 0.40 | found |
| Cd | EC50 | 48 h | 0.008 | 0.008 | found |
| As | EC50 | 48 h | 2.3 | 2.3 | found |

Plus 30 **extra** values that are in the paper but not in ECOTOX (the EC50s with chelators). These are
correct: ECOTOX is not a complete answer key.

### Single call vs. agent (step 3 vs. step 6)

| | One call (step 3) | Agent (step 6) |
|---|---|---|
| Records | 35 | 35 (same values) |
| ECOTOX found | 5/5 | 5/5 |
| Supported by the text (strict check) | 35/35 | 34/35 |
| Page numbers | all filled | mostly empty |
| Model calls | 1 | 8 (42 tool calls) |
| Cost | ~$0.25 | ~$0.52 |

For a 12-page paper with one results table, the single call was cheaper and at least as good.

### Memory test (step 7)

| Edit to the text | Output |
|---|---|
| Cu control 0.0054 -> 0.0071 (sentence and table) | 0.0071, follows the text |
| Zn + EDTA 3.5 -> 7.1 (table) | 7.1, follows the text |
| Pb control: sentence says 0.71, table still says 0.40 | **two records**, 0.40 and 0.71, same condition, no warning |

No sign of the model answering from memory (though this paper is probably too obscure to be memorised).

### Strict vs. naive quote check (step 4)

A simple check would test `quote in text` and `str(value) in quote`. With four errors planted in a copy of the extraction:

| Planted error | Strict check | Naive check |
|---|---|---|
| Zn + EDTA given Pb's value from the same row | caught (wrong column) | **missed** |
| Cd + IDA value `4` (row contains `4.4`) | caught (number not in quote) | **missed** |
| Invented quote | caught | caught |
| Value not in the cell | caught | caught |

## What went wrong

1. **docling garbled rotated text, and the check could not tell.** Table 3's row label came out
   as `l o r t n o C` (Control, reversed), a column header as `) I I ( n Z` (Zn(II)), and the
   arsenic cell as `3 . 2 2.3 (1.5 - 3.0)`. The model still read the right values. But a quote
   copied from garbled text also passes the "quote is in the text" check, because the check
   compares against the same garbled text. Evidence in the parsed text is not evidence that
   the parse was right.

2. **The checks were weaker than the model.** The naive substring check missed 2 of 4 planted
   errors: a table-row quote contains all five metals' values, so a value from the wrong column
   still "appears in the quote". Fixing it meant comparing numbers instead of substrings and
   finding the chemical's column (including headers docling had reversed). The strict check also
   caught a real case in the agent run: it quoted the arsenic sentence but took the confidence
   interval from the table.

3. **When the paper contradicts itself, nothing notices.** In the memory test the model saved
   both conflicting Pb values under the same condition, each with a valid quote. Both pass step 4,
   and step 5 quietly matches the one closest to ECOTOX. A related agent failure: its keyword
   search ranked the sentence "After 48 h of exposure" 10th–12th (only the top 5 are returned),
   so the agent never saw it, wrote that the paper doesn't state the duration, and assumed the guideline's
   48 h instead of returning null. The value happened to be right, but the reasoning was wrong.

Also: an author search in ECOTOX returned a record from a different paper (a co-author's), so the
answer key needed filtering by reference number too.

## What I would do next

- **Flag conflicts:** group records by (chemical, endpoint, duration, condition) and flag any
  group with more than one value, instead of letting the comparison pick one.
- **Check the parse, not only the quote:** cross-check table values against the running text
  where both exist, and flag table cells with odd tokens (single spaced letters, two numbers
  where one is expected).
- **Better retrieval for the agent:** BM25 or embeddings instead of word counts, and tell
  the agent when a search returned only weak matches, so it searches again instead of guessing.
- **Positional check for sentence quotes:** "...were 0.0054, 0.55, 0.40 ... respectively" is only
  checked for "number is present", not that the number belongs to that metal.
- **More papers:** one clean paper with one table is the easy case; tables split across pages,
  figures-only results and decimal commas are where this would break.
