"""
run.py - run the pipeline on every deal in deals.csv.

So far (Milestone 1) it does three steps for each deal:
  1. Fetch  - download the merger agreement from EDGAR (or reuse the cached copy)
  2. Clean  - turn it into plain text            -> data/clean/<deal>.txt
  3. Chunk  - split it by article and section    -> data/clean/<deal>.sections.json

Usage:
  python run.py                 all deals
  python run.py --deal seagen   only deals whose name contains "seagen"
"""

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path

from src import chunk, clean, fetch

PROJECT_DIR = Path(__file__).resolve().parent
CLEAN_DIR = PROJECT_DIR / "data" / "clean"


def load_env_file(path):
    """Read KEY=VALUE lines from .env into the environment (existing values win)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def slugify(name):
    """'Pfizer / Seagen' -> 'pfizer-seagen' (safe to use as a file name)."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def process_deal(deal):
    """Fetch, clean and chunk one deal. Returns a summary dictionary."""
    slug = slugify(deal["deal_name"])

    info = fetch.fetch_agreement(deal)
    text = clean.file_to_text(info["local_path"])
    result = chunk.chunk_agreement(text)
    agreement_type = chunk.detect_agreement_type(text)

    CLEAN_DIR.mkdir(parents=True, exist_ok=True)
    (CLEAN_DIR / f"{slug}.txt").write_text(text, encoding="utf-8")

    section_map = {
        "deal_name": deal["deal_name"],
        "exhibit_url": info.get("exhibit_url"),
        "exhibit_type": info.get("exhibit_type"),
        "filing_form": info.get("form"),
        "filing_date": info.get("filing_date"),
        "edgar_company_name": info.get("edgar_company_name"),
        "other_ex2_exhibits": info.get("other_exhibits", []),
        "agreement_type": agreement_type,
        "heading_style": result["style"],
        "warnings": info["warnings"] + result["warnings"],
        "chunks": result["chunks"],
    }
    (CLEAN_DIR / f"{slug}.sections.json").write_text(json.dumps(section_map, indent=2), encoding="utf-8")
    section_map["characters"] = len(text)
    return section_map


def print_summary(summary):
    """Print a short, readable report for one deal."""
    chunks = summary["chunks"]
    sections = [c for c in chunks if c["kind"] == "section"]
    articles = [c for c in chunks if c["kind"] == "article"]
    annexes = [c for c in chunks if c["kind"] == "annex"]

    print(f"  Source:    {summary['exhibit_type']} from {summary['filing_form'] or 'direct link'}"
          f" filed {summary['filing_date'] or 'n/a'} by {summary['edgar_company_name'] or 'n/a'}")
    print(f"  URL:       {summary['exhibit_url']}")
    print(f"  Size:      {summary['characters']:,} characters of clean text")
    print(f"  Type:      {summary['agreement_type']['template']} (heading style: {summary['heading_style']})")
    for note in summary["agreement_type"]["notes"]:
        print(f"             - {note}")
    print(f"  Map:       {len(articles)} articles, {len(sections)} sections, {len(annexes)} annexes/exhibits")
    for warning in summary["warnings"]:
        print(f"  WARNING:   {warning}")


def main():
    # Windows consoles can choke on curly quotes; print them safely.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Fetch, clean and chunk the deals in deals.csv")
    parser.add_argument("--deal", help="only run deals whose name contains this text")
    args = parser.parse_args()

    load_env_file(PROJECT_DIR / ".env")

    with open(PROJECT_DIR / "deals.csv", newline="", encoding="utf-8-sig") as handle:
        deals = list(csv.DictReader(handle))
    if args.deal:
        deals = [d for d in deals if args.deal.lower() in d["deal_name"].lower()]

    failures = 0
    for deal in deals:
        print(f"\n{deal['deal_name']}")
        try:
            print_summary(process_deal(deal))
        except fetch.FetchError as error:
            failures += 1
            print(f"  FAILED:    {error}")

    print(f"\nDone: {len(deals) - failures} of {len(deals)} deal(s) processed. Output is in {CLEAN_DIR}")


if __name__ == "__main__":
    main()
