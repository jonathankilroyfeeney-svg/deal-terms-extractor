"""
extract_regex.py - a rules-only baseline for the four numeric / date fields.

What it does, in plain English:
  No AI. It looks for a defined term in quotation marks, such as
  "Termination Fee" or "Outside Date", and takes the nearest dollar amount
  (or date) written close to it. This is how a simple keyword tool works,
  and it is here so the write-up can compare "rules vs AI" honestly.

  The rules are deliberately simple and generic. They were written after
  looking at three agreements, so they are not a blind test on those three.

Fields covered: price_per_share_usd, target_termination_fee_usd,
reverse_termination_fee_usd, outside_date.
"""

import re

from src import verify

OPEN, CLOSE = "[\"“]", "[\"”]"

# A defined term for a fee: "Termination Fee", "Company Termination Fee",
# "Reverse Termination Fee", "Parent Termination Fee", "Reverse Termination Payment" ...
FEE_TERM = re.compile(OPEN + r"((?:[A-Z][a-z]+ ){0,2}Termination (?:Fee|Payment))" + CLOSE)
ACQUIRER_WORDS = ("reverse", "parent", "regulatory", "antitrust", "buyer", "purchaser")

PRICE_TERM = re.compile(OPEN + r"((?:Per Share |Cash |Closing )?(?:Merger )?Consideration|Offer Price|Closing Amount|Cash Amount)" + CLOSE)
DATE_TERM = re.compile(OPEN + r"(Outside Date|End Date|Termination Date|Long[- ]?Stop Date)" + CLOSE)

BIG_AMOUNT = re.compile(r"(?:US)?\$\s?(\d[\d,]*(?:\.\d+)?)(\s*(?:million|billion))?")
SHARE_PRICE = re.compile(r"(?:US)?\$\s?(\d{1,4}\.\d{2})\b")
PLAIN_PRICE = re.compile(r"(?:US)?\$\s?(\d{1,4}\.\d{2})\s+(?:per (?:each )?(?:\w+ )?Share|in cash)", re.IGNORECASE)

WINDOW = 200  # how many characters either side of the defined term we look in


def nearest(term_match, candidates):
    """Of the candidate matches, the one closest to the defined term."""
    return min(candidates, key=lambda m: min(abs(m.start() - term_match.end()), abs(term_match.start() - m.end())))


def result(value, text, start, end, chunks, currency=None):
    """Build an answer in the same shape as the AI's, with the surrounding sentence as the quote."""
    quote_start = max(text.rfind("\n", 0, start) + 1, start - 150)
    quote_end = min(end + 150, (text.find("\n", end) if text.find("\n", end) != -1 else len(text)))
    answer = {"status": "found", "value": value, "quote": text[quote_start:quote_end].strip(),
              "section": verify.chunk_containing(start, chunks) or "", "explanation": "Rule-based match."}
    if currency:
        answer["currency"] = currency
    return answer


def not_found(reason):
    return {"status": "not_found", "value": None, "quote": "", "section": "", "explanation": reason}


def find_fee(text, chunks, want_acquirer_fee):
    """First fee term of the wanted type that has a dollar amount of $1m or more nearby."""
    for term in FEE_TERM.finditer(text):
        is_acquirer_fee = term.group(1).lower().startswith(ACQUIRER_WORDS)
        if is_acquirer_fee != want_acquirer_fee:
            continue
        start = max(0, term.start() - WINDOW)
        window = text[start:term.end() + WINDOW]
        amounts = []
        for match in BIG_AMOUNT.finditer(window):
            numbers = verify.numbers_in(match.group(0))
            if numbers and numbers[0] >= 1_000_000:
                amounts.append((match, numbers[0]))
        if amounts:
            local_term = FEE_TERM.search(window, term.start() - start)
            best = nearest(local_term, [m for m, _ in amounts])
            value = next(v for m, v in amounts if m is best)
            return result(value, text, start + best.start(), start + best.end(), chunks, currency="USD")
    return not_found("No fee term of this type with a dollar amount nearby.")


def find_price(text, chunks):
    """A share price next to a consideration term; failing that, the first '$X.XX per Share / in cash'."""
    for term in PRICE_TERM.finditer(text):
        start = max(0, term.start() - WINDOW)
        window = text[start:term.end() + WINDOW]
        prices = list(SHARE_PRICE.finditer(window))
        if prices:
            local_term = PRICE_TERM.search(window, term.start() - start)
            best = nearest(local_term, prices)
            return result(float(best.group(1)), text, start + best.start(), start + best.end(), chunks, currency="USD")
    match = PLAIN_PRICE.search(text)
    if match:
        return result(float(match.group(1)), text, match.start(), match.end(), chunks, currency="USD")
    return not_found("No share price found near a consideration term.")


def find_outside_date(text, chunks):
    """A written-out date next to the Outside Date / End Date defined term."""
    for term in DATE_TERM.finditer(text):
        start = max(0, term.start() - WINDOW)
        window = text[start:term.end() + WINDOW]
        dates = list(verify.DATE_RE.finditer(window))
        if dates:
            local_term = DATE_TERM.search(window, term.start() - start)
            best = nearest(local_term, dates)
            return result(verify.dates_in(best.group(0))[0], text, start + best.start(), start + best.end(), chunks)
    return not_found("No written-out date found near an outside date term.")


def extract_all(text, chunks):
    """Run the baseline for every field it covers. Returns field name -> answer."""
    return {
        "price_per_share_usd": find_price(text, chunks),
        "target_termination_fee_usd": find_fee(text, chunks, want_acquirer_fee=False),
        "reverse_termination_fee_usd": find_fee(text, chunks, want_acquirer_fee=True),
        "outside_date": find_outside_date(text, chunks),
    }
