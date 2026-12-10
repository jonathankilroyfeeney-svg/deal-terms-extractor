"""
chunk.py - split a cleaned agreement into pieces by article and section.

What it does, in plain English:
  - Finds heading lines ("ARTICLE VIII", "Section 8.3 Termination Fee.").
  - Skips the table of contents, which lists the same headings a first time.
  - Produces a list of chunks, each with an id (for example "Section 8.3"),
    its heading, the article it sits in, and where it starts and ends in the
    cleaned text. That list is the "section map".
  - Anything after the signature page (annexes, exhibits) is kept as separate
    chunks, because tender offer conditions usually live in an annex.
  - Runs sanity checks (for example gaps in section numbering) and reports
    them as warnings rather than hiding them.

Supported heading styles:
  article_section  top level "ARTICLE VIII" or "SECTION 8 - TERMINATION",
                   sections "Section 8.3 ..." or just "8.3 ..."
  clause           "8. TERMINATION" + "8.3 ..."  (typical UK / Irish agreement)
"""

import re

# Top-level heading: "ARTICLE VIII", "Article 8", or "SECTION 8 - TERMINATION".
# The (?!\.?\d) part stops "Section 8.3" being read as top-level "Section 8".
TOP_RE = re.compile(r"^(ARTICLE|Article|SECTION|Section)\s+([IVXLC]+|\d{1,2})(?!\.?\d)\b[\s.:\-–—]*(.*)$")
# A real heading is followed by a capitalised title (or nothing). A paragraph that
# merely starts with a cross-reference ("Section 9.2 shall survive ...") is not.
SECTION_RE = re.compile(r"^(?:SECTION|Section)\s+(\d{1,2})\.(\d{1,2})\.?(?:\s+([A-Z0-9\[“\"].*))?$")
# The title may also start with a digit, as in "7.13 14d-10 Matters."
BARE_SECTION_RE = re.compile(r"^(\d{1,2})\.(\d{1,2})\.?\s+([A-Z0-9].*)$")
CLAUSE_RE = re.compile(r"^(\d{1,2})\.\s+([A-Z][A-Z0-9 ,;:&'’()/\-]{3,})$")
ANNEX_RE = re.compile(r"^(EXHIBIT|ANNEX|SCHEDULE|APPENDIX|Exhibit|Annex|Schedule|Appendix)\s+([A-Z]{1,2}|\d{1,2}|[IVX]{1,5})\b(.{0,90})$")
SIGNATURE_RE = re.compile(r"IN WITNESS W?HEREOF", re.IGNORECASE)
PREAMBLE_RE = re.compile(r"^(?:THIS|This)?\s*(?:[A-Z][A-Za-z]+\s+){0,4}AGREEMENT\b", re.IGNORECASE)

ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def roman_to_int(text):
    """Convert 'VIII' to 8. Returns None if the text is not a Roman numeral."""
    total, previous = 0, 0
    for letter in reversed(text.upper()):
        value = ROMAN_VALUES.get(letter)
        if value is None:
            return None
        total += -value if value < previous else value
        previous = max(previous, value)
    return total


def short_title(text, limit=110):
    """Take the heading words from a line whose heading runs into the paragraph."""
    text = text.strip()
    stop = re.search(r"\.(\s|$)", text)
    if stop:
        text = text[: stop.start()]
    return text[:limit].strip()


def find_headings(lines):
    """
    Return (style, headings). Each heading is a dictionary with:
      line  - index of the line it is on
      level - 1 for article / clause, 2 for section
      major - article number, minor - section number (0 for an article)
      label - how it is written ("Article VIII", "Section 8.3")
      title - the heading words
    """
    top_count = sum(1 for line in lines if len(line) < 100 and TOP_RE.match(line))
    style = "article_section" if top_count >= 3 else "clause"

    headings = []
    for index, line in enumerate(lines):
        # Top level: "ARTICLE VIII ..." or "SECTION 8 - ..." (short lines only),
        # or "8. TERMINATION" in clause-style agreements.
        if style == "article_section" and len(line) < 100:
            match = TOP_RE.match(line)
            if match:
                number = int(match.group(2)) if match.group(2).isdigit() else roman_to_int(match.group(2))
                title = match.group(3).strip()
                # The title is often on the next line ("ARTICLE VIII" / "TERMINATION").
                if not title and index + 1 < len(lines) and len(lines[index + 1]) < 100:
                    title = lines[index + 1].strip()
                # In a table of contents the title ends with a page number; drop it.
                title = re.sub(r"\s+\d{1,3}$", "", title)
                if number:
                    headings.append({"line": index, "level": 1, "major": number, "minor": 0,
                                     "label": f"{match.group(1).title()} {match.group(2)}", "title": title})
                    continue
        if style == "clause":
            match = CLAUSE_RE.match(line)
            if match:
                headings.append({"line": index, "level": 1, "major": int(match.group(1)), "minor": 0,
                                 "label": f"Clause {match.group(1)}", "title": match.group(2).strip()})
                continue

        # Second level: "Section 8.3 Termination Fee." or just "8.3 Termination Fee."
        match = SECTION_RE.match(line) or BARE_SECTION_RE.match(line)
        if match:
            major, minor = int(match.group(1)), int(match.group(2))
            word = "Section" if style != "clause" else "Clause"
            headings.append({"line": index, "level": 2, "major": major, "minor": minor,
                             "label": f"{word} {major}.{minor}", "title": short_title(match.group(3) or "")})
    return style, headings


def chunk_agreement(text):
    """
    Split cleaned text into chunks. Returns a dictionary with:
      style    - which heading style was detected
      chunks   - the section map (list of dictionaries with start/end offsets)
      warnings - things that look wrong and should be checked by a human
    """
    lines = text.split("\n")
    # Character offset where each line starts, so chunks can point into the text.
    offsets, position = [], 0
    for line in lines:
        offsets.append(position)
        position += len(line) + 1
    offsets.append(len(text))

    style, headings = find_headings(lines)
    warnings = []

    # --- Where does the signature page start? (end of the main agreement) ---
    signature_line = next((i for i, line in enumerate(lines) if SIGNATURE_RE.search(line)), None)
    if signature_line is None:
        signature_line = len(lines)
        warnings.append("No 'IN WITNESS WHEREOF' signature line found; annexes are not separated")

    # --- Where does the body start? ---
    # The table of contents lists Article I first; the real Article I is the
    # LAST "number 1" heading that comes before the signature page.
    starts = [h for h in headings if h["level"] == 1 and h["major"] == 1 and h["line"] < signature_line]
    if not starts:
        starts = [h for h in headings if h["major"] == 1 and h["minor"] == 1 and h["line"] < signature_line]
    if starts:
        body_line = starts[-1]["line"]
    else:
        body_line = 0
        warnings.append("Could not find the first article/section; the whole text is treated as body")

    # --- Keep only headings that follow the numbering in order. ---
    # This rejects paragraphs that merely begin with a cross-reference
    # such as "Section 9.2 shall survive ...".
    accepted, major, minor = [], 0, 0
    saw_top_level = any(h["level"] == 1 for h in headings)
    for heading in headings:
        if not (body_line <= heading["line"] < signature_line):
            continue
        if heading["level"] == 1:
            if heading["major"] == major + 1:
                accepted.append(heading)
                major, minor = heading["major"], 0
        else:
            same_article = heading["major"] == major
            next_article = (not saw_top_level) and heading["major"] == major + 1
            if same_article and minor < heading["minor"] <= minor + 3:
                accepted.append(heading)
                minor = heading["minor"]
            elif next_article and heading["minor"] <= 3:
                accepted.append(heading)
                major, minor = heading["major"], heading["minor"]

    chunks = []

    def add_chunk(chunk_id, kind, heading, article, start_line, end_line):
        start, end = offsets[start_line], offsets[end_line]
        if end > start:
            chunks.append({"id": chunk_id, "kind": kind, "heading": heading, "article": article,
                           "start": start, "end": end, "chars": end - start})

    # --- Front matter (cover page + table of contents) and preamble (parties + recitals) ---
    toc_lines = [h["line"] for h in headings if h["line"] < body_line]
    preamble_line = (toc_lines[-1] + 1) if toc_lines else 0
    for index in range(body_line - 1, preamble_line - 1, -1):
        # The preamble is the long paragraph that opens "This AGREEMENT AND PLAN OF MERGER, dated as of ..."
        if len(lines[index]) > 150 and PREAMBLE_RE.match(lines[index]):
            preamble_line = index
    add_chunk("Front matter", "front_matter", "Cover page and table of contents", "", 0, preamble_line)
    add_chunk("Preamble", "preamble", "Parties and recitals", "", preamble_line, body_line)

    # --- Body: one chunk per accepted heading ---
    article_name = ""
    for number, heading in enumerate(accepted):
        end_line = accepted[number + 1]["line"] if number + 1 < len(accepted) else signature_line
        if heading["level"] == 1:
            article_name = f"{heading['label']} {heading['title']}".strip()
            add_chunk(heading["label"], "article", heading["title"], article_name, heading["line"], end_line)
        else:
            add_chunk(heading["label"], "section", heading["title"], article_name, heading["line"], end_line)
    if not accepted:
        add_chunk("Body", "body", "Unsplit agreement text", "", body_line, signature_line)

    # --- After the signature page: signatures, then annexes / exhibits ---
    annex_starts, last_id = [], None
    for index in range(signature_line, len(lines)):
        match = ANNEX_RE.match(lines[index])
        if match:
            annex_id = f"{match.group(1).title()} {match.group(2)}"
            if annex_id != last_id:  # page headers repeat the annex name; only split once
                title = match.group(3).strip(" .:-–—")
                # The title is often on the next line ("ANNEX I" / "CONDITIONS TO THE OFFER").
                if not title and index + 1 < len(lines) and len(lines[index + 1]) < 100:
                    title = lines[index + 1].strip()
                annex_starts.append((index, annex_id, title))
                last_id = annex_id
    first_annex = annex_starts[0][0] if annex_starts else len(lines)
    add_chunk("Signatures", "signatures", "Signature pages", "", signature_line, first_annex)
    for number, (line, annex_id, title) in enumerate(annex_starts):
        end_line = annex_starts[number + 1][0] if number + 1 < len(annex_starts) else len(lines)
        add_chunk(annex_id, "annex", title, "", line, end_line)

    # --- Sanity checks ---
    sections = [h for h in accepted if h["level"] == 2]
    if len(sections) < 20:
        warnings.append(f"Only {len(sections)} sections found; a merger agreement normally has 60+")
    seen = {}
    for heading in sections:
        seen.setdefault(heading["major"], []).append(heading["minor"])
    for article, minors in sorted(seen.items()):
        missing = [m for m in range(1, max(minors) + 1) if m not in minors]
        if missing:
            warnings.append(f"Article {article}: section number(s) missing from the map: "
                            + ", ".join(f"{article}.{m}" for m in missing))
    biggest = max(chunks, key=lambda c: c["chars"]) if chunks else None
    if biggest and biggest["chars"] > 120000:
        warnings.append(f"'{biggest['id']}' is very long ({biggest['chars']:,} characters); it may need a further split")

    return {"style": style, "chunks": chunks, "warnings": warnings}


def detect_agreement_type(text):
    """
    Say whether this looks like a standard US merger agreement.
    Unusual documents are flagged, not forced into the US template.
    """
    opening = text[:6000].lower()
    whole = text.lower()
    notes = []

    if "scheme of arrangement" in whole[:60000]:
        template = "scheme_of_arrangement"
        notes.append("Mentions a scheme of arrangement: UK/Irish-style deal, US merger template may not fit")
    elif "agreement and plan of merger" in opening:
        template = "us_merger_agreement"
    else:
        template = "unknown"
        notes.append("Does not open with 'Agreement and Plan of Merger'; check what kind of document this is")

    if "transaction agreement" in opening:
        notes.append("Titled 'Transaction Agreement' rather than merger agreement")
    if "minimum condition" in whole or "minimum tender condition" in whole:
        notes.append("Mentions a minimum (tender) condition: likely a tender offer followed by a merger")
    if "contingent value right" in whole:
        notes.append("Mentions contingent value rights (CVRs)")

    return {"template": template, "notes": notes}
