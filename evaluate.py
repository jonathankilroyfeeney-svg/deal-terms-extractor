"""
evaluate.py - compare the tool's answers with the hand-checked gold set.

What it does, in plain English:
  Reads data/gold.csv (your answers) and output/<deal>.json (the tool's
  answers, from run.py), compares them field by field, and writes
  output/eval_report.md.

How each kind of field is scored:
  number, date        must be equal
  enum, yes/no        must be the same option
  short text (names)  must be nearly the same wording ("Pfizer Inc." = "Pfizer Inc")
  lists, long text    CANNOT be scored by a program. They are shown side by side
                      as "needs review". You record your verdict in
                      data/review.csv and run this again.

Rules:
  - A blank gold cell is skipped (you have not answered it yet).
  - "not_found" in gold means the agreement does not contain the term. The tool
    is correct only if it also gave no value.
  - Results are reported as counts (4 of 5), not percentages: the gold set is small.

Usage:
  python evaluate.py
"""

import argparse
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from rapidfuzz import fuzz

from src.fields import all_fields

PROJECT_DIR = Path(__file__).resolve().parent
GOLD_FILE = PROJECT_DIR / "data" / "gold.csv"
REVIEW_FILE = PROJECT_DIR / "data" / "review.csv"
OUTPUT_DIR = PROJECT_DIR / "output"
REPORT_FILE = OUTPUT_DIR / "eval_report.md"

# Text fields short enough to compare automatically. Other text fields need a human.
SHORT_TEXT_FIELDS = {"acquirer", "merger_sub", "target", "governing_law", "forum"}
NAME_MATCH_SCORE = 85    # out of 100, for short text
ITEM_MATCH_SCORE = 70    # out of 100, for "is this gold list item covered?"
DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%d %B %Y", "%B %d, %Y", "%d %b %Y"]


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def is_blank(value):
    return value is None or value == [] or str(value).strip() == ""


def parse_number(text):
    """'1,646,000,000' or '$229.00' -> a number. None if it is not a number."""
    try:
        return float(re.sub(r"[,$\s]|USD|US", "", str(text)))
    except ValueError:
        return None


def parse_date(text):
    """Accept several date layouts (Excel likes to change them). Returns YYYY-MM-DD or None."""
    for layout in DATE_FORMATS:
        try:
            return datetime.strptime(str(text).strip(), layout).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def simplify(text):
    """Lower case, no punctuation: for comparing names."""
    return re.sub(r"[^a-z0-9 ]", " ", str(text).lower()).strip()


def compare(field_name, spec, gold_text, tool_value):
    """
    Compare one gold cell with one tool value.
    Returns (verdict, note). Verdict is one of:
      correct, wrong, missed (gold has an answer, tool has none),
      invented (gold says not_found, tool gave an answer), needs_review.
    """
    gold_text = gold_text.strip()
    kind = spec["kind"]

    if gold_text.lower() == "not_found":
        return ("correct", "") if is_blank(tool_value) else ("invented", "Gold says the agreement has no such term")
    if is_blank(tool_value):
        return "missed", "The tool gave no value"

    if kind == "number":
        gold_number = parse_number(gold_text)
        if gold_number is None:
            return "needs_review", "Gold value is not a plain number"
        same = abs(gold_number - float(tool_value)) <= 0.005
        return ("correct" if same else "wrong"), ""

    if kind == "date":
        gold_date = parse_date(gold_text)
        if gold_date is None:
            return "needs_review", "Gold date could not be read; use YYYY-MM-DD"
        return ("correct" if gold_date == tool_value else "wrong"), ""

    if kind in ("enum", "yes_no"):
        return ("correct" if simplify(gold_text) == simplify(tool_value) else "wrong"), ""

    if kind == "text" and field_name in SHORT_TEXT_FIELDS:
        score = fuzz.token_set_ratio(simplify(gold_text), simplify(tool_value))
        return ("correct" if score >= NAME_MATCH_SCORE else "wrong"), f"wording similarity {score:.0f}/100"

    if kind == "list":
        gold_items = [item.strip() for item in gold_text.split(";") if item.strip()]
        covered = sum(1 for item in gold_items
                      if any(fuzz.token_set_ratio(simplify(item), simplify(t)) >= ITEM_MATCH_SCORE for t in tool_value))
        return "needs_review", (f"gold has {len(gold_items)} items, tool has {len(tool_value)}; "
                                f"roughly {covered} of the gold items have a similar tool item (indication only)")

    return "needs_review", "Free text: compare by reading"


def load_reviews():
    """Your verdicts on needs-review items: data/review.csv with deal_name, field, source, verdict."""
    reviews = {}
    if REVIEW_FILE.exists():
        with open(REVIEW_FILE, newline="", encoding="utf-8-sig") as handle:
            for row in csv.DictReader(handle):
                verdict = (row.get("verdict") or "").strip().lower()
                if verdict in ("correct", "wrong"):
                    reviews[(row["deal_name"].strip(), row["field"].strip(), (row.get("source") or "ai").strip())] = verdict
    return reviews


def show(value):
    if is_blank(value):
        return "(none)"
    if isinstance(value, list):
        return "; ".join(value)
    if isinstance(value, float) and value.is_integer():
        return f"{int(value):,}"
    return str(value)


def main():
    global GOLD_FILE, REVIEW_FILE, REPORT_FILE
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    # Optional: point at different files (used for testing without touching the real gold set).
    parser = argparse.ArgumentParser(description="Compare the tool's output with the gold set")
    parser.add_argument("--gold", help="gold file to use instead of data/gold.csv")
    parser.add_argument("--review", help="review file to use instead of data/review.csv")
    parser.add_argument("--report", help="where to write the report instead of output/eval_report.md")
    args = parser.parse_args()
    GOLD_FILE = Path(args.gold) if args.gold else GOLD_FILE
    REVIEW_FILE = Path(args.review) if args.review else REVIEW_FILE
    REPORT_FILE = Path(args.report) if args.report else REPORT_FILE

    fields = all_fields()
    reviews = load_reviews()

    with open(GOLD_FILE, newline="", encoding="utf-8-sig") as handle:
        gold_rows = list(csv.DictReader(handle))

    results = []       # one entry per (deal, field, source) that was compared
    skipped_deals = []
    for row in gold_rows:
        deal = row["deal_name"].strip()
        answered = [name for name in fields if (row.get(name) or "").strip()]
        if not answered:
            skipped_deals.append(f"{deal}: no gold answers filled in yet")
            continue
        output_file = OUTPUT_DIR / f"{slugify(deal)}.json"
        if not output_file.exists():
            skipped_deals.append(f"{deal}: no tool output (run run.py with this deal in deals.csv)")
            continue
        output = json.loads(output_file.read_text(encoding="utf-8"))

        for name in answered:
            for source, answers in (("ai", output["fields"]), ("regex", output["regex_baseline"])):
                answer = answers.get(name)
                if answer is None:
                    continue  # the baseline only covers a few fields
                verdict, note = compare(name, fields[name], row[name], answer.get("value"))
                if verdict == "needs_review" and (deal, name, source) in reviews:
                    verdict, note = reviews[(deal, name, source)], note + " (your verdict from review.csv)"
                results.append({"deal": deal, "field": name, "source": source, "verdict": verdict, "note": note,
                                "gold": row[name].strip(), "answer": answer})

    write_report(results, skipped_deals, fields)


def tally(results, source, field=None):
    """Counts for one source (and optionally one field): correct, scored, needs_review."""
    chosen = [r for r in results if r["source"] == source and (field is None or r["field"] == field)]
    scored = [r for r in chosen if r["verdict"] != "needs_review"]
    return (sum(1 for r in scored if r["verdict"] == "correct"), len(scored),
            sum(1 for r in chosen if r["verdict"] == "needs_review"))


def write_report(results, skipped_deals, fields):
    lines = ["# Evaluation report", "",
             f"Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}. Compares the tool with `data/gold.csv`.", ""]
    deals = sorted({r["deal"] for r in results})
    lines += [f"Deals compared: {len(deals)} ({', '.join(deals) or 'none'}).", ""]
    for message in skipped_deals:
        lines.append(f"- Skipped - {message}")
    if skipped_deals:
        lines.append("")

    if not results:
        lines += ["Nothing to compare yet. Fill in `data/gold.csv` and run `python evaluate.py` again."]
    else:
        ai_correct, ai_scored, ai_review = tally(results, "ai")
        rx_correct, rx_scored, _ = tally(results, "regex")
        lines += ["## Headline", "",
                  f"- AI extractor: **{ai_correct} of {ai_scored}** scored answers correct; {ai_review} more need your review.",
                  f"- Rules-only baseline: **{rx_correct} of {rx_scored}** correct (it only attempts the numeric and date fields).",
                  "", "The gold set is small, so read these as counts, not as accuracy rates.", ""]

        # AI answers the checks had marked uncertain: were they the wrong ones?
        ai_wrong = [r for r in results if r["source"] == "ai" and r["verdict"] in ("wrong", "invented")]
        flagged = sum(1 for r in ai_wrong if r["answer"].get("status") == "uncertain")
        lines += [f"Of the {len(ai_wrong)} wrong AI answers, {flagged} had already been marked `uncertain` by the tool.", ""]

        lines += ["## Accuracy per field", "", "| Field | Kind | AI | Rules-only |", "|---|---|---|---|"]
        for name, spec in fields.items():
            if not any(r["field"] == name for r in results):
                continue
            correct, scored, review = tally(results, "ai", name)
            ai_cell = f"{correct} of {scored}" if scored else "-"
            if review:
                ai_cell += f" ({review} to review)"
            rx_correct, rx_scored, _ = tally(results, "regex", name)
            lines.append(f"| {name} | {spec['kind']} | {ai_cell} | {f'{rx_correct} of {rx_scored}' if rx_scored else 'not attempted'} |")
        lines.append("")

        problems = [r for r in results if r["verdict"] in ("wrong", "missed", "invented")]
        lines += [f"## Mismatches ({len(problems)})", ""]
        if not problems:
            lines += ["None.", ""]
        for r in problems:
            lines += detail_block(r)

        to_review = [r for r in results if r["verdict"] == "needs_review"]
        lines += [f"## Needs your review ({len(to_review)})", "",
                  "A program cannot fairly score lists and free text. Read each pair, then add a line to "
                  "`data/review.csv` (columns: `deal_name,field,source,verdict`, verdict `correct` or `wrong`, "
                  "source `ai`) and run this again.", ""]
        for r in to_review:
            lines += detail_block(r)

    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Short console summary.
    print(f"Report written to {REPORT_FILE}")
    for message in skipped_deals:
        print(f"  skipped - {message}")
    if results:
        ai_correct, ai_scored, ai_review = tally(results, "ai")
        rx_correct, rx_scored, _ = tally(results, "regex")
        print(f"  AI:         {ai_correct} of {ai_scored} correct, {ai_review} need review")
        print(f"  Rules-only: {rx_correct} of {rx_scored} correct")


def detail_block(r):
    """Everything needed to see WHY an answer differs: both values, the status, section, quote, reasoning."""
    answer = r["answer"]
    label = "AI" if r["source"] == "ai" else "Rules-only"
    block = [f"### {r['deal']} - {r['field']} ({label}): {r['verdict']}", "",
             f"- **Gold:** {r['gold']}",
             f"- **Tool:** {show(answer.get('value'))}",
             f"- **Tool status:** {answer.get('status')}" + (f"; {r['note']}" if r["note"] else ""),
             f"- **Section cited:** {answer.get('section') or '(none)'}"]
    if answer.get("quote"):
        block.append(f"- **Quote used:** \"{answer['quote']}\"")
    if answer.get("explanation"):
        block.append(f"- **Tool's reasoning:** {answer['explanation']}")
    for problem in (answer.get("verification") or {}).get("problems", []):
        block.append(f"- **Check failed:** {problem}")
    return block + [""]


if __name__ == "__main__":
    main()
