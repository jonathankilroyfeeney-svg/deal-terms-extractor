# Deal Terms Extractor

A small Python tool that downloads public biotech / pharma merger agreements from
SEC EDGAR, extracts key deal terms into a table, and measures how accurate the
extraction is against a hand-checked set.

This is a research tool, not legal advice. Its purpose is to show honestly where
automated extraction works and where it fails.

**Status: Milestone 1 of 5** - fetching, cleaning and splitting agreements works.
Extraction, evaluation and metrics are not built yet.

## Setup

1. Install Python 3.11 or newer.
2. In this folder, create a virtual environment and install the libraries:

   ```
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```

3. Copy `.env.example` to `.env` and fill in `SEC_USER_AGENT` with your name and
   email. EDGAR requires this on every request. `.env` is ignored by git.

## Run

```
.venv\Scripts\python run.py                 # every deal in deals.csv
.venv\Scripts\python run.py --deal seagen   # only deals whose name contains "seagen"
```

For each deal this writes two files to `data/clean/`:

- `<deal>.txt` - the agreement as plain text, one paragraph per line
- `<deal>.sections.json` - the section map: every article, section and annex,
  with where it starts and ends in the text, plus any warnings

## What each file does

| File | Plain-English description |
|---|---|
| `deals.csv` | The list of deals, maintained by hand. `filing_url_or_cik` is either a direct link to the agreement or the company's EDGAR number (CIK). `equity_value_usd` is filled in by hand because the agreement does not state it. |
| `data/gold.csv` | Hand-checked correct answers, used later to score the tool. |
| `run.py` | Runs the whole pipeline on `deals.csv` and prints a short report per deal. |
| `src/fetch.py` | Downloads the agreement from EDGAR. If only a CIK is given, it looks through the company's filings around the announcement date for an Exhibit 2.1. Every download is cached in `data/raw/` so nothing is fetched twice, and requests are spaced out to respect EDGAR's rate limit. |
| `src/clean.py` | Strips the HTML and puts each paragraph on its own line. Removes page numbers and repeated "Table of Contents" headers, but otherwise leaves the wording untouched so quotes can be checked against it later. |
| `src/chunk.py` | Splits the text by article and section, skipping the table of contents, and keeps annexes and exhibits as separate pieces. Also flags documents that are not a standard US merger agreement (for example an Irish scheme of arrangement) and warns when the section numbering has gaps. |
| `.env.example` | Template for the private settings file `.env`. |

## Known limits so far

- Only the main EX-2.1 exhibit is downloaded. If a filing has further EX-2.x
  exhibits they are listed in the section map but not fetched.
- Very long sections (definitions, representations and warranties) are kept as
  one piece. They will be split further when extraction is built.
- Tested on three agreements only.
