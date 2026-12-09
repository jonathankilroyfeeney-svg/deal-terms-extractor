"""
clean.py - turn a downloaded agreement (HTML or plain text) into clean text.

What it does, in plain English:
  - Removes all HTML tags, scripts and styles.
  - Puts every paragraph / table row / heading on its own line, so a section
    heading such as "Section 8.3 Termination Fee." starts a line.
  - Keeps the words of the agreement exactly as filed (so quotes can later be
    checked against this text), but drops page-number lines and
    "Table of Contents" page headers, which are not part of the agreement.
"""

import re
from pathlib import Path

from bs4 import BeautifulSoup

# HTML tags that start a new line when shown in a browser.
BLOCK_TAGS = [
    "p", "div", "tr", "table", "li", "ul", "ol", "hr", "center", "blockquote", "pre",
    "h1", "h2", "h3", "h4", "h5", "h6",
]

# A character that never appears in filings; we use it to mark line breaks
# while we tidy up the spacing, then turn it into real line breaks.
LINE_MARK = ""

# Lines that are page furniture rather than agreement text.
PAGE_NUMBER_LINE = re.compile(r"^(?:-\s*)?(?:\d{1,3}|[A-Z]{1,2}-\d{1,3}|[ivxlc]{1,7})(?:\s*-)?$")
TOC_LINK_LINE = re.compile(r"^table of contents$", re.IGNORECASE)


def html_to_text(html):
    """Convert an HTML agreement to clean text, one paragraph per line."""
    soup = BeautifulSoup(html, "html.parser")

    # Remove things that are never agreement text.
    for tag in soup(["script", "style", "head"]):
        tag.decompose()
    for tag in soup.find_all(style=re.compile(r"display\s*:\s*none", re.IGNORECASE)):
        tag.decompose()

    # Mark where line breaks belong.
    for tag in soup.find_all("br"):
        tag.replace_with(LINE_MARK)
    for tag in soup.find_all(BLOCK_TAGS):
        tag.insert_before(LINE_MARK)
        tag.append(LINE_MARK)
    for tag in soup.find_all(["td", "th"]):
        tag.append(" ")  # keep table cells from running together

    return tidy_text(soup.get_text())


def tidy_text(text):
    """Normalise spacing, drop empty lines and page furniture."""
    # Plain-text files have real line breaks; treat blank lines as paragraph breaks.
    if LINE_MARK not in text:
        text = re.sub(r"\r\n?", "\n", text)
        text = re.sub(r"\n\s*\n", LINE_MARK, text)

    text = text.replace(" ", " ")   # non-breaking space -> normal space
    text = re.sub(r"[​﻿]", "", text)  # invisible characters
    text = re.sub(r"\s+", " ", text)     # any run of whitespace -> one space

    lines = []
    for line in text.split(LINE_MARK):
        line = line.strip()
        if not line:
            continue
        if PAGE_NUMBER_LINE.match(line) or TOC_LINK_LINE.match(line):
            continue
        lines.append(line)
    return "\n".join(lines) + "\n"


def file_to_text(path):
    """Read a cached file and return clean text, whatever its format."""
    path = Path(path)
    raw = path.read_bytes().decode("utf-8", errors="replace")
    looks_like_html = bool(re.search(r"<\s*(html|body|div|p|table)\b", raw[:20000], re.IGNORECASE))
    return html_to_text(raw) if looks_like_html else tidy_text(raw)
