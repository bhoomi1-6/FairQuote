"""No invented vehicle data: a missing engine size stays missing until the customer gives one."""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import main
from test_api import StubAgent, _new_session, _token, client  # noqa: F401  (client is a fixture)
from src.intake.mapping import dvla_to_fields
from src.intake.service import INCOMPLETE, IntakeService
from src.intake.store import IntakeStore
from src.tools.risk_formula import compute_base_premium, compute_rule_based_risk, compute_rule_based_risk_with_base

MOCK = Path(__file__).resolve().parents[2] / "dvla-mock-server" / "vehicles.json"
COROLLA = next(v for v in json.loads(MOCK.read_text()) if v["registration"] == "AA02AAA")    # the real mock record


def said(value, words):
    return {"value": value, "customer_said": words}


@pytest.fixture
def store(tmp_path):
    return IntakeStore(str(tmp_path / "s.db"))


@pytest.fixture
def svc(store):
    return IntakeService("s1", store)


def all_but_engine(svc):
    """The failing session: everything saved and the lookup details confirmed, but no engine size."""
    for message in ["I am 25, a software developer, postcode CV1 2JU", "no claims and no points",
                    "I earn 35000 per year", "yes I drive to my job", "comp",
                    "about 2000 miles per year, and vehicle registration number is AA02AAA"]:
        svc.store.add_customer_message("s1", message)
    svc.record_dvla(COROLLA)
    svc.store.confirm("s1", svc.store.pending_version("s1"), ["year", "insurance_grade"], {})
    out = svc.save_fields({
        "age": said(25, "I am 25"), "occupation": said("software developer", "software developer"),
        "postcode": said("CV1 2JU", "CV1 2JU"), "claim_history": said(0, "no claims"),
        "driving_history_points": said(0, "no points"), "income": said("medium", "35000"),
        "car_usage": said("commute", "I drive to my job"), "policy_type": said("COMP", "comp"),
        "policy_type_source": "user", "annual_mileage": said(2000, "2000 miles"),
    })
    assert out["invalid"] == [], out


# ---- the DVLA path never supplies an engine size
def test_the_mock_record_has_no_engine_size_and_the_mapper_adds_none():
    assert "engineSize" not in COROLLA and "engineCapacity" not in COROLLA
    assert dvla_to_fields(COROLLA) == {"year": 2020, "insurance_grade": 7}


def test_a_lookup_without_engine_size_leaves_nothing_pending_for_it(svc, store):
    out = svc.record_dvla(COROLLA)
    assert set(out["pending"]) == {"year", "insurance_grade"} and out["skipped"] == []
    assert "engine_size" not in store.fields("s1")


def test_the_confirm_card_shows_only_what_the_lookup_gave(client):
    sid = _new_session(client)
    IntakeService(sid, main.intake_store).record_dvla(COROLLA)
    body = client.get(f"/sessions/{sid}/intake/pending", headers=_token("alice")).json()
    assert {p["field"] for p in body["pending"]} == {"year", "insurance_grade"}


def test_a_real_dvla_engine_capacity_is_converted_only_when_present():
    assert dvla_to_fields({**COROLLA, "engineCapacity": 1798})["engine_size"] == 1.8
    assert dvla_to_fields({**COROLLA, "engineCapacity": None}) == {"year": 2020, "insurance_grade": 7}
    assert "engine_size" not in dvla_to_fields({**COROLLA, "engineCapacity": 7})       # not a plausible cc value


# ---- the gate: engine size missing means no quote
def test_finalise_fails_naming_engine_size_and_pricing_refuses(svc):
    all_but_engine(svc)
    out = svc.finalise()
    assert out["complete"] is False and out["missing"] == ["engine_size"] and out["invalid"] == []
    assert svc.risk_rule_engine() == {"error": INCOMPLETE}
    assert svc.premium_calculator() == {"error": INCOMPLETE}


def test_status_asks_for_the_engine_size_and_for_nothing_else_in_the_vehicle_group(svc):
    all_but_engine(svc)
    status = svc.status()
    assert status["missing"] == ["engine_size"] and status["ready_for_final_check"] is False
    assert [(g["title"], [i["field"] for i in g["items"]]) for g in status["groups"]] == [
        ("Your vehicle", ["engine_size"])]


def test_confirming_the_card_does_not_supply_the_engine_size(client):
    sid = _new_session(client)
    svc = IntakeService(sid, main.intake_store)
    svc.record_dvla(COROLLA)
    version = client.get(f"/sessions/{sid}/intake/pending", headers=_token("alice")).json()["version"]
    r = client.post(f"/sessions/{sid}/intake/confirm", headers=_token("alice"),
                    json={"version": version, "confirm": ["year", "insurance_grade"]})
    assert r.status_code == 200
    assert "engine_size" in svc.status()["missing"] and "engine_size" not in main.intake_store.confirmed_values(sid)


# ---- the failing session: a value saved with unrelated words
def test_the_confirm_button_message_cannot_be_quoted_as_the_customers_words(svc):
    all_but_engine(svc)
    svc.store.add_customer_message("s1", "I've confirmed my details in the app.", evidence=False)
    out = svc.save_fields({"engine_size": said(1.0, "I've confirmed my details in the app.")})
    assert out["saved"] == [] and out["invalid"][0]["kind"] == "missing"
    assert "engine_size" not in svc.store.confirmed_values("s1")


@pytest.mark.parametrize("words", ["about 2000 miles per year", "yes I drive to my job", "comp", "CV1 2JU"])
def test_real_words_that_do_not_contain_the_value_are_refused(svc, words):
    all_but_engine(svc)
    out = svc.save_fields({"engine_size": said(1.0, words)})
    assert out["saved"] == [] and out["invalid"][0]["kind"] == "evidence_mismatch"
    assert out["invalid"][0]["action"] == "ask_user"
    assert svc.finalise()["missing"] == ["engine_size"]


@pytest.mark.parametrize("typed,value", [("It's a 1.8 litre", 1.8), ("1800cc", 1.8), ("engine is 2.5L", 2.5),
                                         ("1.6", 1.6)])
def test_an_engine_size_the_customer_typed_is_accepted(svc, typed, value):
    svc.store.add_customer_message("s1", typed)
    assert svc.save_fields({"engine_size": said(value, typed)})["saved"] == ["engine_size"]


def test_a_value_the_customer_typed_completes_intake(svc):
    all_but_engine(svc)
    svc.store.add_customer_message("s1", "my engine is a 1.8 litre")
    assert svc.save_fields({"engine_size": said(1.8, "1.8 litre")})["saved"] == ["engine_size"]
    assert svc.finalise()["complete"] is True and svc.premium_calculator()["quote"]["final_premium"] > 0


def test_the_app_confirmation_is_shown_to_the_agent_but_labelled_not_theirs(svc):
    svc.store.add_customer_message("s1", "no claims")
    svc.store.add_customer_message("s1", "I've confirmed my details in the app.", evidence=False)
    prompt = svc.handoff_prompt()
    assert "pressed Confirm in the app" in prompt and "NOT new information" in prompt
    assert prompt.count("no claims") == 1                       # their own words are still offered as evidence
    assert svc.store.customer_messages("s1") == ["no claims"]


def test_chat_kind_app_confirmation_is_not_recorded_as_evidence(client, monkeypatch):
    monkeypatch.setattr(main, "build_agent", lambda *a, **k: StubAgent(a[0], a[1]))
    sid = _new_session(client)
    h = _token("alice")
    client.post("/chat", json={"session_id": sid, "message": "no claims"}, headers=h)
    r = client.post("/chat", json={"session_id": sid, "message": "I've confirmed my details in the app.",
                                   "kind": "app_confirmation"}, headers=h)
    assert r.status_code == 200
    assert main.intake_store.customer_messages(sid) == ["no claims"]
    assert main.intake_store.latest_customer_message(sid) == ("I've confirmed my details in the app.", False)
    assert client.post("/chat", json={"session_id": sid, "message": "x", "kind": "bogus"}, headers=h).status_code == 422


def test_provenance_in_the_status_says_where_each_value_came_from(svc):
    all_but_engine(svc)
    provenance = svc.status()["provenance"]
    assert provenance["year"] == {"source": "dvla", "confirmed_by": "user_api"}
    assert provenance["age"] == {"source": "user", "confirmed_by": None}
    assert "engine_size" not in provenance                         # nothing may be claimed about a value we lack


# ---- no default engine size anywhere in the risk path
USER = {"age": 25, "occupation": "software developer", "postcode": "CV1 2JU", "claim_history": 0,
        "driving_history_points": 0, "annual_mileage": 2000, "income": "medium", "car_usage": "commute"}
NO_ENGINE = {"insurance_grade": 7, "year": 2020}


def test_the_risk_path_raises_without_an_engine_size():
    for call in (lambda: compute_base_premium(NO_ENGINE, 2026),
                 lambda: compute_rule_based_risk(USER, NO_ENGINE),
                 lambda: compute_rule_based_risk_with_base(USER, NO_ENGINE, 2026)):
        with pytest.raises(ValidationError) as e:
            call()
        assert "engine_size" in {err["loc"][0] for err in e.value.errors()}


@pytest.mark.parametrize("bad", [None, 0, -1.0, "", 11])
def test_a_missing_or_nonsense_engine_size_is_never_replaced_by_a_default(bad):
    with pytest.raises(ValidationError):
        compute_base_premium({**NO_ENGINE, "engine_size": bad}, 2026)


# ---- the lookup result carries the fresh list of what to ask, so the first message is complete
def test_the_lookup_returns_a_status_that_already_knows_what_it_did_not_provide(svc, monkeypatch):
    import asyncio
    from src.intake import tools

    async def fake_lookup(registration):
        return {"statusCode": 200, "body": COROLLA}
    monkeypatch.setattr(tools, "lookup_vehicle", fake_lookup)
    lookup = next(t for t in tools.build_intake_tools(svc) if t.tool_name == "dvla_lookup")

    result = asyncio.run(lookup(registration="AA02AAA"))
    assert result["found"] is True
    groups = {g["title"]: [i["field"] for i in g["items"]] for g in result["intake_status"]["groups"]}
    assert groups["Your vehicle"] == ["engine_size", "pending_confirmation"]       # engine size is asked in the same message
    assert "registration" not in groups["Your vehicle"]                            # the lookup has been done
    assert "About you" in groups and "Your cover" in groups
    assert "intake_status.groups" in result["next_step"]


def test_a_failed_lookup_still_asks_for_the_registration(svc, monkeypatch):
    import asyncio
    from src.intake import tools

    async def not_found(registration):
        return {"statusCode": 404, "body": {"error": "not found"}}
    monkeypatch.setattr(tools, "lookup_vehicle", not_found)
    lookup = next(t for t in tools.build_intake_tools(svc) if t.tool_name == "dvla_lookup")
    result = asyncio.run(lookup(registration="ZZ00ZZZ"))
    assert result["found"] is False and "intake_status" not in result
