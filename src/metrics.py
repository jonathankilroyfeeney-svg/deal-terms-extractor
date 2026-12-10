"""
metrics.py - numbers worked out FROM the extracted terms (no AI, no downloads).

For each deal:
  target_fee_pct_equity     target termination fee as a % of equity value
  reverse_fee_pct_equity    reverse termination fee as a % of equity value
  days_signing_to_outside   days from signing to the (first) outside date
  mae_carveout_count        how many MAE carve-outs the tool listed
  mae_clinical_regulatory_carveout   yes / no
  deal_structure            one_step_merger / tender_offer_merger / scheme / other

Two rules keep these honest:
  - A metric is only worked out from answers whose status is "found". If an
    input is "uncertain" or "not_found", the metric is left blank and the
    reason is written in the notes column. Nothing is estimated.
  - Equity value is NOT in the agreement. You type it into deals.csv
    (column equity_value_usd) from the press release or proxy. If it is blank,
    the two fee percentages are blank.
"""

from datetime import date


def found_value(fields, name):
    """The value of a field, but only if the tool marked it 'found'. Otherwise None."""
    field = fields.get(name) or {}
    if field.get("status") != "found":
        return None
    value = field.get("value")
    return None if value in ("", [], None) else value


def parse_equity_value(text):
    """'43,000,000,000' or '$43000000000' -> 43000000000.0. Blank or unreadable -> None."""
    cleaned = (text or "").replace(",", "").replace("$", "").strip()
    try:
        number = float(cleaned)
    except ValueError:
        return None
    return number if number > 0 else None


def percent_of(part, whole):
    """part as a percentage of whole, rounded to 2 places. None if either is missing."""
    if part is None or whole is None:
        return None
    return round(100.0 * float(part) / whole, 2)


def days_between(start_text, end_text):
    """Days from one YYYY-MM-DD date to another. None if either is missing or unreadable."""
    try:
        return (date.fromisoformat(end_text) - date.fromisoformat(start_text)).days
    except (TypeError, ValueError):
        return None


def deal_metrics(deal_row, result):
    """
    deal_row: this deal's row from deals.csv.   result: its output/<deal>.json.
    Returns one flat dictionary of metrics plus a 'notes' text saying what is missing and why.
    """
    fields = result.get("fields", {})
    notes = []

    equity = parse_equity_value(deal_row.get("equity_value_usd"))
    if equity is None:
        notes.append("equity_value_usd is blank in deals.csv, so fee percentages are not calculated")

    # Optional deals.csv column: if the figure typed in is not a true equity value
    # (for example an enterprise value), say what it is, and it is labelled everywhere.
    basis = (deal_row.get("equity_value_basis") or "").strip()
    if equity is not None and basis:
        notes.append(f"fee percentages use {basis}, not equity value")

    target_fee = found_value(fields, "target_termination_fee_usd")
    reverse_fee = found_value(fields, "reverse_termination_fee_usd")
    for label, name, value in (("target termination fee", "target_termination_fee_usd", target_fee),
                               ("reverse termination fee", "reverse_termination_fee_usd", reverse_fee)):
        if value is None:
            notes.append(f"no fixed {label} ({(fields.get(name) or {}).get('status', 'not extracted')})")

    signing = found_value(fields, "signing_date")
    outside = found_value(fields, "outside_date")
    days = days_between(signing, outside)
    if days is None:
        notes.append("signing date or outside date not found, so days to outside date are not calculated")
    elif days <= 0:
        notes.append(f"outside date is not after the signing date ({days} days): check both")
        days = None

    carveouts = found_value(fields, "mae_carveouts")

    return {
        "deal_name": deal_row["deal_name"],
        "deal_structure": found_value(fields, "deal_structure"),
        "equity_value_usd": equity,
        "equity_value_basis": basis,
        "target_termination_fee_usd": target_fee,
        "target_fee_pct_equity": percent_of(target_fee, equity),
        "reverse_termination_fee_usd": reverse_fee,
        "reverse_fee_pct_equity": percent_of(reverse_fee, equity),
        "signing_date": signing,
        "outside_date": outside,
        "days_signing_to_outside": days,
        "mae_carveout_count": len(carveouts) if isinstance(carveouts, list) else None,
        "mae_clinical_regulatory_carveout": found_value(fields, "mae_clinical_regulatory_carveout"),
        "notes": "; ".join(notes),
    }


def structure_shares(all_metrics):
    """Count deals by structure. Returns [(structure, count)], largest first."""
    counts = {}
    for row in all_metrics:
        key = row["deal_structure"] or "not found"
        counts[key] = counts.get(key, 0) + 1
    return sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
