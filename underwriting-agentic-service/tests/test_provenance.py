"""Problem 1: a quote must never be produced from a value the customer did not give.

Recreates the manual test where `income` was saved although nothing in the conversation supplied it.
"""
import pytest
from pydantic import ValidationError

from src.intake.service import INCOMPLETE, IntakeService
from src.intake.store import IntakeStore
from src.intake.tools import build_pricing_tools
from src.tools.risk_formula import _income_factor, _usage_factor, compute_rule_based_risk

# What the customer actually typed in that test (no income anywhere).
TRANSCRIPT = [
    "I'm a software engineer, and I drive about 8,000 miles a year.",
    "AA02AAA",
    "No claims or incidents in the last 5 years. No points or convictions. I drive to the office every day "
    "and use the car at weekends too. I'd like fully comp.",
    "1.8 litre hybrid",
]


def said(value, words):
    return {"value": value, "customer_said": words}


@pytest.fixture
def session(tmp_path):
    """The stored record from that test: everything but income."""
    store = IntakeStore(str(tmp_path / "s.db"))
    for message in TRANSCRIPT:
        store.add_customer_message("s1", message)
    svc = IntakeService("s1", store)
    # licence (document) and DVLA values, confirmed by the customer through the API
    store.replace_pending("s1", "document", {"age": 32, "postcode": "S10 2TN"})
    store.confirm("s1", store.pending_version("s1"), ["age", "postcode"], {})
    store.replace_pending("s1", "dvla", {"year": 2020, "insurance_grade": 7.0})
    store.confirm("s1", store.pending_version("s1"), ["year", "insurance_grade"], {})
    out = svc.save_fields({
        "occupation": said("Software engineer", "software engineer"),
        "annual_mileage": said(8000, "8,000 miles"),
        "claim_history": said(0, "No claims"),
        "driving_history_points": said(0, "No points"),
        "car_usage": said("commute", "I drive to the office every day"),
        "policy_type": said("fully comp", "fully comp"),
        "policy_type_source": "user",
        "engine_size": said(1.8, "1.8 litre"),
    })
    assert out["invalid"] == [], out
    return svc


def test_finalise_fails_and_names_income(session):
    out = session.finalise()
    assert out["complete"] is False and out["missing"] == ["income"] and out["invalid"] == []


@pytest.mark.parametrize("call", ["risk_rule_engine", "premium_calculator"])
def test_pricing_refuses_without_income(session, call):
    session.finalise()
    assert getattr(session, call)() == {"error": INCOMPLETE}


def test_the_model_cannot_fill_income_with_words_the_customer_never_said(session):
    out = session.save_fields({"income": said("medium", "about £42,000 a year")})    # never typed
    assert out["saved"] == [] and out["invalid"][0]["kind"] == "missing"
    assert out["invalid"][0]["action"] == "ask_user"
    assert "income" in out["missing"] and "income" not in session.store.confirmed_values("s1")
    assert session.finalise()["missing"] == ["income"]


def test_a_value_with_no_supporting_words_is_rejected(session):
    out = session.save_fields({"income": "medium"})
    assert out["saved"] == [] and out["invalid"][0]["kind"] == "format"
    assert "customer_said" in out["invalid"][0]["reason"]
    assert session.finalise()["missing"] == ["income"]


def test_income_can_be_saved_once_the_customer_says_it(session):
    session.store.add_customer_message("s1", "My income is about £42,000 a year")
    out = session.save_fields({"income": said("medium", "£42,000")})
    assert out["saved"] == ["income"] and out["missing"] == []
    assert session.finalise()["complete"] is True
    assert session.premium_calculator()["quote"]["final_premium"] > 0


def test_supporting_words_match_ignoring_case_and_punctuation(session):
    session.store.add_customer_message("s1", "My income is about £42,000, a year.")
    assert session.save_fields({"income": said("medium", "ABOUT £42,000 a year")})["saved"] == ["income"]


def test_words_must_come_from_the_customer_not_from_other_text(session):
    # document text and model output never enter customer_messages, so they can't back a value
    assert "SMITH" not in " ".join(session.store.customer_messages("s1"))
    out = session.save_fields({"income": said("high", "SMITH JOHN")})
    assert out["invalid"][0]["kind"] == "missing"


def test_another_session_cannot_borrow_this_sessions_words(session):
    other = IntakeService("s2", session.store)
    out = other.save_fields({"occupation": said("Software engineer", "software engineer")})
    assert out["invalid"][0]["kind"] == "missing"


@pytest.fixture
def complete(session):
    session.store.add_customer_message("s1", "Income about £42,000")
    session.save_fields({"income": said("medium", "£42,000")})
    assert session.finalise()["complete"] is True
    return session


@pytest.mark.parametrize("which", [0, 1])
def test_income_passed_as_a_tool_argument_cannot_change_the_price(complete, which):
    tool = build_pricing_tools(complete)[which]
    baseline = tool()
    try:
        out = tool(income="high")
    except TypeError:
        return                                   # the call is refused outright
    assert out == baseline                       # or the stored value wins


def test_pricing_uses_the_stored_income(complete):
    medium = complete.premium_calculator()["risk_score"]
    complete.store.add_customer_message("s1", "Actually my income is under £25,000")
    complete.save_fields({"income": said("low", "under £25,000")})
    complete.finalise()
    assert complete.premium_calculator()["risk_score"] > medium          # low income is a higher risk


# ---- no silent defaults in the risk path
@pytest.mark.parametrize("fn,bad", [(_income_factor, "unknown"), (_income_factor, None), (_income_factor, ""),
                                    (_usage_factor, "mixed"), (_usage_factor, None), (_usage_factor, "")])
def test_closed_categories_raise_instead_of_defaulting(fn, bad):
    with pytest.raises(ValueError):
        fn(bad)


def test_the_risk_engine_rejects_a_record_with_no_income():
    user = {"age": 32, "occupation": "software engineer", "postcode": "S10 2TN", "claim_history": 0,
            "driving_history_points": 0, "annual_mileage": 8000, "car_usage": "commute"}
    with pytest.raises(ValidationError) as e:
        compute_rule_based_risk(user, {"insurance_grade": 7, "year": 2020, "engine_size": 1.8})
    assert {err["loc"][0] for err in e.value.errors()} == {"income"}
