"""
locate.py - find the parts of an agreement that matter for one topic.

What it does, in plain English:
  A merger agreement is far too long to send to the AI in full for every
  question, and most of it is irrelevant to any one term. For each topic in
  fields.py we search every chunk for that topic's phrases, score the chunks,
  and keep the best ones up to the topic's size budget.

  Short chunks are kept whole. Long chunks (definitions, representations) are
  cut down to just the paragraphs that contain a phrase, plus the paragraph
  before and after. When the paragraph is a definition ("X" means ...), the
  lines that follow it are kept too, until the next definition starts, because
  long definitions such as Material Adverse Effect run over many lines.

Important limit: the AI can only find what this step shows it.
"""

import re

# Chunks that are never useful as evidence.
SKIP_KINDS = {"front_matter", "signatures"}

WHOLE_CHUNK_LIMIT = 20000   # chunks up to this many characters are sent whole
EXCERPT_LIMIT = 15000       # cap on excerpts taken from one long chunk
HEADING_BONUS = 25          # a phrase in the heading is a far stronger signal
DEFINITION_START = re.compile(r"^[\"“]")
MAX_DEFINITION_LINES = 40


def find_relevant_text(text, chunks, topic):
    """
    Return the excerpts to send to the AI for this topic, in document order.

    Each excerpt is a dictionary: chunk_id, heading, article, text, partial
    (True if only some paragraphs of the chunk are included) and score.
    """
    heading_patterns = [re.compile(k, re.IGNORECASE) for k in topic["heading_keywords"]]
    text_patterns = [re.compile(k, re.IGNORECASE) for k in topic["text_keywords"]]

    always, candidates = [], []
    for chunk in chunks:
        if chunk["kind"] in SKIP_KINDS:
            continue
        body = text[chunk["start"]:chunk["end"]]
        entry = {"chunk_id": chunk["id"], "heading": chunk["heading"], "article": chunk["article"],
                 "start": chunk["start"]}

        if chunk["id"] in topic["include_ids"]:
            always.append({**entry, "text": body.strip()[:WHOLE_CHUNK_LIMIT], "partial": False, "score": 999})
            continue

        hits = sum(len(pattern.findall(body)) for pattern in text_patterns)
        heading_hit = any(pattern.search(chunk["heading"]) for pattern in heading_patterns)
        if hits == 0 and not heading_hit:
            continue
        score = hits + (HEADING_BONUS if heading_hit else 0)

        if chunk["chars"] <= WHOLE_CHUNK_LIMIT:
            excerpt, partial = body.strip(), False
        elif hits:
            excerpt, partial = matching_paragraphs(body, text_patterns), True
        else:
            # Relevant by heading only, but too long to send whole: send the start.
            excerpt, partial = body[:EXCERPT_LIMIT].rsplit("\n", 1)[0], True
        candidates.append({**entry, "text": excerpt, "partial": partial, "score": score})

    # Best first, until the budget is used up; then back into document order.
    chosen, used = list(always), sum(len(e["text"]) for e in always)
    for candidate in sorted(candidates, key=lambda c: -c["score"]):
        if used + len(candidate["text"]) > topic["budget"]:
            continue
        chosen.append(candidate)
        used += len(candidate["text"])
    return sorted(chosen, key=lambda c: c["start"])


def matching_paragraphs(body, patterns):
    """From a long chunk, keep the paragraphs containing a phrase, with a little context."""
    lines = body.split("\n")
    keep = set()
    for index, line in enumerate(lines):
        if not any(pattern.search(line) for pattern in patterns):
            continue
        keep.update({index - 1, index, index + 1})
        # A definition can run over many lines: keep going until the next one starts.
        if DEFINITION_START.match(line):
            following = index + 1
            while (following < len(lines) and following - index <= MAX_DEFINITION_LINES
                   and not DEFINITION_START.match(lines[following])):
                keep.add(following)
                following += 1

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
