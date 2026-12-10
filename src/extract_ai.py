"""
extract_ai.py - ask Claude to extract deal terms, one topic at a time.

What it does, in plain English:
  For each topic in fields.py it takes the relevant excerpts (chosen by
  locate.py), sends them to Claude with the topic's question, and requires the
  answer in a fixed JSON shape: for every field a value, quote, section,
  status and explanation.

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
from src.fields import TOPICS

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

SYSTEM_PROMPT = """You extract deal terms from excerpts of a public M&A agreement. Your answers go \
into a research dataset that lawyers will check against the source, so an honest "not found" is \
worth more than a plausible guess.

You are asked about one topic at a time and must answer every field listed for it.

Rules for every field:
- Use only the excerpts provided. Do not use anything you remember about this deal.
- quote: copy one short continuous passage (at most about 300 characters) exactly as written in an \
excerpt, character for character. Do not join separate passages, do not use "..." and do not correct \
anything. If the value is a number or a date, the quote must contain that number or date.
- section: the id of the excerpt the quote comes from, exactly as given in its section="..." attribute.
- status: "found" when the excerpts state the term clearly; "not_found" when the excerpts do not \
contain it (quote and section empty, value null or an empty list); "uncertain" when something is \
there but it is ambiguous, conditional, or does not fit the usual meaning of the term.
- explanation: one or two sentences on what you found and any caveat. If an excerpt is marked \
partial and you suspect the answer sits in omitted text, say so and use "uncertain" or "not_found".

Rules for values:
- Money: the full amount as a plain number in whole currency units (1290000000, not 1.29), with \
the ISO currency code in "currency".
- Dates: YYYY-MM-DD.
- Lists: short plain-language items, one idea each, no numbering.
- Fixed options and yes/no: exactly one of the allowed values.
- A "no" that rests on something being absent from the excerpts has no passage to quote: leave \
quote and section empty, keep status "found" only if the excerpts clearly cover the place where it \
would appear, and say so in the explanation.

Some agreements are not US-style merger agreements (for example an Irish or UK scheme of \
arrangement). If the usual term does not exist but there is a near-equivalent, report it as \
"uncertain" and explain the difference rather than forcing it to fit."""


class ExtractionError(Exception):
    """Raised when one topic could not be extracted (the run continues)."""


def value_schema(spec):
    """The JSON shape of a field's value, depending on its kind."""
    kind = spec["kind"]
    if kind == "number":
        return {"anyOf": [{"type": "number"}, {"type": "null"}]}
    if kind == "list":
        return {"type": "array", "items": {"type": "string"}}
    if kind == "enum":
        return {"anyOf": [{"type": "string", "enum": spec["options"]}, {"type": "null"}]}
    if kind == "yes_no":
        return {"anyOf": [{"type": "string", "enum": ["yes", "no"]}, {"type": "null"}]}
    return {"anyOf": [{"type": "string"}, {"type": "null"}]}  # text and date


def topic_schema(topic):
    """The fixed shape of a whole answer: one object per field."""
    properties = {}
    for name, spec in topic["fields"].items():
        field_properties = {
            "status": {"type": "string", "enum": ["found", "not_found", "uncertain"]},
            "value": value_schema(spec),
            "quote": {"type": "string"},
            "section": {"type": "string"},
            "explanation": {"type": "string"},
        }
        if spec["kind"] == "number":
            field_properties["currency"] = {"anyOf": [{"type": "string"}, {"type": "null"}]}
        properties[name] = {"type": "object", "properties": field_properties,
                            "required": list(field_properties), "additionalProperties": False}
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def build_prompt(deal, agreement_type, topic, excerpts):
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
        f"Topic: {topic['question']}\n\nFields to answer:"
    )
    for name, spec in topic["fields"].items():
        parts.append(f"- {name} ({spec['kind']}): {spec['ask']}")
    return "\n".join(parts)


def call_claude(prompt, schema):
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
            output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}},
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


def log_usage(deal_name, topic_name, usage, cached):
    """Append one line to output/api_usage_log.csv."""
    USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
    is_new = not USAGE_LOG.exists()
    cost = 0.0 if cached else cost_of(usage)
    with open(USAGE_LOG, "a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if is_new:
            writer.writerow(["time", "deal", "field", "model", "input_tokens", "output_tokens",
                             "cost_usd", "from_cache"])
        writer.writerow([datetime.now().isoformat(timespec="seconds"), deal_name, topic_name, usage["model"],
                         usage["input_tokens"], usage["output_tokens"],
                         "" if cost is None else f"{cost:.4f}", cached])
    return cost


def empty_answer(spec, status, explanation):
    """A blank answer for one field (used when nothing was sent or the call failed)."""
    return {"status": status, "value": [] if spec["kind"] == "list" else None,
            "quote": "", "section": "", "explanation": explanation}


def extract_topic(deal, agreement_type, topic_name, text, chunks, refresh=False):
    """
    Extract every field of one topic.

    Returns (answers, info): answers maps field name -> answer dictionary;
    info says which excerpts were sent, which model answered and what it cost.
    """
    topic = TOPICS[topic_name]
    excerpts = locate.find_relevant_text(text, chunks, topic)
    info = {"sections_sent": [e["chunk_id"] + (" (partial)" if e["partial"] else "") for e in excerpts],
            "served_model": None, "cost_usd": 0.0, "from_cache": True, "input_tokens": 0, "output_tokens": 0}

    # Nothing relevant found: do not spend money asking.
    if not excerpts:
        reason = "No section of the agreement contains any of the search phrases for this topic."
        return {name: empty_answer(spec, "not_found", reason) for name, spec in topic["fields"].items()}, info

    prompt = build_prompt(deal, agreement_type, topic, excerpts)
    schema = topic_schema(topic)
    key = hashlib.sha1(json.dumps([MODEL, EFFORT, SYSTEM_PROMPT, prompt, schema]).encode("utf-8")).hexdigest()
    cache_file = CACHE_DIR / f"{key}.json"

    if cache_file.exists() and not refresh:
        saved = json.loads(cache_file.read_text(encoding="utf-8"))
        answers, usage, cached = saved["answer"], saved["usage"], True
    else:
        answers, usage = call_claude(prompt, schema)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps({"answer": answers, "usage": usage}, indent=2), encoding="utf-8")
        cached = False

    cost = log_usage(deal["deal_name"], topic_name, usage, cached)
    info.update(served_model=usage["model"], cost_usd=cost, from_cache=cached,
                input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"])
    return answers, info
