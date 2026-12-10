"""
report.py - turn the per-deal results into a table, a workbook and charts.

Reads   output/<deal>.json (made by run.py) and deals.csv.
Writes  output/deals_extracted.csv    one row per deal: every value, its status, the metrics
        output/deals_extracted.xlsx   the same, formatted, plus the evidence behind every value
        output/charts/*.png           three charts

It makes no AI calls and no downloads, so it is free and quick to re-run.

Usage:
  python report.py
"""

import csv
import json
import re
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # draw to files; no window needed
import matplotlib.pyplot as plt
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from src.fields import all_fields
from src.metrics import deal_metrics, structure_shares

PROJECT_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_DIR / "output"
CHART_DIR = OUTPUT_DIR / "charts"

METRIC_COLUMNS = ["equity_value_usd", "target_fee_pct_equity", "reverse_fee_pct_equity",
                  "days_signing_to_outside", "mae_carveout_count"]

# Colours. Blue and orange were checked with a colour-blindness validator; text is never coloured.
BLUE, ORANGE = "#257de0", "#f47230"
INK, SOFT_INK, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
# Excel cell shading by status (the status is also always written out in words).
STATUS_FILL = {"uncertain": "FFF2CC", "not_found": "EDEDED"}
HEADER_FILL = "1F3864"

STRUCTURE_LABELS = {"one_step_merger": "One-step merger", "tender_offer_merger": "Tender offer + merger",
                    "scheme": "Scheme of arrangement", "other": "Other", "not found": "Not found"}


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def as_cell(value):
    """Any value -> something a spreadsheet cell can hold. Lists become '; '-separated text."""
    if value is None or value == []:
        return ""
    if isinstance(value, list):
        return "; ".join(str(item) for item in value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def safe_text(value):
    """
    Text that starts with = + - or @ is run as a FORMULA by Excel. Quotes come from
    documents we did not write, so put an apostrophe in front to keep them plain text.
    Numbers are left alone.
    """
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def load_results():
    """Returns a list of (deals.csv row, output json, metrics) for every deal that has output."""
    with open(PROJECT_DIR / "deals.csv", newline="", encoding="utf-8-sig") as handle:
        deals = list(csv.DictReader(handle))
    loaded = []
    for deal in deals:
        path = OUTPUT_DIR / f"{slugify(deal['deal_name'])}.json"
        if not path.exists():
            print(f"  skipped - {deal['deal_name']}: no output yet (run run.py first)")
            continue
        result = json.loads(path.read_text(encoding="utf-8"))
        if not result.get("fields"):
            print(f"  skipped - {deal['deal_name']}: output has no AI answers (run run.py without --no-ai)")
            continue
        loaded.append((deal, result, deal_metrics(deal, result)))
    return loaded


# ---------------------------------------------------------------- CSV

def write_csv(loaded, field_names):
    header = ["deal_name", "agreement_type", "exhibit_url"]
    for name in field_names:
        header += [name, f"{name}_status"]
    header += METRIC_COLUMNS + ["metric_notes"]

    path = OUTPUT_DIR / "deals_extracted.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:  # utf-8-sig so Excel opens it cleanly
        writer = csv.writer(handle)
        writer.writerow(header)
        for deal, result, metrics in loaded:
            row = [deal["deal_name"], result["agreement_type"]["template"], result["exhibit_url"]]
            for name in field_names:
                field = result["fields"].get(name, {})
                row += [as_cell(field.get("value")), field.get("status", "")]
            row += [as_cell(metrics[column]) for column in METRIC_COLUMNS] + [metrics["notes"]]
            writer.writerow([safe_text(cell) for cell in row])
    return path


# ---------------------------------------------------------------- Excel

def style_sheet(sheet, widths, wrap_from_row=2):
    """Header row in white-on-navy, frozen; set column widths; wrap long text."""
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=HEADER_FILL)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    sheet.freeze_panes = "B2"
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=wrap_from_row):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    sheet.auto_filter.ref = sheet.dimensions


def shade(cell, status):
    if status in STATUS_FILL:
        cell.fill = PatternFill("solid", fgColor=STATUS_FILL[status])


def write_excel(loaded, fields):
    book = Workbook()

    # Sheet 1: Terms - one row per FIELD, one column per deal (reads better than 23 columns across).
    terms = book.active
    terms.title = "Terms"
    terms.append(["Field"] + [deal["deal_name"] for deal, _, _ in loaded])
    for name in fields:
        terms.append([name] + [as_cell(result["fields"].get(name, {}).get("value")) for _, result, _ in loaded])
        for column, (_, result, _) in enumerate(loaded, start=2):
            status = result["fields"].get(name, {}).get("status")
            cell = terms.cell(row=terms.max_row, column=column)
            shade(cell, status)
            if status == "not_found":
                cell.value = "not found"
            elif status == "uncertain":
                cell.value = f"UNCERTAIN: {cell.value}" if cell.value != "" else "UNCERTAIN (see Evidence)"
    style_sheet(terms, [34] + [48] * len(loaded))
    for row in terms.iter_rows(min_row=2, max_col=1):
        row[0].font = Font(bold=True)

    # Sheet 2: Metrics.
    metrics_sheet = book.create_sheet("Metrics")
    columns = ["deal_name", "deal_structure", "equity_value_usd", "target_termination_fee_usd", "target_fee_pct_equity",
               "reverse_termination_fee_usd", "reverse_fee_pct_equity", "signing_date", "outside_date",
               "days_signing_to_outside", "mae_carveout_count", "mae_clinical_regulatory_carveout", "notes"]
    metrics_sheet.append(columns)
    for _, _, metrics in loaded:
        metrics_sheet.append([as_cell(metrics[column]) for column in columns])
    style_sheet(metrics_sheet, [30, 22, 18, 20, 14, 20, 14, 13, 13, 14, 12, 16, 70])
    for row in metrics_sheet.iter_rows(min_row=2):
        for index in (2, 3, 5):       # the dollar columns
            row[index].number_format = "#,##0"
        for index in (4, 6):          # the percentage columns (already in percent units)
            row[index].number_format = '0.00"%"'

    # Sheet 3: Evidence - one row per deal and field, with the quote behind it.
    evidence = book.create_sheet("Evidence")
    evidence.append(["Deal", "Field", "Value", "Status", "Section cited", "Quote", "Quote check",
                     "Checks failed", "Tool's reasoning"])
    for deal, result, _ in loaded:
        for name in fields:
            field = result["fields"].get(name)
            if not field:
                continue
            checks = field.get("verification", {})
            evidence.append([deal["deal_name"], name, as_cell(field.get("value")), field.get("status"),
                             field.get("section") or "", field.get("quote") or "", checks.get("quote_match", ""),
                             "; ".join(checks.get("problems", [])), field.get("explanation") or ""])
            shade(evidence.cell(row=evidence.max_row, column=4), field.get("status"))
    style_sheet(evidence, [28, 32, 50, 12, 15, 70, 15, 35, 60])

    # Sheet 4: Rules vs AI on the fields the rules-only baseline attempts.
    baseline = book.create_sheet("Rules vs AI")
    baseline.append(["Deal", "Field", "AI value", "AI status", "Rules-only value", "Rules-only status", "Same?"])
    for deal, result, _ in loaded:
        for name, answer in result.get("regex_baseline", {}).items():
            ai = result["fields"].get(name, {})
            same = "yes" if ai.get("value") == answer.get("value") else "NO"
            baseline.append([deal["deal_name"], name, as_cell(ai.get("value")), ai.get("status", ""),
                             as_cell(answer.get("value")), answer.get("status", ""), same])
    style_sheet(baseline, [30, 32, 20, 12, 20, 16, 8])

    # Sheet 5: how to read the workbook.
    notes = book.create_sheet("Read me")
    for line in [
        ["How to read this workbook"],
        ["Terms: what the tool extracted. Unshaded = found, with a quote that was checked against the agreement."],
        ["Yellow, starting UNCERTAIN = the tool was unsure, or a check failed. Read the Evidence sheet before relying on it."],
        ["Grey 'not found' = the tool did not find the term. This can mean the agreement has none, or that the tool missed it."],
        ["Evidence: the exact quote, the section cited and the tool's reasoning for every value."],
        ["Metrics: calculated only from values marked found. Blank = an input was missing; the notes column says which."],
        ["Equity value is typed by hand into deals.csv; it is not taken from the agreement."],
        ["This is an extraction aid, not legal advice. Check every value against the agreement before relying on it."],
    ]:
        notes.append(line)
    notes["A1"].font = Font(bold=True, size=13)
    notes.column_dimensions["A"].width = 120

    # Last step: make sure no cell in any sheet can be read by Excel as a formula.
    for sheet in book:
        for row in sheet.iter_rows():
            for cell in row:
                if safe_text(cell.value) != cell.value:
                    cell.value = safe_text(cell.value)

    path = OUTPUT_DIR / "deals_extracted.xlsx"
    book.save(path)
    return path


# ---------------------------------------------------------------- Charts

def new_chart(title, subtitle, rows):
    """A plain horizontal-bar chart frame: title top-left, light vertical gridlines, no box."""
    figure, axes = plt.subplots(figsize=(7.2, 1.5 + 0.62 * rows), dpi=200)
    figure.text(0.02, 0.97, title, fontsize=12, fontweight="bold", color=INK, va="top")
    figure.text(0.02, 0.97 - 0.34 / figure.get_figheight(), subtitle, fontsize=8.5, color=SOFT_INK, va="top")
    for side in ("top", "right", "left"):
        axes.spines[side].set_visible(False)
    axes.spines["bottom"].set_color(AXIS)
    axes.grid(axis="x", color=GRID, linewidth=0.8)
    axes.set_axisbelow(True)
    axes.tick_params(axis="both", length=0, labelsize=9, colors=SOFT_INK)
    axes.invert_yaxis()  # first row at the top
    return figure, axes


def save_chart(figure, name):
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    path = CHART_DIR / name
    top = 1 - 0.85 / figure.get_figheight()   # leave room for the title and subtitle
    figure.tight_layout(rect=(0, 0, 1, top))
    figure.savefig(path, facecolor="white")
    plt.close(figure)
    return path


def chart_fee_percent(all_metrics):
    """Target and reverse termination fee as % of equity value, one pair of bars per deal."""
    rows = [m for m in all_metrics if m["equity_value_usd"] is not None]
    if not rows:
        return None
    figure, axes = new_chart("Termination fees as a share of equity value",
                             f"Per cent of equity value unless marked. {len(rows)} deal(s); values from deal announcements, typed into deals.csv.",
                             len(rows) * 1.6)
    longest = max([m[key] or 0 for m in rows for key in ("target_fee_pct_equity", "reverse_fee_pct_equity")] + [1])
    for index, m in enumerate(rows):
        for offset, key, colour in ((-0.19, "target_fee_pct_equity", BLUE), (0.19, "reverse_fee_pct_equity", ORANGE)):
            value = m[key]
            if value is None:
                # The tool found no fixed fee: say so in words instead of drawing a zero bar.
                axes.text(longest * 0.01, index + offset, "no fixed fee found", va="center", fontsize=8, color=SOFT_INK, style="italic")
                continue
            axes.barh(index + offset, value, height=0.32, color=colour)
            axes.text(value + longest * 0.01, index + offset, f"{value:.1f}%", va="center", fontsize=8.5, color=INK)
    axes.set_yticks(range(len(rows)))
    # A deal whose figure is not a true equity value says so under its name.
    axes.set_yticklabels([m["deal_name"] + (f"\n(% of {m['equity_value_basis']})" if m["equity_value_basis"] else "")
                          for m in rows], color=INK)
    axes.set_xlim(0, longest * 1.15)
    axes.xaxis.set_major_formatter(lambda value, _: f"{value:g}%")
    handles = [plt.Rectangle((0, 0), 1, 1, color=BLUE), plt.Rectangle((0, 0), 1, 1, color=ORANGE)]
    figure.legend(handles, ["Target termination fee", "Reverse termination fee (paid by acquirer)"],
                  loc="upper right", bbox_to_anchor=(0.99, 0.995), fontsize=8, frameon=False, labelcolor=SOFT_INK)
    return save_chart(figure, "termination_fee_pct.png")


def chart_structures(all_metrics):
    """How many deals use each structure."""
    shares = structure_shares(all_metrics)
    figure, axes = new_chart("Deal structures", f"Number of deals, out of {len(all_metrics)} in the sample.", len(shares))
    for index, (_, count) in enumerate(shares):
        axes.barh(index, count, height=0.38, color=BLUE)
        axes.text(count + 0.05, index, str(count), va="center", fontsize=9, color=INK)
    axes.set_yticks(range(len(shares)))
    axes.set_yticklabels([STRUCTURE_LABELS.get(name, name) for name, _ in shares], color=INK)
    axes.set_xlim(0, max(count for _, count in shares) + 0.6)
    axes.xaxis.set_major_locator(matplotlib.ticker.MultipleLocator(1))
    return save_chart(figure, "deal_structures.png")


def chart_days_to_outside(all_metrics):
    """Days from signing to the first outside date, longest first."""
    rows = sorted([m for m in all_metrics if m["days_signing_to_outside"] is not None],
                  key=lambda m: -m["days_signing_to_outside"])
    if not rows:
        return None
    figure, axes = new_chart("Time allowed to close: signing to outside date",
                             f"Days to the first outside date, before any extension. {len(rows)} deal(s).", len(rows))
    longest = rows[0]["days_signing_to_outside"]
    for index, m in enumerate(rows):
        axes.barh(index, m["days_signing_to_outside"], height=0.38, color=BLUE)
        axes.text(m["days_signing_to_outside"] + longest * 0.01, index, str(m["days_signing_to_outside"]),
                  va="center", fontsize=9, color=INK)
    axes.set_yticks(range(len(rows)))
    axes.set_yticklabels([m["deal_name"] for m in rows], color=INK)
    axes.set_xlim(0, longest * 1.1)
    return save_chart(figure, "days_to_outside_date.png")


# ---------------------------------------------------------------- main

def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    plt.rcParams["font.family"] = ["Segoe UI", "DejaVu Sans"]

    loaded = load_results()
    if not loaded:
        print("Nothing to report. Run run.py first.")
        return
    fields = all_fields()
    all_metrics = [metrics for _, _, metrics in loaded]

    print(f"Wrote {write_csv(loaded, list(fields))}")
    print(f"Wrote {write_excel(loaded, fields)}")
    for chart, reason in ((chart_structures(all_metrics), ""),
                          (chart_days_to_outside(all_metrics), "no deal has both a signing date and an outside date"),
                          (chart_fee_percent(all_metrics), "equity_value_usd is blank for every deal in deals.csv")):
        print(f"Wrote {chart}" if chart else f"Chart skipped: {reason}")

    print("\nMetrics:")
    for m in all_metrics:
        def pct(value):
            return "-" if value is None else f"{value:.2f}%"
        print(f"  {m['deal_name']:<32} {m['deal_structure'] or '-':<20} target fee {pct(m['target_fee_pct_equity']):<7} "
              f"reverse fee {pct(m['reverse_fee_pct_equity']):<7} days to outside date {m['days_signing_to_outside'] or '-':<5} "
              f"MAE carve-outs {m['mae_carveout_count'] or '-'} (clinical/regulatory: {m['mae_clinical_regulatory_carveout'] or '-'})")
        if m["notes"]:
            print(f"      note: {m['notes']}")


if __name__ == "__main__":
    main()
