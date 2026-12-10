# Deal Terms Extractor

A small Python tool that downloads public biotech / pharma merger agreements from
SEC EDGAR, extracts key deal terms into a table, and measures how accurate the
extraction is against a hand-checked set.

This is a research tool, not legal advice. Its purpose is to show honestly where
automated extraction works and where it fails.

**Status: all 5 milestones built.** Fetching, cleaning and splitting agreements;
AI extraction with quote checking for all 23 fields; a rules-only baseline for
the four numeric / date fields; `evaluate.py` to score both against the gold
set; and `report.py` for the metrics, the Excel workbook and the charts.

## Results so far, and how far to trust them

On the five deals in `deals.csv`, the AI extraction matched the hand-checked
gold set on 75 of 75 scored answers, and the rules-only baseline on 20 of 20.

This is **not a blind test**, and the figure should not be read as the tool's
accuracy on agreements it has never seen:

- The tool was built and adjusted on these same five deals.
- For four of the five deals the gold-set passages were located by the AI
  assistant in the full agreement text, then read off; only for Pfizer / Seagen
  were they located by hand. The `notes` column of `data/gold.csv` records the
  method for each deal.
- Three of the answers on the clinical / regulatory MAE carve-out were given
  after the relevant exception had been quoted to the person answering. Those
  cells are marked in the notes as not independent.
- List and free-text fields (fee triggers, MAE carve-out lists, closing
  conditions, extensions, forum, CVR milestones) are not yet in the gold set,
  so they are not scored.

A fair accuracy figure needs new deals, with the gold answers filled in before
the tool is run on them.

### Example output

One of the charts `report.py` produces from the extracted terms:

![Bar chart of target and reverse termination fees as a percentage of equity value for the five deals](docs/termination_fee_pct.png)

The fees come from the agreements. The equity values are typed in by hand from
deal announcements; the Pfizer / Seagen figure is an enterprise value and is
labelled as such. Amgen / Horizon has no fixed target fee (an expense
reimbursement capped at 1% instead) and Eli Lilly / Morphic has no reverse fee.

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
  section, status and the result of the quote checks; plus the rules-only
  baseline's answers under `regex_baseline`
- `output/api_usage_log.csv` - tokens and cost of every AI call

## Evaluate

```
.venv\Scripts\python evaluate.py
```

This compares `output/<deal>.json` with `data/gold.csv` and writes
`output/eval_report.md`: counts of correct answers per field for the AI and for
the rules-only baseline, then every mismatch with the quote and reasoning the
tool used.

Filling in `data/gold.csv`:

- Leave a cell blank if you have not answered it; write `not_found` if the
  agreement does not contain the term.
- Numbers as plain digits, dates as `YYYY-MM-DD`, lists separated by semicolons.
- Fill it in before looking at the tool's output, so your answers are independent.

Numbers, dates, fixed options and party names are scored automatically. Lists
and free text (carve-outs, conditions, triggers, summaries) cannot be scored
fairly by a program: the report shows them side by side, and you record your
verdict in `data/review.csv` (`deal_name,field,source,verdict`, where verdict is
`correct` or `wrong` and source is `ai`), then run `evaluate.py` again.

## Report: table, workbook and charts

```
.venv\Scripts\python report.py
```

Free to run (no AI calls). It writes:

- `output/deals_extracted.csv` - one row per deal: every value, its status, the metrics
- `output/deals_extracted.xlsx` - five sheets: **Terms** (fields down, deals across;
  yellow = uncertain, grey = not found), **Metrics**, **Evidence** (the quote,
  section and reasoning behind every value), **Rules vs AI**, and **Read me**
- `output/charts/` - deal structures, days from signing to outside date, and
  termination fees as a share of equity value

The metrics are: target and reverse termination fee as a % of equity value,
days from signing to the first outside date, the number of MAE carve-outs, and
whether there is a clinical / regulatory carve-out.

Two things to know:

- **Equity value is not in the agreement.** Type it into `deals.csv`
  (`equity_value_usd`, plain digits) from the press release or proxy statement.
  Until you do, the fee percentages are blank and the fee chart is skipped.
- If the only figure you can find is not a true equity value (for example an
  enterprise value), write what it is in the `equity_value_basis` column. The
  chart and the metric notes then label that deal.
- A metric is only calculated from values marked `found`. If an input is
  `uncertain` or `not_found`, the metric is left blank and the notes say why.

## How an answer gets its status

Each field ends up as `found`, `not_found` or `uncertain`.

1. The AI answers using only the sections sent to it, and must give a verbatim quote.
2. Plain code then checks the answer. A `found` answer is downgraded to
   `uncertain` if the quote is not in the agreement, or if the answer is a number
   or date that does not appear in the quote.
3. One exception: a "no" that rests on something being absent (for example "no
   CVR") has nothing to quote. It is accepted and marked `absence_answer`.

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
| `src/fields.py` | The codebook: every field the tool extracts, grouped into ten topics, with the search phrases and the exact question for each. Change what is extracted here. |
| `src/locate.py` | For each topic, searches the section map for that topic's phrases and picks the sections worth sending to the AI. Long sections are cut down to the paragraphs that mention the term. |
| `src/extract_ai.py` | Sends those sections to Claude with one question per topic and requires the answer in a fixed shape. Saves every answer so a repeat run costs nothing, and logs token use and cost. |
| `src/extract_regex.py` | The rules-only baseline. No AI: it finds a defined term such as "Termination Fee" or "Outside Date" and takes the nearest dollar amount or date. Covers price per share, both termination fees and the outside date. |
| `src/verify.py` | Checks each quote against the agreement text without using AI, and downgrades answers that fail. |
| `src/metrics.py` | Works out the derived numbers (fee percentages, days to outside date, carve-out counts) from the extracted terms. |
| `report.py` | Writes the CSV table, the formatted Excel workbook and the charts. |
| `evaluate.py` | Compares the tool's answers with `data/gold.csv` and writes `output/eval_report.md`. |
| `data/review.csv` | Optional. Your verdicts on list and free-text answers that a program cannot score. |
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
- The rules in the baseline were written after looking at the first three
  agreements, so its results on those three are not a blind test.
- Tested on five agreements only, all of which were used while building the tool.

## Licence

MIT. See `LICENSE`. The merger agreements themselves are public SEC filings and
are not included in this repository; the tool downloads them from EDGAR.
