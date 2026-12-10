"""
locate.py - find the parts of an agreement that matter for one field.

What it does, in plain English:
  A merger agreement is far too long to send to the AI in full for every
  question, and most of it is irrelevant to any one term. For each field we
  search every chunk for tell-tale phrases ("Termination Fee", "Per Share
  Merger Consideration" ...), score the chunks, and keep the best ones up to a
  size budget.

  Short chunks are kept whole. Long chunks (definitions, representations) are
  cut down to just the paragraphs that contain a phrase, plus the paragraph
  before and after for context.
"""

import re

# Phrases that signal each field. Matching ignores upper/lower case.
FIELD_KEYWORDS = {
    "target_termination_fee": [
        r"termination fee", r"break[- ]?up fee", r"expenses? reimbursement",
        r"reimbursement (?:payment|amount)", r"termination payment",
        # Irish deals cap the reimbursement; the cap is a defined term.
        r"[\"“]cap[\"”]\s+means",
    ],
    "reverse_termination_fee": [
        r"reverse termination fee", r"parent termination fee", r"regulatory termination fee",
        r"antitrust termination fee", r"reverse (?:break[- ]?up )?fee", r"termination fee",
        # Irish / UK agreements say "payment" rather than "fee".
        r"reverse termination payment", r"termination payment",
    ],
    "price_per_share": [
        r"merger consideration", r"offer price", r"per share", r"scheme consideration",
        r"cash consideration", r"in cash,? without interest", r"exchange ratio",
        r"contingent value right",
        # The price is sometimes only in a definition: "Consideration" means US$116.50 in cash per each Company Share.
        r"consideration[\"”]?\s+means", r"in cash per",
    ],
}

# Chunks that are never useful as evidence.
SKIP_KINDS = {"front_matter", "signatures"}

WHOLE_CHUNK_LIMIT = 12000   # chunks up to this many characters are sent whole
EXCERPT_LIMIT = 15000       # cap on excerpts taken from one long chunk
TOTAL_BUDGET = 60000        # cap on everything sent for one field


def find_relevant_text(text, chunks, field):
    """
    Return the excerpts to send to the AI for this field, in document order.

    Each excerpt is a dictionary: chunk_id, heading, article, text, partial
    (True if only some paragraphs of the chunk are included) and score.
    """
    patterns = [re.compile(keyword, re.IGNORECASE) for keyword in FIELD_KEYWORDS[field]]

    candidates = []
    for chunk in chunks:
        if chunk["kind"] in SKIP_KINDS:
            continue
        body = text[chunk["start"]:chunk["end"]]
        hits = sum(len(pattern.findall(body)) for pattern in patterns)
        if hits == 0:
            continue
        # A phrase in the heading is a much stronger signal than one in the body.
        heading_hit = any(pattern.search(chunk["heading"]) for pattern in patterns)
        score = hits + (25 if heading_hit else 0)

        if chunk["chars"] <= WHOLE_CHUNK_LIMIT:
            excerpt, partial = body.strip(), False
        else:
            excerpt, partial = matching_paragraphs(body, patterns), True

        candidates.append({"chunk_id": chunk["id"], "heading": chunk["heading"], "article": chunk["article"],
                           "text": excerpt, "partial": partial, "score": score, "start": chunk["start"]})

    # Best first, until the budget is used up; then back into document order.
    chosen, used = [], 0
    for candidate in sorted(candidates, key=lambda c: -c["score"]):
        if used + len(candidate["text"]) > TOTAL_BUDGET:
            continue
        chosen.append(candidate)
        used += len(candidate["text"])
    return sorted(chosen, key=lambda c: c["start"])


def matching_paragraphs(body, patterns):
    """From a long chunk, keep paragraphs containing a phrase, with one paragraph either side."""
    lines = body.split("\n")
    keep = set()
    for index, line in enumerate(lines):
        if any(pattern.search(line) for pattern in patterns):
            keep.update({index - 1, index, index + 1})

    pieces, used, previous = [], 0, None
    for index in sorted(i for i in keep if 0 <= i < len(lines)):
        if used + len(lines[index]) > EXCERPT_LIMIT:
            break
        if previous is not None and index != previous + 1:
            pieces.append("[...]")  # shows the AI that text was left out here
        pieces.append(lines[index])
        used += len(lines[index])
        previous = index
    return "\n".join(pieces)
