"""
fetch.py - download merger agreements from SEC EDGAR and cache them locally.

What it does, in plain English:
  1. Every download goes through fetch_url(), which first looks in data/raw/.
     If the file is already there, nothing is downloaded again.
  2. If deals.csv gives a direct link to the agreement, that link is used.
  3. If deals.csv gives a company number (CIK), we ask EDGAR for that company's
     list of filings, pick the ones filed around the announcement date, open
     each filing's index page and look for an exhibit of type EX-2.x
     (the merger agreement).

EDGAR rules we respect:
  - Every request carries a User-Agent with a name and email (SEC_USER_AGENT).
  - We wait between requests so we stay far below 10 requests per second.
"""

import hashlib
import json
import os
import re
import time
from datetime import date, timedelta
from pathlib import Path

import requests
from bs4 import BeautifulSoup

RAW_DIR = Path(__file__).resolve().parent.parent / "data" / "raw"

# 0.2 seconds between requests = at most 5 per second (SEC limit is 10).
SECONDS_BETWEEN_REQUESTS = 0.2

# Filing types that can carry a merger agreement, best first.
FORMS_TO_SEARCH = ["8-K", "8-K/A", "SC TO-T", "SC 14D9", "DEFM14A"]

# How far around the announcement date we look for the filing.
DAYS_BEFORE = 2
DAYS_AFTER = 14

_last_request_time = 0.0


class FetchError(Exception):
    """Raised when one deal's agreement cannot be found or downloaded."""


def get_user_agent():
    """Read the EDGAR contact header from the environment. Stop if it is missing."""
    user_agent = os.environ.get("SEC_USER_AGENT", "").strip()
    # Refuse the example text from .env.example: EDGAR must get a real contact.
    if not user_agent or "your@email.com" in user_agent or "@" not in user_agent:
        raise SystemExit(
            "SEC_USER_AGENT is not set (or still holds the example text).\n"
            "EDGAR requires a name and email on every request.\n"
            "Add a line like this to the .env file in the project folder:\n"
            "  SEC_USER_AGENT=Your Name your@email.com"
        )
    return user_agent


def cache_path_for(url):
    """Turn a URL into a file name inside data/raw/ (short hash + original name)."""
    name = url.rstrip("/").split("/")[-1] or "index"
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
    return RAW_DIR / f"{digest}_{name}"


def fetch_url(url):
    """Return the local path of a URL, downloading it only if it is not cached."""
    global _last_request_time

    path = cache_path_for(url)
    if path.exists():
        return path

    # Be polite: wait if the previous request was very recent.
    wait = SECONDS_BETWEEN_REQUESTS - (time.time() - _last_request_time)
    if wait > 0:
        time.sleep(wait)

    headers = {"User-Agent": get_user_agent(), "Accept-Encoding": "gzip, deflate"}
    try:
        response = requests.get(url, headers=headers, timeout=60)
    except requests.RequestException as error:
        raise FetchError(f"Could not reach {url}: {error}") from error
    finally:
        _last_request_time = time.time()

    if response.status_code != 200:
        raise FetchError(f"EDGAR returned HTTP {response.status_code} for {url}")

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path.write_bytes(response.content)
    return path


def read_json(url):
    """Fetch (or read from cache) a JSON file and parse it."""
    return json.loads(fetch_url(url).read_text(encoding="utf-8"))


def candidate_filings(cik, announce_date):
    """
    List the company's filings of the right type filed around the announcement.

    The submissions JSON keeps the newest filings in "recent" and older ones in
    extra files; we only download an extra file if its dates overlap our window.
    """
    cik10 = str(int(cik)).zfill(10)
    data = read_json(f"https://data.sec.gov/submissions/CIK{cik10}.json")

    start = announce_date - timedelta(days=DAYS_BEFORE)
    end = announce_date + timedelta(days=DAYS_AFTER)

    blocks = [data["filings"]["recent"]]
    for extra in data["filings"].get("files", []):
        extra_from = date.fromisoformat(extra["filingFrom"])
        extra_to = date.fromisoformat(extra["filingTo"])
        if extra_from <= end and extra_to >= start:
            blocks.append(read_json("https://data.sec.gov/submissions/" + extra["name"]))

    found = []
    for block in blocks:
        for i, accession in enumerate(block["accessionNumber"]):
            form = block["form"][i]
            filed = date.fromisoformat(block["filingDate"][i])
            if form in FORMS_TO_SEARCH and start <= filed <= end:
                found.append({"accession": accession, "form": form, "filing_date": filed})

    # Best form type first, then closest to the announcement date.
    found.sort(key=lambda f: (FORMS_TO_SEARCH.index(f["form"]), abs((f["filing_date"] - announce_date).days)))

    names = [data.get("name", "")] + [n.get("name", "") for n in data.get("formerNames", [])]
    return found, names


def exhibits_in_index(index_url):
    """Read a filing index page and return its EX-2.x exhibits (type, description, url)."""
    html = fetch_url(index_url).read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(html, "html.parser")

    exhibits = []
    for table in soup.find_all("table", class_="tableFile"):
        for row in table.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 4:
                continue
            # Columns are: Seq, Description, Document, Type, Size
            exhibit_type = cells[3].get_text(strip=True).upper()
            link = cells[2].find("a")
            if not exhibit_type.startswith("EX-2") or link is None:
                continue
            href = link.get("href", "").replace("/ix?doc=", "")
            exhibits.append({
                "type": exhibit_type,
                "description": cells[1].get_text(" ", strip=True),
                "url": "https://www.sec.gov" + href if href.startswith("/") else href,
            })
    return exhibits


def index_url_for(cik, accession):
    """Build the address of a filing's index page from the CIK and accession number."""
    return (
        f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
        f"{accession.replace('-', '')}/{accession}-index.htm"
    )


def pick_main_exhibit(exhibits):
    """Prefer EX-2.1; otherwise take the first EX-2.x exhibit."""
    for exhibit in exhibits:
        if exhibit["type"] == "EX-2.1":
            return exhibit
    return exhibits[0]


def fetch_agreement(deal):
    """
    Download the merger agreement for one row of deals.csv.

    Returns a dictionary describing where the agreement came from and where the
    cached copy is. Raises FetchError if it cannot be found.
    """
    source = (deal.get("filing_url_or_cik") or "").strip()
    if not source:
        raise FetchError("filing_url_or_cik is blank in deals.csv")

    result = {"warnings": [], "other_exhibits": []}

    # Case 1: a link was given.
    if source.lower().startswith("http"):
        if "-index.htm" in source.lower():
            exhibits = exhibits_in_index(source)
            if not exhibits:
                raise FetchError(f"No EX-2.x exhibit listed on {source}")
            chosen = pick_main_exhibit(exhibits)
            result.update(source="filing_index_url", exhibit_url=chosen["url"], exhibit_type=chosen["type"])
            result["other_exhibits"] = [e for e in exhibits if e is not chosen]
        else:
            result.update(source="direct_url", exhibit_url=source, exhibit_type="unknown (direct link)")
        result["local_path"] = fetch_url(result["exhibit_url"])
        return result

    # Case 2: a CIK was given, so we search the company's filings.
    if not source.isdigit():
        raise FetchError(f"filing_url_or_cik must be a link or a CIK number, got: {source}")

    try:
        announce_date = date.fromisoformat((deal.get("announce_date") or "").strip())
    except ValueError as error:
        raise FetchError("announce_date must be YYYY-MM-DD to search by CIK") from error

    filings, company_names = candidate_filings(source, announce_date)
    result["edgar_company_name"] = company_names[0]

    # Safety check: does the CIK actually belong to one of the deal parties?
    parties = [deal.get("target", ""), deal.get("acquirer", "")]
    first_words = [p.strip().split()[0].lower() for p in parties if p.strip()]
    all_names = " ".join(company_names).lower()
    if first_words and not any(word in all_names for word in first_words):
        result["warnings"].append(
            f"CIK {source} belongs to '{company_names[0]}', which does not match the target or acquirer name"
        )

    if not filings:
        raise FetchError(
            f"No {'/'.join(FORMS_TO_SEARCH)} filings by '{company_names[0]}' within "
            f"{DAYS_BEFORE} days before / {DAYS_AFTER} days after {announce_date}"
        )

    for filing in filings:
        exhibits = exhibits_in_index(index_url_for(source, filing["accession"]))
        if not exhibits:
            continue
        chosen = pick_main_exhibit(exhibits)
        result.update(
            source="edgar_search",
            form=filing["form"],
            filing_date=filing["filing_date"].isoformat(),
            accession=filing["accession"],
            exhibit_url=chosen["url"],
            exhibit_type=chosen["type"],
            exhibit_description=chosen["description"],
        )
        result["other_exhibits"] = [e for e in exhibits if e is not chosen]
        result["local_path"] = fetch_url(chosen["url"])
        return result

    raise FetchError(
        f"Checked {len(filings)} filing(s) by '{company_names[0]}' around {announce_date} "
        "but none lists an EX-2.x exhibit"
    )
