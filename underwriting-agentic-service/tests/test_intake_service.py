"""Intake tools and the gate in front of pricing and policy (offline, no LLM)."""
import inspect

import pytest

from src.intake import service as service_module
from src.intake.service import INCOMPLETE, IntakeService
from src.intake.store import IntakeStore
from src.intake.tools import build_finalise_tool, build_intake_tools, build_policy_tools, build_pricing_tools

FULL = {
    "age": 34, "occupation": "nurse", "postcode": "M12", "claim_history": 0, "driving_history_points": 0,
    "annual_mileage": 8000, "income": "medium", "car_usage": "commute",
    "year": 2020, "engine_size": 1.4, "insurance_grade": 12,
    "policy_type": "comprehensive", "policy_type_source": "user",
}


def _arguments(tool):
    """The argument names the model is allowed to send, from the tool's own schema."""
    return list(tool.tool_spec["inputSchema"]["json"].get("properties", {}))


# What the customer typed in the session, and the words from it that back each saved value.
CUSTOMER_TEXT = ("I'm 34, a nurse, postcode M12. No claims and no points. About 8000 miles a year. "
                 "Medium income. I commute to work. It's a 2020 car, 1.4 litre, grade 12. "
                 "Fully comprehensive please. Other numbers I might mention: 16 15 2999 2018 20000 30000.")
SAID = {
    "age": "I'm 34", "occupation": "a nurse", "postcode": "M12", "claim_history": "No claims",
    "driving_history_points": "no points", "annual_mileage": "8000 miles", "income": "Medium income",
    "car_usage": "I commute", "year": "2020", "engine_size": "1.4 litre", "insurance_grade": "grade 12",
    "policy_type": "Fully comprehensive",
}


def ev(field, value=None):
    """A value with the customer's words, as save_intake_fields requires."""
    if field == "policy_type_source":
        return FULL[field] if value is None else value          # bookkeeping: no words of its own
    phrase = SAID.get(field, "I'm 34")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value != FULL.get(field):
        phrase = str(value)               # a different number: the customer's words must contain it
    return {"value": FULL[field] if value is None else value, "customer_said": phrase}


def wrapped(fields):
    return {f: ev(f, v) for f, v in fields.items()}


@pytest.fixture
def store(tmp_path):
    return IntakeStore(str(tmp_path / "s.db"))


@pytest.fixture
def svc(store):
    store.add_customer_message("s1", CUSTOMER_TEXT)
    return IntakeService("s1", store)


@pytest.fixture
def done(svc):
    out = svc.save_fields(wrapped(FULL))
    assert out["invalid"] == [] and out["missing"] == []
    assert svc.finalise()["complete"] is True
    return svc


# ---- save_intake_fields
def test_valid_fields_are_saved_and_normalised(svc, store):
    out = svc.save_fields(wrapped({"policy_type": "fully comp", "car_usage": "SDP+C", "age": "34"}))
    assert out["saved"] == ["policy_type", "car_usage", "age"] and out["invalid"] == []
    assert store.confirmed_values("s1") == {"policy_type": "COMP", "car_usage": "commute", "age": 34}
    assert "age" not in out["missing"] and "occupation" in out["missing"]


@pytest.mark.parametrize("field,value,kind,action", [
    ("age", 16, "invalid", "explain_to_user"),                      # the customer's real answer is out of range
    ("driving_history_points", 15, "invalid", "explain_to_user"),
    ("year", 2999, "invalid", "explain_to_user"),
    ("income", "lots of money", "format", "fix_and_retry"),               # the model sent it wrongly
    ("age", "thirty", "format", "fix_and_retry"),
    ("policy_type", "gold", "format", "fix_and_retry"),
    ("car_usage", "mixed", "missing", "ask_user"),                  # too vague: ask the customer
    ("car_usage", "taxi", "invalid", "explain_to_user"),            # hire and reward: we can't quote
    ("claims", 1, "format", "fix_and_retry"),                       # wrong field name
])
def test_problems_are_labelled_and_never_saved(svc, store, field, value, kind, action):
    out = svc.save_fields(wrapped({field: value}))
    assert out["saved"] == [] and store.confirmed_values("s1") == {}
    (problem,) = out["invalid"]
    assert (problem["kind"], problem["action"]) == (kind, action)
    assert problem["field"] == field and problem["reason"]


def test_reasons_do_not_leak_pydantic_internals(svc):
    for field, value in [("age", 16), ("income", "x"), ("age", "abc"), ("year", 2999)]:
        reason = svc.save_fields(wrapped({field: value}))["invalid"][0]["reason"]
        assert "pydantic" not in reason.lower() and "validation error" not in reason.lower()
        assert "errors.pydantic.dev" not in reason


def test_format_errors_get_two_automatic_retries_then_ask_the_customer(svc):
    actions = [svc.save_fields(wrapped({"income": "lots of money"}))["invalid"][0]["action"] for _ in range(4)]
    assert actions == ["fix_and_retry", "fix_and_retry", "ask_user_to_confirm", "ask_user_to_confirm"]


def test_invalid_answers_are_never_retried_automatically(svc):
    actions = {svc.save_fields(wrapped({"age": 16}))["invalid"][0]["action"] for _ in range(4)}
    assert actions == {"explain_to_user"}


def test_a_good_save_resets_the_retry_count(svc):
    svc.save_fields(wrapped({"income": "lots of money"}))
    svc.save_fields(wrapped({"income": "medium"}))
    assert svc.save_fields(wrapped({"income": "lots of money"}))["invalid"][0]["action"] == "fix_and_retry"


def test_saving_a_non_object_is_a_format_error(svc):
    assert svc.save_fields("age=34")["invalid"][0]["kind"] == "format"


# ---- finalise_intake
def test_finalise_lists_what_is_missing(svc):
    svc.save_fields(wrapped({"age": 34}))
    out = svc.finalise()
    assert out["complete"] is False and "age" not in out["missing"]
    assert {"occupation", "policy_type", "insurance_grade"} <= set(out["missing"])


def test_finalise_passes_on_a_complete_record(done, store):
    assert store.is_complete("s1")


def test_a_later_change_resets_the_gate(done, store):
    done.save_fields(wrapped({"annual_mileage": 20000}))
    assert not store.is_complete("s1")
    assert done.premium_calculator() == {"error": INCOMPLETE}
    assert done.finalise()["complete"] is True
    assert done.premium_calculator()["quote"]


def test_waiting_for_the_customer_is_only_signalled_when_nothing_else_is_wrong(svc):
    svc.record_dvla({"year": 2020})
    out = svc.finalise()                          # most fields are still missing too
    assert out["missing"] and "action" not in out


def test_cross_field_rule_is_checked_at_finalise(svc):
    svc.save_fields(wrapped({**FULL, "policy_type": "TPO", "policy_type_source": "default_unsure"}))
    out = svc.finalise()
    assert out["complete"] is False and "unsure" in out["invalid"][0]["reason"]


# ---- pending DVLA / document values
def test_pending_values_cannot_be_finalised(svc, store):
    svc.save_fields(wrapped({k: v for k, v in FULL.items() if k not in ("year", "insurance_grade", "engine_size")}))
    out = svc.record_dvla({"year": 2020, "insuranceGrade": 12, "engineSize": 1.4})
    assert set(out["pending"]) == {"year", "insurance_grade", "engine_size"}
    result = svc.finalise()
    assert result["complete"] is False and result["missing"] == []
    assert {p["kind"] for p in result["invalid"]} == {"needs_confirmation"}
    assert result["action"] == "wait_for_customer_to_confirm_in_app"      # no point calling more tools
    assert svc.status()["complete"] is False


def test_the_agent_tools_cannot_overwrite_or_confirm_pending_values(svc, store):
    svc.record_dvla({"year": 2020})
    out = svc.save_fields(wrapped({"year": 2018}))
    assert out["saved"] == [] and out["invalid"][0]["kind"] == "needs_confirmation"
    assert store.pending("s1")["year"]["value"] == 2020 and store.confirmed_values("s1") == {}
    # and no agent tool exposes confirmation or lets the model choose a value's source
    tools = [*build_intake_tools(svc), *build_pricing_tools(svc), *build_policy_tools(svc), build_finalise_tool(svc)]
    assert not [t.tool_name for t in tools if "confirm" in t.tool_name and t.tool_name != "finalise_intake"]
    for t in tools:
        assert not {"source", "status", "confirmed_by", "session_id"} & set(_arguments(t))


def test_status_reports_pending_as_needing_confirmation(svc):
    svc.record_dvla({"year": 2020})
    status = svc.status()
    assert status["invalid"][0]["field"] == "year" and status["invalid"][0]["kind"] == "needs_confirmation"
    assert "year" not in status["saved"] and "year" not in status["missing"]


def test_unreadable_vehicle_values_are_skipped_not_stored(svc, store):
    out = svc.record_dvla({"year": 1900, "insuranceGrade": 12})
    assert set(out["pending"]) == {"insurance_grade"} and out["skipped"][0]["field"] == "year"


# ---- pricing and policy read from the store
@pytest.mark.parametrize("call", ["risk_rule_engine", "premium_calculator"])
def test_pricing_refuses_before_finalise(svc, call):
    svc.save_fields(wrapped(FULL))                                   # saved but not finalised
    assert getattr(svc, call)() == {"error": INCOMPLETE}


def test_policy_refuses_before_finalise(svc, monkeypatch):
    monkeypatch.setattr(service_module, "fetch_relevant_clauses", lambda *a, **k: pytest.fail("ran"))
    svc.save_fields(wrapped(FULL))
    assert svc.relevant_clauses() == INCOMPLETE


def test_pricing_and_policy_tools_take_no_arguments_at_all(svc):
    for t in [*build_pricing_tools(svc), *build_policy_tools(svc), build_finalise_tool(svc)]:
        assert _arguments(t) == [], t.tool_name


def test_pricing_uses_the_stored_values(done):
    out = done.premium_calculator()
    # risk 0.1 for a 34-year-old nurse in M12 etc. is computed from the stored record
    assert out["policy_type"] == "COMP" and out["quote"]["policy_multiplier"] == 1.6
    assert out["quote"]["base_premium"] == out["base_premium"]
    risk = done.risk_rule_engine()
    assert risk["risk_score"] == out["risk_score"] and risk["base_premium"] == out["base_premium"]
    # change the stored mileage: the same no-argument call now prices differently
    done.save_fields(wrapped({"annual_mileage": 30000}))
    done.finalise()
    assert done.premium_calculator()["risk_score"] > out["risk_score"]


def test_unsure_customer_gets_all_three_levels_decided_by_code(svc):
    svc.save_fields(wrapped({**FULL, "policy_type": "COMP", "policy_type_source": "default_unsure"}))
    svc.finalise()
    out = svc.premium_calculator()
    assert list(out["quotes"]) == ["COMP", "TPFT", "TPO"] and "quote" not in out
    prices = [q["final_premium"] for q in out["quotes"].values()]
    assert prices == sorted(prices, reverse=True)


def test_clauses_use_the_stored_customer(done, monkeypatch):
    seen = {}

    def fake(policy_type, age, car_usage, engine_size):
        seen.update(policy_type=policy_type, age=age, car_usage=car_usage, engine_size=engine_size)
        return [{"section": "COMP-01", "reason": "customer chose COMP", "clauses": ["text"]}]
    monkeypatch.setattr(service_module, "fetch_relevant_clauses", fake)
    assert "COMP-01" in done.relevant_clauses()
    assert seen == {"policy_type": "COMP", "age": 34, "car_usage": "commute", "engine_size": 1.4}


def test_another_session_cannot_use_this_sessions_intake(done, store):
    other = IntakeService("s2", store)
    assert other.premium_calculator() == {"error": INCOMPLETE}
    assert other.status()["saved"] == []


def test_the_tool_objects_work_as_the_llm_calls_them(svc):
    save, status, _ = build_intake_tools(svc)
    assert save(fields=wrapped({"age": 34}))["saved"] == ["age"]
    assert status()["values"] == {"age": 34}
    assert build_finalise_tool(svc)()["complete"] is False
    risk, premium = build_pricing_tools(svc)
    assert risk() == {"error": INCOMPLETE} and premium() == {"error": INCOMPLETE}
