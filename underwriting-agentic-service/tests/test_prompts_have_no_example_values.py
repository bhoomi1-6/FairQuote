"""A model copies any example it is shown into the customer's record (that is how an engine size got invented).
Prompts and scripts must use placeholders, never concrete vehicle values."""
import re

import pytest

from src.agents.intake_agent import IntakeAgent
from src.agents.orchestrator import ORCHESTRATOR_SYSTEM_PROMPT
from src.agents.policy_agent import PolicyAgent
from src.agents.pricing_agent import PricingAgent
from src.intake import questions

TEXTS = {
    "intake prompt": IntakeAgent.system_prompt,
    "pricing prompt": PricingAgent.system_prompt,
    "policy prompt": PolicyAgent.system_prompt,
    "orchestrator prompt": ORCHESTRATOR_SYSTEM_PROMPT,
    "opening": questions.OPENING_SCRIPT,
    "pending reminder": questions.PENDING_REMINDER,
    **{f"script {k}": v for k, v in questions.QUESTION_SCRIPTS.items()},
    **{f"follow-up {k}": v for k, v in questions.FOLLOW_UPS.items()},
    **{f"save guidance {k}": v for k, v in questions.SAVE_GUIDANCE.items()},
    **{f"read-back {k}.{code}": text for k, d in questions.READ_BACKS.items() for code, text in d.items()},
}

SUSPECT = re.compile(
    r"\d\.\dL"                                   # an engine size
    r"|\b(19|20)\d{2}\b"                         # a year
    r"|\b\d{3,5}\s?cc\b"                         # a capacity
    r"|\b(ford|fiesta|focus|toyota|corolla|yaris|honda|civic|vauxhall|astra|vw|golf|bmw|audi|tesla)\b"
    r"|\b[A-Z]{2}\d{2}\s?[A-Z]{3}\b",            # a registration number
    re.I,
)


@pytest.mark.parametrize("name", sorted(TEXTS))
def test_no_concrete_example_vehicle_values(name):
    hits = [m.group(0) for m in SUSPECT.finditer(TEXTS[name])]
    assert hits == [], f"{name} contains example values the model could copy: {hits}"


def test_the_dvla_example_uses_placeholders_and_says_to_ask_for_the_rest():
    prompt = IntakeAgent.system_prompt
    assert "{year} {make} {model}, insurance group {grade}" in prompt
    assert "Present only the fields that are in the pending list" in prompt
    assert "If a field is not in the pending list, do not\nmention a value for it: ask the customer for it" in prompt


def test_the_prompt_forbids_stating_where_a_value_came_from_unless_the_status_shows_it():
    assert "Never say where a value came from" in IntakeAgent.system_prompt
    assert "`provenance`" in IntakeAgent.system_prompt


def test_the_old_ask_a_few_fields_per_turn_rules_are_gone():
    prompt = IntakeAgent.system_prompt
    for old in ("at most 2-3", "ON THEIR OWN", "one per message", "read back the mapped value"):
        assert old not in prompt
    assert "EVERYTHING still outstanding" in prompt and "`groups`" in prompt and "`opening`" in prompt


def test_wording_and_order_live_in_code_not_in_the_prompt():
    prompt = IntakeAgent.system_prompt
    for wording in (questions.QUESTION_SCRIPTS["car_usage"], questions.QUESTION_SCRIPTS["income"],
                    "Which level of cover would you like?", questions.OPENING_SCRIPT[:40]):
        assert wording not in prompt
    for title, _ in questions.GROUPS:
        assert title not in prompt                                    # the order comes from get_intake_status
