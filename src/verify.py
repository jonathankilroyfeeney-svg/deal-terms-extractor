"""
verify.py - check the AI's answers against the agreement itself.

What it does, in plain English:
  The AI must give a verbatim quote for every answer. This file checks, with
  ordinary code and no AI:
    1. Does the quote really appear in the agreement? (exact match first,
       then a fuzzy match that tolerates small punctuation differences)
    2. Which section is the quote actually in, and is that the section the AI cited?
    3. For number answers: does the number appear in the quote?

  If check 1 or 3 fails, a "found" answer is downgraded to "uncertain".
  A blank is better than a confident wrong answer.

  Limit worth knowing: these checks prove the quote is real and contains the
  number. They cannot prove the AI picked the RIGHT clause (for example the
  target's fee rather than the buyer's). Only the hand-checked gold set can.
"""

import re

from rapidfuzz import fuzz

FUZZY_PASS_SCORE = 90  # out of 100

MULTIPLIERS = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
NUMBER_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(thousand|million|billion)?", re.IGNORECASE)


def normalise(text):
    """Make harmless typographic differences disappear before comparing."""
    text = text.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    text = text.replace("–", "-").replace("—", "-").replace(" ", " ")
    return re.sub(r"\s+", " ", text).strip()


def numbers_in(text):
    """All numbers written in a piece of text, e.g. '$1,290,000,000' or '$1.29 billion'."""
    found = []
    for digits, word in NUMBER_RE.findall(text):
        number = float(digits.replace(",", ""))
        found.append(number * MULTIPLIERS.get(word.lower(), 1))
    return found


def value_in_quote(value, quote):
    """Is this number written somewhere in the quote?"""
    return any(abs(number - value) <= 1e-6 * max(1.0, abs(value)) for number in numbers_in(quote))


MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"]
DATE_RE = re.compile(r"(" + "|".join(MONTHS) + r")\s+(\d{1,2}),?\s+(\d{4})|(\d{1,2})\s+(" + "|".join(MONTHS) + r"),?\s+(\d{4})",
                     re.IGNORECASE)


def dates_in(text):
    """All dates written out in a piece of text, as YYYY-MM-DD ('March 12, 2023' or '12 March 2023')."""
    found = []
    for month_a, day_a, year_a, day_b, month_b, year_b in DATE_RE.findall(text):
        month, day, year = (month_a, day_a, year_a) if month_a else (month_b, day_b, year_b)
        found.append(f"{int(year):04d}-{MONTHS.index(month.lower()) + 1:02d}-{int(day):02d}")
    return found


def chunk_containing(position, chunks):
    """Which chunk of the section map does a character position fall in?"""
    for chunk in chunks:
        if chunk["start"] <= position < chunk["end"]:
            return chunk["id"]
    return None


def verify_field(field, text, chunks, kind="text"):
    """
    Check one extracted field. Returns the field with a 'verification' entry
    added and 'status' possibly downgraded. 'model_status' keeps what the AI said.
    'kind' is the field's kind from fields.py (number, date, list, ...).
    """
    field = dict(field)
    field["model_status"] = field["status"]
    checks = {"quote_match": "not_checked", "quote_score": None, "quote_found_in": None,
              "section_matches": None, "value_in_quote": None, "problems": []}
    field["verification"] = checks

    if field["status"] == "not_found":
        return field

    quote = normalise(field.get("quote") or "")
    if not quote and kind == "yes_no" and field.get("value") == "no":
        # "No" because something is absent: there is nothing to quote. Accept, but mark it.
        checks["quote_match"] = "absence_answer"
    elif not quote:
        checks["quote_match"] = "missing"
        checks["problems"].append("No supporting quote was given")
    else:
        # Compare against a normalised copy; map the position back approximately
        # by searching the original text for the first words of the quote.
        clean_text = normalise(text)
        position = clean_text.find(quote)
        if position >= 0:
            checks["quote_match"], checks["quote_score"] = "exact", 100
        else:
            match = fuzz.partial_ratio_alignment(quote, clean_text)
            checks["quote_score"] = round(match.score, 1)
            if match.score >= FUZZY_PASS_SCORE:
                checks["quote_match"], position = "fuzzy", match.dest_start
            else:
                checks["quote_match"] = "not_found"
                checks["problems"].append(f"Quote does not appear in the agreement (best match {match.score:.0f}/100)")

        cited = (field.get("section") or "").strip()
        cited_chunk = next((c for c in chunks if cited == c["id"] or cited.startswith(c["id"] + "(")), None)
        if position >= 0 and cited_chunk and quote_is_in(quote, normalise(text[cited_chunk["start"]:cited_chunk["end"]])):
            # The same words can appear in several places (cover page and preamble,
            # for example). If they are in the section the AI cited, that is a match.
            checks["quote_found_in"], checks["section_matches"] = cited_chunk["id"], True
        elif position >= 0:
            # Otherwise find where the passage first appears, to report which chunk it is in.
            anchor = clean_text[position:position + 40]
            original_position = find_in_original(anchor, text)
            if original_position is not None:
                checks["quote_found_in"] = chunk_containing(original_position, chunks)
                cited = (field.get("section") or "").strip()
                # "Section 2.1(c)" is a correct citation of something in chunk "Section 2.1".
                found_in = checks["quote_found_in"] or ""
                checks["section_matches"] = bool(found_in) and (cited == found_in or cited.startswith(found_in + "("))

    value = field.get("value")
    if kind == "number" and isinstance(value, (int, float)) and quote:
        checks["value_in_quote"] = value_in_quote(value, quote)
        if not checks["value_in_quote"]:
            checks["problems"].append("The number given does not appear in the quote")
    if kind == "date" and value and quote:
        checks["value_in_quote"] = value in dates_in(quote)
        if not checks["value_in_quote"]:
            checks["problems"].append("The date given is not written in the quote (it may have been worked out)")

    if field["status"] == "found" and checks["problems"]:
        field["status"] = "uncertain"
    return field


def quote_is_in(quote, clean_section):
    """Is this (normalised) quote in this (normalised) piece of text, exactly or nearly?"""
    return quote in clean_section or fuzz.partial_ratio(quote, clean_section) >= FUZZY_PASS_SCORE


def find_in_original(anchor, text):
    """Locate a normalised snippet in the original text (whitespace and quote marks may differ)."""
    parts = [re.escape(word) for word in anchor.split(" ") if word]
    pattern = r"\s+".join(parts)
    pattern = pattern.replace('"', "[\"“”]").replace("'", "['‘’]").replace(r"\-", "[-–—]")
    match = re.search(pattern, text)
    return match.start() if match else None
