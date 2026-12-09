# Deal Terms Extractor

A small Python tool that downloads public biotech / pharma merger agreements from
SEC EDGAR, extracts key deal terms into a table, and measures how accurate the
extraction is against a hand-checked set.

This is a research tool, not legal advice. Its purpose is to show honestly where
automated extraction works and where it fails.

**Status: Milestone 2 of 5** - fetching, cleaning and splitting agreements works,
and AI extraction with quote checking is built for three fields (price per share,
target termination fee, reverse termination fee). The regex baseline, the other
fields, evaluation and metrics are not built yet.

## Setup

1. Install Python 3.11 or newer.
2. In this folder, create a virtual environment and install the libraries:

   ```
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```

3. Copy `.env.example` to `.env` and fill in:
   - `SEC_USER_AGENT` - your name and email. EDGAR requires this on every request.
   - `ANTHROPIC_API_KEY` - needed only for the AI extraction step.

   `.env` is ignored by git.

## Run

```
.venv\Scripts\python run.py                 # every deal in deals.csv
.venv\Scripts\python run.py --deal seagen   # only deals whose name contains "seagen"
.venv\Scripts\python run.py --no-ai         # fetch, clean and split only (costs nothing)
.venv\Scripts\python run.py --refresh-ai    # ignore saved AI answers and ask again
```

For each deal this writes:

- `data/clean/<deal>.txt` - the agreement as plain text, one paragraph per line
- `data/clean/<deal>.sections.json` - the section map: every article, section
  and annex, with where it starts and ends in the text, plus any warnings
- `output/<deal>.json` - each extracted field with its value, supporting quote,
  section, status and the result of the quote checks
- `output/api_usage_log.csv` - tokens and cost of every AI call

## How an answer gets its status

Each field ends up as `found`, `not_found` or `uncertain`.

1. The AI answers using only the sections sent to it, and must give a verbatim quote.
2. Plain code then checks the answer. A `found` answer is downgraded to
   `uncertain` if the quote is not in the agreement, or if the answer is a number
   that does not appear in the quote.

These checks prove a quote is real. They cannot prove the AI chose the right
clause; only the hand-checked gold set can show that.

## What each file does

| File | Plain-English description |
|---|---|
| `deals.csv` | The list of deals, maintained by hand. `filing_url_or_cik` is either a direct link to the agreement or the company's EDGAR number (CIK). `equity_value_usd` is filled in by hand because the agreement does not state it. |
| `data/gold.csv` | Hand-checked correct answers, used later to score the tool. |
| `run.py` | Runs the whole pipeline on `deals.csv` and prints a short report per deal. |
| `src/fetch.py` | Downloads the agreement from EDGAR. If only a CIK is given, it looks through the company's filings around the announcement date for an Exhibit 2.1. Every download is cached in `data/raw/` so nothing is fetched twice, and requests are spaced out to respect EDGAR's rate limit. |
| `src/clean.py` | Strips the HTML and puts each paragraph on its own line. Removes page numbers and repeated "Table of Contents" headers, but otherwise leaves the wording untouched so quotes can be checked against it later. |
| `src/chunk.py` | Splits the text by article and section, skipping the table of contents, and keeps annexes and exhibits as separate pieces. Also flags documents that are not a standard US merger agreement (for example an Irish scheme of arrangement) and warns when the section numbering has gaps. |
| `src/locate.py` | For each field, searches the section map for tell-tale phrases and picks the sections worth sending to the AI. Long sections are cut down to the paragraphs that mention the term. |
| `src/extract_ai.py` | Sends those sections to Claude with one precise question per field and requires the answer in a fixed shape. Saves every answer so a repeat run costs nothing, and logs token use and cost. |
| `src/verify.py` | Checks each quote against the agreement text without using AI, and downgrades answers that fail. |
| `.env.example` | Template for the private settings file `.env`. |

## Known limits so far

- The AI only sees the sections `locate.py` selects. If the search phrases miss
  a term (as they first did for the Irish "Reverse Termination Payment"), the
  AI never sees it and the field comes back `not_found`.
- The extraction model does not accept a temperature setting, so "low
  temperature" from the original plan is replaced by a fixed answer shape and
  saved answers.
- If the main model declines a request, a fallback model may answer. The model
  that answered is recorded with each field.
- Extra EX-2.x exhibits are added to the end of the text as one unsplit piece.
- Tested on three agreements only.
