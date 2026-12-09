"""
extract_ai.py - ask Claude to extract deal terms, one field at a time.

What it does, in plain English:
  For each field it takes the relevant excerpts (chosen by locate.py), sends
  them to Claude with a precise question, and requires the answer in a fixed
  JSON shape: value, currency, quote, section, status, explanation.

Things worth knowing:
  - Claude only sees the excerpts, never the whole agreement.
  - Answers are saved in data/ai_cache/. Running again with the same excerpts
    and the same question costs nothing and gives the same answer.
  - Every call's token use and cost is written to output/api_usage_log.csv.
  - The model named in MODEL does not accept a "temperature" setting, so
    consistency comes from the fixed JSON shape and the cache instead.
  - A fallback model may answer if the main model declines a request. The
    model that actually answered is recorded with every field.
"""

import csv
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

import anthropic

from src import locate

PROJECT_DIR = Path(__file__).resolve().parent.parent
CACHE_DIR = PROJECT_DIR / "data" / "ai_cache"
USAGE_LOG = PROJECT_DIR / "output" / "api_usage_log.csv"

MODEL = os.environ.get("EXTRACTION_MODEL", "claude-sonnet-5-5")
EFFORT = "medium"

# US dollars per million tokens (input, output). Used only for the cost log.
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-haiku-5-5": (0.10, 0.50),
}

SYSTEM_PROMPT = """You extract one deal term at a time from excerpts of a public M&A agreement. \
Your answers go into a research dataset that lawyers will check against the source, so an honest \
"not found" is worth more than a plausible guess.

Rules:
- Use only the excerpts provided. Do not use anything you remember about this deal.
- quote: copy one short continuous passage (at most about 300 characters) exactly as written in an \
excerpt, character for character. Do not join separate passages, do not use "..." and do not correct \
anything. If the answer is a number, the quote must contain that number.
- section: the id of the excerpt the quote comes from, exactly as given in its section="..." attribute.
- value: for money, the full amount as a plain number in whole currency units (1290000000, not 1.29). \
Use null when there is no single number.
- currency: the ISO code (for example USD), or null if there is no money value.
- status: "found" when the excerpts state the term clearly; "not_found" when the excerpts do not \
contain it (leave quote and section empty and value null); "uncertain" when something is there but it \
is ambiguous, conditional, or does not fit the usual meaning of the term.
- explanation: one or two sentences on what you found and any caveat. If the excerpts are marked \
partial and you suspect the answer sits in omitted text, say so and use "uncertain" or "not_found".
- Some agreements are not US-style merger agreements (for example an Irish or UK scheme of \
arrangement). If the usual term does not exist but there is a near-equivalent, report it as \
"uncertain" and explain the difference rather than forcing it to fit."""

# What we ask for each field.
FIELD_QUESTIONS = {
    "target_termination_fee": (
        "The termination fee payable BY THE TARGET company (often called the Company Termination Fee) "
        "to the acquirer if the agreement is terminated in specified circumstances. Give the amount. "
        "Do not report a fee payable by the acquirer here."
    ),
    "reverse_termination_fee": (
        "The reverse termination fee: a fee payable BY THE ACQUIRER (parent) to the target if the "
        "agreement is terminated in specified circumstances, for example failure to obtain antitrust "
        "approval. Give the amount. Many agreements have none; if so, answer not_found. Do not report "
        "the target's own termination fee here."
    ),
    "price_per_share": (
        "The price per share that target shareholders receive at closing. Give the cash amount per "
        "share as the value. If the consideration also includes stock or a contingent value right "
        "(CVR), keep the value as the fixed cash amount per share and describe the other components "
        "in the explanation. If there is no fixed cash amount per share, use null and explain."
    ),
}

# The fixed shape every answer must have.
FIELD_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["found", "not_found", "uncertain"]},
        "value": {"anyOf": [{"type": "number"}, {"type": "null"}]},
        "currency": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "quote": {"type": "string"},
        "section": {"type": "string"},
        "explanation": {"type": "string"},
    },
    "required": ["status", "value", "currency", "quote", "section", "explanation"],
    "additionalProperties": False,
}


class ExtractionError(Exception):
    """Raised when one field could not be extracted (the run continues)."""


def build_prompt(deal, agreement_type, field, excerpts):
    """Put the excerpts first and the question last (works best for long documents)."""
    parts = ["<agreement_excerpts>"]
    for excerpt in excerpts:
        parts.append(
            f'<excerpt section="{excerpt["chunk_id"]}" heading="{excerpt["heading"]}" '
            f'partial="{str(excerpt["partial"]).lower()}">\n{excerpt["text"]}\n</excerpt>'
        )
    parts.append("</agreement_excerpts>")
    notes = "; ".join(agreement_type["notes"]) or "none"
    parts.append(
        f"Deal: {deal['deal_name']}. Acquirer: {deal['acquirer']}. Target: {deal['target']}.\n"
        f"Automatic notes about this document (may be wrong): {notes}.\n\n"
        f"Term to extract: {field}\n{FIELD_QUESTIONS[field]}"
    )
    return "\n".join(parts)


def call_claude(prompt):
    """Send one request. Returns (answer dictionary, usage dictionary)."""
    client = anthropic.Anthropic()
    try:
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            # If the main model declines a request, let a fallback model answer.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": FIELD_SCHEMA}},
        )
    except anthropic.AuthenticationError as error:
        raise SystemExit("The Anthropic API rejected the credentials. Check ANTHROPIC_API_KEY in .env.") from error
    except anthropic.RateLimitError as error:
        raise ExtractionError("Rate limited by the API even after retries") from error
    except anthropic.APIStatusError as error:
        raise ExtractionError(f"API error {error.status_code}: {error.message}") from error
    except anthropic.APIConnectionError as error:
        raise ExtractionError("Could not connect to the Anthropic API") from error

    if response.stop_reason == "refusal":
        raise ExtractionError("The model declined to answer this request")
    if response.stop_reason == "max_tokens":
        raise ExtractionError("The answer was cut off before it finished")

    text = next((block.text for block in response.content if block.type == "text"), None)
    if text is None:
        raise ExtractionError("The response contained no answer text")

    usage = {"model": response.model, "input_tokens": response.usage.input_tokens,
             "output_tokens": response.usage.output_tokens}
    return json.loads(text), usage


def cost_of(usage):
    """Cost in US dollars of one call, or None if we do not know the model's price."""
    if usage["model"] not in PRICES:
        return None
    input_price, output_price = PRICES[usage["model"]]
    return (usage["input_tokens"] * input_price + usage["output_tokens"] * output_price) / 1_000_000


def log_usage(deal_name, field, usage, cached):
    """Append one line to output/api_usage_log.csv."""
    USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
    is_new = not USAGE_LOG.exists()
    cost = 0.0 if cached else cost_of(usage)
    with open(USAGE_LOG, "a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if is_new:
            writer.writerow(["time", "deal", "field", "model", "input_tokens", "output_tokens",
                             "cost_usd", "from_cache"])
        writer.writerow([datetime.now().isoformat(timespec="seconds"), deal_name, field, usage["model"],
                         usage["input_tokens"], usage["output_tokens"],
                         "" if cost is None else f"{cost:.4f}", cached])
    return cost


def extract_field(deal, agreement_type, field, text, chunks, refresh=False):
    """
    Extract one field. Returns a dictionary with the answer plus:
      sections_sent - which excerpts the AI saw
      served_model  - which model answered
      cost_usd      - what this call cost (0 if it came from the cache)
    """
    excerpts = locate.find_relevant_text(text, chunks, field)
    sections_sent = [e["chunk_id"] + (" (partial)" if e["partial"] else "") for e in excerpts]

    # Nothing relevant found: do not spend money asking.
    if not excerpts:
        return {"status": "not_found", "value": None, "currency": None, "quote": "", "section": "",
                "explanation": "No section of the agreement contains any of the search phrases for this term.",
                "sections_sent": [], "served_model": None, "cost_usd": 0.0}

    prompt = build_prompt(deal, agreement_type, field, excerpts)
    key = hashlib.sha1(json.dumps([MODEL, EFFORT, SYSTEM_PROMPT, prompt, FIELD_SCHEMA]).encode("utf-8")).hexdigest()
    cache_file = CACHE_DIR / f"{key}.json"

    if cache_file.exists() and not refresh:
        saved = json.loads(cache_file.read_text(encoding="utf-8"))
        answer, usage, cached = saved["answer"], saved["usage"], True
    else:
        answer, usage = call_claude(prompt)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps({"answer": answer, "usage": usage}, indent=2), encoding="utf-8")
        cached = False

    cost = log_usage(deal["deal_name"], field, usage, cached)
    answer.update(sections_sent=sections_sent, served_model=usage["model"], cost_usd=cost,
                  from_cache=cached, input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"])
    return answer
