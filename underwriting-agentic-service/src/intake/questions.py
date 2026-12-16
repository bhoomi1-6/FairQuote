"""The wording, grouping and order of everything intake asks the customer.

The text lives here, not in a prompt, so it can't drift: get_intake_status() hands the agent the opening
and the missing fields already grouped and ordered, and the agent renders them as written. Which fields
exist and what is valid stays in IntakeSummary; this module only decides how they are asked.

No script or guidance here may contain a concrete example vehicle value (a year, an engine size, a make):
a model copies examples into the customer's record. The tests scan for that.
"""
from typing import Any, Dict, Iterable, List

# ---- choices: label shown to the customer -> value stored
POLICY_TYPE_OPTIONS = {
    "Comprehensive": "COMP",
    "Third Party, Fire and Theft": "TPFT",
    "Third Party Only": "TPO",
}
_POLICY_TYPE_EXPLANATIONS = {
    "Comprehensive": "covers damage to your own car even if the accident is your fault, plus fire, theft and other people.",
    "Third Party, Fire and Theft": "covers other people, plus your car if it's stolen or catches fire. "
                                   "It doesn't cover accident damage to your own car.",
    "Third Party Only": "the legal minimum. It covers damage and injury you cause to other people, "
                        "and nothing for your own car.",
}
CAR_USAGE_OPTIONS = {
    "Business Use": "commercial",
    "Social, Domestic, Pleasure and Commuting": "commute",
    "Social, Domestic and Pleasure": "social",
}
INCOME_OPTIONS = {
    "under £25,000": "low",
    "£25,000–£60,000": "medium",
    "over £60,000": "high",
}

QUESTION_OPTIONS = {
    "policy_type": POLICY_TYPE_OPTIONS,
    "car_usage": CAR_USAGE_OPTIONS,
    "income": INCOME_OPTIONS,
}

# ---- the questions (exact customer-facing text)
QUESTION_SCRIPTS: Dict[str, str] = {
    "registration": "What is your vehicle registration number? The lookup fills in most of your vehicle details.",
    "engine_size": "What is your car's engine size, in litres? It's on your V5C logbook.",
    "year": "What year was your car first registered?",
    "insurance_grade": "What is your car's insurance group (1 to 50)?",
    "age": "How old are you?",
    "occupation": "What is your occupation?",
    "postcode": "What is your postcode?",
    "income": "Roughly what is your annual income? Under £25,000, £25,000–£60,000, or over £60,000?",
    "claim_history": "How many claims or incidents have you had in the last 5 years? (None is fine.)",
    "driving_history_points": "Do you have any penalty points or convictions on your licence? If so, how many points?",
    "annual_mileage": "Roughly how many miles do you drive each year?",
    "car_usage": (
        "Apart from getting to and from work, do you ever drive for your job — like visiting clients, "
        "travelling between sites, or making deliveries?"
    ),
    "policy_type": (
        "Which level of cover would you like?\n\n"
        + "\n".join(f"- **{label}**: {_POLICY_TYPE_EXPLANATIONS[label]}" for label in POLICY_TYPE_OPTIONS)
        + "\n\nIf you're not sure, most drivers choose Comprehensive — I can quote all three so you can compare."
    ),
}

PENDING_REMINDER = 'Please confirm the "Confirm these details" card in the app: it shows what the lookup found.'

# Asked only after the first question, when the answer needs a second step.
FOLLOW_UPS: Dict[str, str] = {
    "registration": "If the lookup can't find the vehicle, ask for its engine size, year and insurance group instead.",
    "car_usage": "Do you drive to a regular place of work, or to a station on the way to work?",
}

# For the agent, not the customer: how to turn the answer into a value.
SAVE_GUIDANCE: Dict[str, str] = {
    "registration": "Use dvla_lookup with it. A registration is not saved as a field and is never a postcode.",
    "engine_size": "In litres. Save only a number the customer gave you; never fill it in from the lookup or anywhere else.",
    "policy_type": (
        "Comprehensive -> COMP, Third Party Fire and Theft -> TPFT, Third Party Only -> TPO, with "
        "policy_type_source 'user'. If they are not sure, save COMP with policy_type_source 'default_unsure'. "
        "Save straight away, then read it back using the read_back line."
    ),
    "car_usage": (
        "Business use means driving DURING work: visiting clients, travelling between sites, deliveries, "
        "meetings. A 'yes' on its own is not enough: ask what they do. 'I drive to my job / to work / to the "
        "office' is COMMUTING (commute), not business, and needs no follow-up. If they say no, ask the follow-up: "
        "yes -> commute; otherwise -> social (driving to full-time education counts as social). "
        "Taxi, courier, ride-share or delivery-app work is hire and reward: do not map it, say FairQuote "
        "does not offer that cover. Save straight away, then read the class back using the read_back line."
    ),
    "income": (
        "Under £25,000 -> low; £25,000-£60,000 -> medium; over £60,000 -> high. No income, a student, or "
        "'I don't earn yet' -> low: say 'the under £25,000 band', never suggest an income of £0."
    ),
}

# ---- how the missing fields are grouped, and in what order
VEHICLE_FIELDS = ("engine_size", "year", "insurance_grade")      # what the registration lookup may fill in
GROUPS = (
    ("Your vehicle", ("registration", "engine_size", "year", "insurance_grade")),
    ("About you", ("age", "occupation", "postcode", "income")),
    ("Your driving", ("claim_history", "driving_history_points", "annual_mileage")),
    ("How you use the car", ("car_usage",)),
    ("Your cover", ("policy_type",)),
)
CHECK_GROUP_TITLE = "Please check these"

FIELD_ORDER: List[str] = [f for _, fields in GROUPS for f in fields]
ASKED_LAST = ("car_usage", "policy_type", "policy_type_source")

_PLAIN_LABELS = {
    "registration": "vehicle registration number",
    "age": "age", "occupation": "occupation", "postcode": "postcode", "income": "annual income band",
    "claim_history": "claims in the last 5 years", "driving_history_points": "penalty points or convictions",
    "annual_mileage": "annual mileage", "car_usage": "how you use the car", "policy_type": "level of cover",
}

OPENING_STEPS = (
    "Welcome to FairQuote — to give you a quote I need a few details about you, your vehicle and how you drive.",
    "You can start either way:\n"
    "- **Upload your driving licence** (use the Upload Document box): it fills in your date of birth, "
    "address and postcode.\n"
    "- **Or just type your details** here.",
    "Please also send your **vehicle registration number** now: the lookup fills in most of the vehicle details.",
)


def _opening_script() -> str:
    needed = "\n".join(
        f"{i}. **{title}**: " + ", ".join(_PLAIN_LABELS[f] for f in fields if f in _PLAIN_LABELS)
        for i, (title, fields) in enumerate(GROUPS, 1)
    )
    return (
        "\n\n".join(OPENING_STEPS)
        + "\n\nYou can answer everything in one go if you like. Here's what I'll need:\n" + needed
    )


OPENING_SCRIPT = _opening_script()

# ---- the sentences read back after a save (code-written, so the class is always named in plain words)
READ_BACKS: Dict[str, Dict[str, str]] = {
    "car_usage": {
        "social": "So that's Social, Domestic and Pleasure: you don't drive to a regular workplace or as part of a job.",
        "commute": "So that's Social, Domestic, Pleasure and Commuting: you drive to work, but not as part of your job.",
        "commercial": "So that's Business Use: you drive as part of your job, for example to visit clients or travel between sites.",
    },
    "policy_type": {
        "COMP": "Comprehensive cover: your own car is covered even if the accident is your fault, plus fire, theft and other people.",
        "TPFT": "Third Party, Fire and Theft cover: other people, plus your car if it's stolen or catches fire, but not accident damage to your own car.",
        "TPO": "Third Party Only cover: the legal minimum, with nothing for your own car.",
    },
    "income": {
        "low": "the under £25,000 band",
        "medium": "the £25,000–£60,000 band",
        "high": "the over £60,000 band",
    },
}


def order_missing(missing: Iterable[str]) -> List[str]:
    """Missing fields in the order they are asked: the groups above, with policy_type_source last."""
    missing = list(missing)
    ordered = [f for f in FIELD_ORDER if f in missing]
    return ordered + [f for f in missing if f not in ordered]


def question_for(field: str) -> Dict[str, str]:
    out = {"field": field, "question": QUESTION_SCRIPTS[field]}
    if field in FOLLOW_UPS:
        out["follow_up"] = FOLLOW_UPS[field]
    if field in SAVE_GUIDANCE:
        out["save_as"] = SAVE_GUIDANCE[field]
    return out


def build_groups(missing: Iterable[str], problems: Dict[str, Dict[str, Any]], has_pending: bool) -> List[Dict[str, Any]]:
    """What to ask next, already grouped and ordered. Code decides what is in it; the agent renders it.

    - answers we couldn't accept come first, each with its reason, under "Please check these";
    - the vehicle group asks for the registration while nothing about the vehicle is known, then only for
      what the lookup didn't provide (a missing engine size stays missing: it is never filled in);
    - a pending DVLA/document confirmation is a reminder in the vehicle group.
    """
    missing = set(missing)
    problems = {f: p for f, p in problems.items() if f in missing and f in QUESTION_SCRIPTS}
    groups: List[Dict[str, Any]] = []

    if problems:
        groups.append({"title": CHECK_GROUP_TITLE, "items": [
            {**question_for(f), "problem": p["reason"]} for f, p in problems.items()]})

    for title, fields in GROUPS:
        items: List[Dict[str, Any]] = []
        vehicle_unknown = title == "Your vehicle" and "year" in missing and "insurance_grade" in missing
        for field in fields:
            if field in problems:
                continue
            if field == "registration":
                if vehicle_unknown:
                    items.append(question_for("registration"))
            elif field in VEHICLE_FIELDS and vehicle_unknown:
                continue                                  # ask after the lookup, not alongside the registration
            elif field in missing:
                items.append(question_for(field))
        if title == "Your vehicle" and has_pending:
            items.append({"field": "pending_confirmation", "question": PENDING_REMINDER})
        if title == "Your cover" and "policy_type_source" in missing and "policy_type" not in missing:
            items.append({"field": "policy_type_source", "internal": True,
                          "save_as": "Not a question: save 'user' (or 'default_unsure' if they were not sure)."})
        if items:
            groups.append({"title": title, "items": items})
    return groups


# ---- "Thanks — I've noted: ..." built from what was just saved
def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


_NOTED = {
    "age": lambda v: f"age {v}",
    "occupation": lambda v: str(v),
    "postcode": lambda v: str(v),
    "income": lambda v: f"income in {READ_BACKS['income'].get(v, v)}",
    "claim_history": lambda v: "no claims" if v == 0 else _plural(v, "claim"),
    "driving_history_points": lambda v: "no penalty points" if v == 0 else _plural(v, "penalty point"),
    "annual_mileage": lambda v: f"about {v:,} miles a year",
    "engine_size": lambda v: f"engine size {v} litres",
    "year": lambda v: f"first registered {v}",
    "insurance_grade": lambda v: f"insurance group {v:g}",
    "car_usage": lambda v: {"social": "Social, Domestic and Pleasure use",
                            "commute": "Social, Domestic, Pleasure and Commuting use",
                            "commercial": "Business use"}.get(v, str(v)),
    "policy_type": lambda v: {label_code: label for label, label_code in POLICY_TYPE_OPTIONS.items()}.get(v, str(v)) + " cover",
}


def noted_line(values: Dict[str, Any]) -> str:
    parts = [_NOTED[f](v) for f, v in values.items() if f in _NOTED]
    return ("Thanks — I've noted: " + ", ".join(parts) + ".") if parts else ""


def read_backs(values: Dict[str, Any]) -> List[str]:
    """The plain-words sentences for the saved fields that have one (usage, cover, income)."""
    out = []
    for field in ("car_usage", "policy_type"):
        if field in values and values[field] in READ_BACKS[field]:
            out.append(READ_BACKS[field][values[field]])
    return out
