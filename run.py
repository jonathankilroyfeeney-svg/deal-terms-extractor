"""
run.py - run the pipeline on every deal in deals.csv.

Steps for each deal:
  1. Fetch   - download the agreement from EDGAR (or reuse the cached copy)
  2. Clean   - turn it into plain text            -> data/clean/<deal>.txt
  3. Chunk   - split it by article and section    -> data/clean/<deal>.sections.json
  4. Extract - ask Claude for each term, using only the relevant sections
  5. Verify  - check each quote against the text
  6. Baseline - run the rules-only extractor      -> output/<deal>.json

Usage:
  python run.py                 all deals
  python run.py --deal seagen   only deals whose name contains "seagen"
  python run.py --no-ai         stop after step 3 (costs nothing)
  python run.py --refresh-ai    ignore saved AI answers and ask again
"""

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path

from src import chunk, clean, extract_ai, extract_regex, fetch, verify
from src.fields import TOPICS

PROJECT_DIR = Path(__file__).resolve().parent
CLEAN_DIR = PROJECT_DIR / "data" / "clean"
OUTPUT_DIR = PROJECT_DIR / "output"


def load_env_file(path):
    """Read KEY=VALUE lines from .env into the environment (existing values win)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value:  # a blank line such as "ANTHROPIC_API_KEY=" means "not set"
            os.environ.setdefault(key.strip(), value)


def slugify(name):
    """'Pfizer / Seagen' -> 'pfizer-seagen' (safe to use as a file name)."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def prepare_deal(deal):
    """Steps 1-3. Returns (summary dictionary, full clean text)."""
    slug = slugify(deal["deal_name"])

    info = fetch.fetch_agreement(deal)
    text = clean.file_to_text(info["local_path"])
    result = chunk.chunk_agreement(text)
    agreement_type = chunk.detect_agreement_type(text)
    chunks, warnings = result["chunks"], info["warnings"] + result["warnings"]

    # Some filings split the deal over several EX-2.x exhibits. Add each extra
    # exhibit to the end of the text as one more chunk, so it can be searched too.
    for exhibit in info.get("other_exhibits", []):
        try:
            extra = clean.file_to_text(fetch.fetch_url(exhibit["url"]))
        except fetch.FetchError as error:
            warnings.append(f"Could not download {exhibit['type']}: {error}")
            continue
        start = len(text)
        text += extra
        # EDGAR's description is often just "EX-2.2", so use the exhibit's own title lines as the heading.
        title_lines = [line for line in extra.split("\n")[:6] if line and not line.upper().startswith(("EX-", "EXHIBIT"))]
        heading = " ".join(title_lines[:2])[:120] or exhibit["description"]
        chunks.append({"id": exhibit["type"], "kind": "other_exhibit", "heading": heading,
                       "article": "", "start": start, "end": len(text), "chars": len(text) - start})

    CLEAN_DIR.mkdir(parents=True, exist_ok=True)
    (CLEAN_DIR / f"{slug}.txt").write_text(text, encoding="utf-8")

    summary = {
        "deal_name": deal["deal_name"],
        "exhibit_url": info.get("exhibit_url"),
        "exhibit_type": info.get("exhibit_type"),
        "filing_form": info.get("form"),
        "filing_date": info.get("filing_date"),
        "edgar_company_name": info.get("edgar_company_name"),
        "other_ex2_exhibits": info.get("other_exhibits", []),
        "agreement_type": agreement_type,
        "heading_style": result["style"],
        "warnings": warnings,
        "chunks": chunks,
    }
    (CLEAN_DIR / f"{slug}.sections.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    summary["characters"] = len(text)
    return summary, text


def extract_deal(deal, summary, text, refresh, use_ai):
    """Steps 4-6. Returns the per-deal result that is saved to output/<deal>.json."""
    chunks = summary["chunks"]
    fields, topics = {}, {}

    if use_ai:
        for topic_name, topic in TOPICS.items():
            try:
                answers, info = extract_ai.extract_topic(deal, summary["agreement_type"], topic_name,
                                                         text, chunks, refresh=refresh)
            except extract_ai.ExtractionError as error:
                # Record the failure honestly instead of leaving the fields out.
                answers = {name: extract_ai.empty_answer(spec, "uncertain", f"Extraction failed: {error}")
                           for name, spec in topic["fields"].items()}
                info = {"sections_sent": [], "served_model": None, "cost_usd": 0.0, "from_cache": True,
                        "error": str(error)}
            topics[topic_name] = info
            for name, spec in topic["fields"].items():
                checked = verify.verify_field(answers[name], text, chunks, kind=spec["kind"])
                checked["topic"] = topic_name
                fields[name] = checked

    output_file = OUTPUT_DIR / f"{slugify(deal['deal_name'])}.json"
    if not use_ai and output_file.exists():
        # A --no-ai run must not wipe AI answers saved by an earlier run: keep them.
        earlier = json.loads(output_file.read_text(encoding="utf-8"))
        fields, topics = earlier.get("fields", {}), earlier.get("topics", {})

    result = {
        "deal_name": deal["deal_name"],
        "exhibit_url": summary["exhibit_url"],
        "agreement_type": summary["agreement_type"],
        "model_requested": extract_ai.MODEL if fields else None,
        "topics": topics,                                        # what was sent, by whom answered, cost
        "fields": fields,                                        # the AI's answers, after checking
        "regex_baseline": extract_regex.extract_all(text, chunks),  # the rules-only answers
    }
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_file.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def show_value(value):
    """A short, readable version of any kind of value for the console."""
    if value is None or value == []:
        return "-"
    if isinstance(value, list):
        return f"{len(value)} items: " + "; ".join(value)
    if isinstance(value, (int, float)):
        return f"{value:,.2f}"
    return str(value)


def print_prepare_summary(summary):
    chunks = summary["chunks"]
    counts = {kind: sum(1 for c in chunks if c["kind"] == kind) for kind in ("article", "section", "annex", "other_exhibit")}
    print(f"  Source:    {summary['exhibit_type']} from {summary['filing_form'] or 'direct link'}"
          f" filed {summary['filing_date'] or 'n/a'} by {summary['edgar_company_name'] or 'n/a'}")
    print(f"  Size:      {summary['characters']:,} characters of clean text")
    print(f"  Type:      {summary['agreement_type']['template']}")
    for note in summary["agreement_type"]["notes"]:
        print(f"             - {note}")
    print(f"  Map:       {counts['article']} top-level, {counts['section']} sections, "
          f"{counts['annex']} annexes, {counts['other_exhibit']} extra exhibits")
    for warning in summary["warnings"]:
        print(f"  WARNING:   {warning}")


def print_extract_summary(result):
    for name, field in result["fields"].items():
        checks = field["verification"]
        print(f"  {name:<34} {field['status']:<10} {field['section'] or '-':<15} {checks['quote_match']:<14} {show_value(field['value'])[:90]}")
        for problem in checks["problems"]:
            print(f"  {'':<34} ! {problem}")
        if checks["section_matches"] is False:
            print(f"  {'':<34} ! Quote is actually in {checks['quote_found_in']}, not the section cited")
    print("  Rules-only baseline:")
    for name, answer in result["regex_baseline"].items():
        ai_value = result["fields"].get(name, {}).get("value")
        agrees = "" if not result["fields"] else ("  (same as AI)" if answer["value"] == ai_value else "  (DIFFERS from AI)")
        print(f"  {name:<34} {answer['status']:<10} {answer['section'] or '-':<15} {show_value(answer['value'])}{agrees}")


def main():
    # Windows consoles can choke on curly quotes; print them safely.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Fetch, clean, chunk and extract the deals in deals.csv")
    parser.add_argument("--deal", help="only run deals whose name contains this text")
    parser.add_argument("--no-ai", action="store_true", help="skip the AI extraction step")
    parser.add_argument("--refresh-ai", action="store_true", help="ignore saved AI answers and ask again")
    args = parser.parse_args()

    load_env_file(PROJECT_DIR / ".env")
    use_ai = not args.no_ai
    if use_ai and not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set in .env, so the AI extraction step is skipped.")
        use_ai = False

    with open(PROJECT_DIR / "deals.csv", newline="", encoding="utf-8-sig") as handle:
        deals = list(csv.DictReader(handle))
    if args.deal:
        deals = [d for d in deals if args.deal.lower() in d["deal_name"].lower()]

    failures, total_cost, calls = 0, 0.0, 0
    for deal in deals:
        print(f"\n{deal['deal_name']}")
        try:
            summary, text = prepare_deal(deal)
        except fetch.FetchError as error:
            failures += 1
            print(f"  FAILED:    {error}")
            continue
        print_prepare_summary(summary)

        result = extract_deal(deal, summary, text, args.refresh_ai, use_ai)
        print_extract_summary(result)
        for info in result["topics"].values():
            total_cost += info.get("cost_usd") or 0.0
            calls += 0 if info.get("from_cache", True) else 1

    print(f"\nDone: {len(deals) - failures} of {len(deals)} deal(s) processed.")
    if use_ai:
        print(f"AI calls this run: {calls} new, cost about ${total_cost:.4f}. Log: {extract_ai.USAGE_LOG}")


if __name__ == "__main__":
    main()
