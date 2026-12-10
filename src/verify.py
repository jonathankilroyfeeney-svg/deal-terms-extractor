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


def chunk_containing(position, chunks):
    """Which chunk of the section map does a character position fall in?"""
    for chunk in chunks:
        if chunk["start"] <= position < chunk["end"]:
            return chunk["id"]
    return None


def verify_field(field, text, chunks):
    """
    Check one extracted field. Returns the field with a 'verification' entry
    added and 'status' possibly downgraded. 'model_status' keeps what the AI said.
    """
    field = dict(field)
    field["model_status"] = field["status"]
    checks = {"quote_match": "not_checked", "quote_score": None, "quote_found_in": None,
              "section_matches": None, "value_in_quote": None, "problems": []}
    field["verification"] = checks

    if field["status"] == "not_found":
        return field

    quote = normalise(field.get("quote") or "")
    if not quote:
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

        if position >= 0:
            # Find the same passage in the original text to learn which chunk it is in.
            anchor = clean_text[position:position + 40]
            original_position = find_in_original(anchor, text)
            if original_position is not None:
                checks["quote_found_in"] = chunk_containing(original_position, chunks)
                cited = (field.get("section") or "").strip()
                # "Section 2.1(c)" is a correct citation of something in chunk "Section 2.1".
                found_in = checks["quote_found_in"] or ""
                checks["section_matches"] = bool(found_in) and (cited == found_in or cited.startswith(found_in + "("))

    value = field.get("value")
    if isinstance(value, (int, float)) and quote:
        checks["value_in_quote"] = value_in_quote(value, quote)
        if not checks["value_in_quote"]:
            checks["problems"].append("The number given does not appear in the quote")

    if field["status"] == "found" and checks["problems"]:
        field["status"] = "uncertain"
    return field


def find_in_original(anchor, text):
    """Locate a normalised snippet in the original text (whitespace and quote marks may differ)."""
    parts = [re.escape(word) for word in anchor.split(" ") if word]
    pattern = r"\s+".join(parts)
    pattern = pattern.replace('"', "[\"“”]").replace("'", "['‘’]").replace(r"\-", "[-–—]")
    match = re.search(pattern, text)
    return match.start() if match else None
