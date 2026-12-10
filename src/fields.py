"""
fields.py - the codebook: every term the tool extracts, in one place.

The terms are grouped into TOPICS. One topic = one question to the AI, answered
from one set of excerpts. For each topic this file says:

  include_ids       chunks that are always sent (for example the preamble)
  heading_keywords  phrases that, found in a section HEADING, make it relevant
  text_keywords     phrases that, found in a section's TEXT, make it relevant
  budget            the most characters of agreement text to send
  question          what the topic is about, in words written for the AI
  fields            the individual answers wanted. Each has a "kind":
                      number  a money amount            text   free text
                      date    a calendar date           list   several short items
                      enum    one of a fixed set of options
                      yes_no  "yes" or "no"

Keywords are regular expressions and ignore upper/lower case.
The field names match the column names in data/gold.csv.
"""

DEFINED_MAE = r"[\"“][^\"”]{0,30}material adverse (?:effect|change)[\"”]\s+(?:means|shall mean)"

TOPICS = {
    "parties": {
        "include_ids": ["Preamble"],
        "heading_keywords": [],
        "text_keywords": [],
        "budget": 15000,
        "question": "Who are the parties to this agreement, and on what date was it signed?",
        "fields": {
            "acquirer": {"kind": "text", "ask": "Legal name of the acquirer (often defined as Parent)."},
            "merger_sub": {"kind": "text", "ask": "Legal name of the acquirer's merger subsidiary or acquisition vehicle (Merger Sub, Purchaser, Acquirer Sub). not_found if there is none."},
            "target": {"kind": "text", "ask": "Legal name of the target company (often defined as the Company)."},
            "signing_date": {"kind": "date", "ask": "The date of the agreement ('dated as of ...')."},
        },
    },
    "deal_structure": {
        "include_ids": ["Preamble"],
        "heading_keywords": [r"^the merger", r"^the offer", r"merger of", r"\bscheme\b", r"effect of the merger"],
        "text_keywords": [r"251\(h\)", r"tender offer", r"scheme of arrangement", r"minimum (?:tender )?condition"],
        "budget": 30000,
        "question": "How is the acquisition structured?",
        "fields": {
            "deal_structure": {
                "kind": "enum",
                "options": ["one_step_merger", "tender_offer_merger", "scheme", "other"],
                "ask": "one_step_merger = a merger approved by a shareholder vote, with no tender offer. "
                       "tender_offer_merger = a tender offer followed by a back-end merger (often under DGCL 251(h)). "
                       "scheme = a court-sanctioned scheme of arrangement (UK, Irish and similar). "
                       "other = anything else; explain.",
            },
        },
    },
    "consideration": {
        # The recitals often state the price (always, in the tender offers seen so far),
        # so the preamble is always sent. Before this, the AI missed Icosavax's $15.00.
        "include_ids": ["Preamble"],
        "heading_keywords": [r"conversion of (?:shares|securities)", r"consideration", r"\boffer\b"],
        "text_keywords": [
            r"merger consideration", r"offer price", r"per share", r"scheme consideration",
            r"cash consideration", r"in cash,? without interest", r"exchange ratio", r"in cash per",
            # The price is sometimes only in a definition: "Consideration" means US$116.50 in cash per each Company Share.
            r"consideration[\"”]?\s+means",
            r"contingent value right", r"\bCVRs?\b", r"milestone payment", r"[\"“]milestone[\"”]",
        ],
        "budget": 60000,
        "question": "What do the target's shareholders receive for each share?",
        "fields": {
            "price_per_share_usd": {"kind": "number", "ask": "The fixed cash amount per share paid at closing. If there is no fixed cash amount (for example an all-stock deal), null and explain. Do not add any contingent payment to it."},
            "consideration_form": {"kind": "enum", "options": ["cash", "stock", "mixed", "cash_plus_cvr"],
                                   "ask": "cash = cash only. stock = acquirer shares only. mixed = cash and stock. cash_plus_cvr = cash plus a contingent value right."},
            "cvr_present": {"kind": "yes_no", "ask": "Do target shareholders receive a contingent value right (CVR) as part of the consideration? A CVR mentioned only as a defined term for something else does not count."},
            "cvr_milestone_summary": {"kind": "text", "ask": "If there is a CVR: what triggers payment, how much per CVR, and by what deadline. not_found if there is no CVR or the excerpts do not state the terms."},
        },
    },
    "target_termination_fee": {
        "include_ids": [],
        "heading_keywords": [r"termination fee", r"effects? of termination", r"expenses"],
        "text_keywords": [
            r"termination fee", r"break[- ]?up fee", r"expenses? reimbursement",
            r"reimbursement (?:payment|amount)", r"termination payment",
            # Irish deals cap the reimbursement; the cap is a defined term.
            r"[\"“]cap[\"”]\s+means",
        ],
        "budget": 60000,
        "question": "What must the TARGET pay the acquirer if the agreement is terminated?",
        "fields": {
            "target_termination_fee_usd": {"kind": "number", "ask": "Amount of the termination fee payable BY THE TARGET to the acquirer (often the Company Termination Fee). Do not report a fee payable by the acquirer."},
            "target_termination_fee_triggers": {"kind": "list", "ask": "The circumstances in which the target must pay it, one short item each (for example 'target terminates to accept a superior proposal')."},
        },
    },
    "reverse_termination_fee": {
        "include_ids": [],
        "heading_keywords": [r"termination fee", r"effects? of termination", r"expenses"],
        "text_keywords": [
            r"reverse termination fee", r"parent termination fee", r"regulatory termination fee",
            r"antitrust termination fee", r"reverse (?:break[- ]?up )?fee", r"termination fee",
            # Irish / UK agreements say "payment" rather than "fee".
            r"reverse termination payment", r"termination payment",
        ],
        "budget": 60000,
        "question": "What must the ACQUIRER pay the target if the agreement is terminated?",
        "fields": {
            "reverse_termination_fee_usd": {"kind": "number", "ask": "Amount of the reverse termination fee payable BY THE ACQUIRER to the target. Many agreements have none: then not_found. Do not report the target's own fee."},
            "reverse_termination_fee_triggers": {"kind": "list", "ask": "The circumstances in which the acquirer must pay it, one short item each. Empty list and not_found if there is no such fee."},
        },
    },
    "mae": {
        "include_ids": [],
        "heading_keywords": [r"material adverse effect"],
        "text_keywords": [DEFINED_MAE],
        "budget": 40000,
        "question": "How does the agreement define a Material Adverse Effect (or Material Adverse Change) on the TARGET?",
        "fields": {
            "mae_summary": {"kind": "text", "ask": "Two or three sentences: what counts as a material adverse effect on the target, and whether the carve-outs are subject to a 'disproportionate effect' exception."},
            "mae_carveouts": {"kind": "list", "ask": "Every carve-out (event or change that is excluded from counting as a material adverse effect), one short item each, in the order they appear."},
            "mae_clinical_regulatory_carveout": {"kind": "yes_no", "ask": "Is there a carve-out specific to the life-sciences business: clinical trial results or delays, FDA or other regulatory approval decisions, or similar? General 'changes in law' does not count."},
        },
    },
    "closing_conditions": {
        "include_ids": [],
        "heading_keywords": [r"conditions"],
        "text_keywords": [r"minimum (?:tender )?condition", r"offer conditions", r"conditions (?:to|of) the (?:offer|merger|closing|scheme|acquisition)"],
        "budget": 50000,
        "question": "What must happen before the deal can close?",
        "fields": {
            "closing_conditions": {"kind": "list", "ask": "The key closing conditions, one short item each: shareholder approval or minimum tender condition, HSR and other antitrust or regulatory approvals (name them), court sanction, no legal restraint, no material adverse effect, accuracy of representations, performance of covenants."},
        },
    },
    "outside_date": {
        "include_ids": [],
        "heading_keywords": [r"^termination"],
        "text_keywords": [r"outside date", r"end date", r"long[- ]?stop date", r"[\"“]termination date[\"”]"],
        "budget": 30000,
        "question": "By what date must the deal close before either side may walk away?",
        "fields": {
            "outside_date": {"kind": "date", "ask": "The initial outside date (also called End Date or Termination Date), before any extension. If the agreement states it only relative to another date, work it out if you can and say so in the explanation."},
            "outside_date_extensions": {"kind": "text", "ask": "Any extensions: to what date, automatic or at a party's election, and on what condition (for example antitrust approval still pending). not_found if there are none."},
        },
    },
    "governing_law": {
        "include_ids": [],
        "heading_keywords": [r"governing law", r"applicable (?:law|legal)", r"jurisdiction", r"\bvenue\b", r"\bforum\b"],
        "text_keywords": [r"governed by,? and construed", r"exclusive jurisdiction", r"court of chancery"],
        "budget": 25000,
        "question": "Which law governs the agreement, and where must disputes be brought?",
        "fields": {
            "governing_law": {"kind": "text", "ask": "The governing law, as a short name (for example 'Delaware'). If different laws govern different parts, give the main one and explain."},
            "forum": {"kind": "text", "ask": "The court(s) with jurisdiction over disputes, as a short name (for example 'Delaware Court of Chancery')."},
        },
    },
    "no_shop": {
        "include_ids": [],
        "heading_keywords": [r"solicit", r"go[- ]shop", r"acquisition proposals?", r"change of recommendation"],
        "text_keywords": [r"go[- ]shop", r"superior (?:proposal|offer)", r"fiduciary dut"],
        "budget": 45000,
        "question": "May the target look for or respond to competing bids?",
        "fields": {
            "go_shop_or_no_shop": {"kind": "enum", "options": ["go_shop", "no_shop"],
                                   "ask": "go_shop = the target may actively solicit competing bids for a period after signing. no_shop = the target may not solicit competing bids."},
            "fiduciary_out": {"kind": "yes_no", "ask": "May the target board change its recommendation or terminate the agreement to accept a superior proposal, in order to comply with its fiduciary duties?"},
        },
    },
}


def all_fields():
    """Every field name with its settings and the topic it belongs to, in order."""
    found = {}
    for topic_name, topic in TOPICS.items():
        for field_name, spec in topic["fields"].items():
            found[field_name] = {**spec, "topic": topic_name}
    return found
