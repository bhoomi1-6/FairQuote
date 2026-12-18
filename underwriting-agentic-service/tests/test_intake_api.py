"""The confirmation endpoints: only the session owner can confirm DVLA/document values."""
import pytest

import main
from test_api import PDF, _new_session, _token, client  # noqa: F401  (client is a fixture)
from src.intake.service import IntakeService


def _pending(client, sid, user="alice"):
    r = client.get(f"/sessions/{sid}/intake/pending", headers=_token(user))
    assert r.status_code == 200
    return r.json()


def _seed(sid, values=None, source="dvla"):
    main.intake_store.replace_pending(sid, source, values or {"year": 2019, "insurance_grade": 12})


def _confirm(client, sid, body, user="alice"):
    return client.post(f"/sessions/{sid}/intake/confirm", json=body, headers=_token(user))


def test_pending_lists_values_with_source_and_version(client):
    sid = _new_session(client)
    _seed(sid)
    body = _pending(client, sid)
    assert {p["field"]: (p["value"], p["source"]) for p in body["pending"]} == {
        "year": (2019, "dvla"), "insurance_grade": (12, "dvla")}
    assert body["version"] == main.intake_store.pending_version(sid)


def test_non_owner_gets_404_on_both_endpoints(client):
    sid = _new_session(client, "alice")
    _seed(sid)
    version = _pending(client, sid)["version"]
    assert client.get(f"/sessions/{sid}/intake/pending", headers=_token("mallory")).status_code == 404
    assert _confirm(client, sid, {"version": version, "confirm": ["year"]}, user="mallory").status_code == 404
    assert main.intake_store.confirmed_values(sid) == {}


def test_requires_auth(client):
    sid = _new_session(client)
    assert client.get(f"/sessions/{sid}/intake/pending").status_code == 401
    assert client.post(f"/sessions/{sid}/intake/confirm", json={"version": "x", "confirm": ["year"]}).status_code == 401


def test_owner_confirms_pending_values(client):
    sid = _new_session(client)
    _seed(sid)
    version = _pending(client, sid)["version"]
    r = _confirm(client, sid, {"version": version, "confirm": ["year", "insurance_grade"]})
    assert r.status_code == 200 and r.json()["pending"] == []
    assert main.intake_store.confirmed_values(sid) == {"year": 2019, "insurance_grade": 12}
    assert main.intake_store.fields(sid)["year"]["confirmed_by"] == "user_api"


def test_stale_version_is_409_and_nothing_is_confirmed(client):
    sid = _new_session(client)
    _seed(sid)
    seen = _pending(client, sid)["version"]
    _seed(sid, {"year": 2015})                                  # a new lookup happened meanwhile
    r = _confirm(client, sid, {"version": seen, "confirm": ["year"]})
    assert r.status_code == 409
    assert main.intake_store.confirmed_values(sid) == {}


def test_corrections_are_validated_before_they_are_saved(client):
    sid = _new_session(client)
    _seed(sid, {"year": 2019, "engine_size": 1.4})
    version = _pending(client, sid)["version"]
    bad = _confirm(client, sid, {"version": version, "corrections": {"engine_size": 99}})
    assert bad.status_code == 422 and bad.json()["detail"]["problems"][0]["field"] == "engine_size"
    assert main.intake_store.confirmed_values(sid) == {}
    assert main.intake_store.pending(sid)["engine_size"]["value"] == 1.4

    good = _confirm(client, sid, {"version": version, "confirm": ["year"], "corrections": {"engine_size": 1.6}})
    assert good.status_code == 200
    assert main.intake_store.confirmed_values(sid) == {"year": 2019, "engine_size": 1.6}


def test_only_pending_fields_can_be_confirmed_or_corrected(client):
    sid = _new_session(client)
    _seed(sid)
    version = _pending(client, sid)["version"]
    assert _confirm(client, sid, {"version": version, "confirm": ["age"]}).status_code == 422
    assert _confirm(client, sid, {"version": version, "corrections": {"age": 30}}).status_code == 422
    assert _confirm(client, sid, {"version": version}).status_code == 422          # nothing to confirm
    assert main.intake_store.confirmed_values(sid) == {}


def test_correction_goes_through_the_normalisers(client):
    sid = _new_session(client)
    main.intake_store.replace_pending(sid, "document", {"age": 40})
    version = _pending(client, sid)["version"]
    r = _confirm(client, sid, {"version": version, "corrections": {"age": "41"}})
    assert r.status_code == 200 and main.intake_store.confirmed_values(sid) == {"age": 41}


def test_a_new_lookup_resets_confirmation_and_the_gate(client):
    sid = _new_session(client)
    svc = IntakeService(sid, main.intake_store)
    _seed(sid)
    _confirm(client, sid, {"version": _pending(client, sid)["version"], "confirm": ["year", "insurance_grade"]})
    assert main.intake_store.confirmed_values(sid) == {"year": 2019, "insurance_grade": 12}
    svc.record_dvla({"year": 2015, "insuranceGrade": 30})          # the customer tries another registration
    assert main.intake_store.confirmed_values(sid) == {}
    assert {p["field"] for p in _pending(client, sid)["pending"]} == {"year", "insurance_grade"}
    assert svc.finalise()["complete"] is False


def test_upload_stores_readable_details_as_pending(client, monkeypatch):
    async def fake_extract(data):
        return {"markdown": "Date of birth: 03.07.1985\nAddress: 12 High Street, Reading, RG1 2AB\n"}
    monkeypatch.setattr(main, "extract_document", fake_extract)
    sid = _new_session(client)
    r = client.post("/chat/upload", data={"session_id": sid, "message": "read my licence"}, headers=_token("alice"),
                    files={"file": ("a.pdf", PDF, "application/pdf")})
    assert r.status_code == 200 and set(r.json()["intake_pending"]) == {"age", "postcode"}
    body = _pending(client, sid)
    assert {p["source"] for p in body["pending"]} == {"document"}
    assert main.intake_store.confirmed_values(sid) == {}


def test_deleting_a_session_removes_its_intake_data(client):
    sid = _new_session(client)
    _seed(sid)
    assert client.delete(f"/sessions/{sid}", headers=_token("alice")).status_code == 200
    assert main.intake_store.fields(sid) == {}


def test_agent_is_built_with_the_server_side_session_id(client, monkeypatch):
    seen = {}

    class Spy:
        name, tool_names, messages = "o", [], []
        _session_manager = None

        def __init__(self, memory_session_id, actor_id, session_id):
            seen["session_id"] = session_id
            raise RuntimeError("stop")
    monkeypatch.setattr(main, "build_agent", Spy)
    sid = _new_session(client)
    client.post("/chat", json={"session_id": sid, "message": "hi"}, headers=_token("alice"))
    assert seen["session_id"] == sid


def test_the_assistants_reply_is_recorded_for_the_intake_handoff(client):
    sid = _new_session(client)
    r = client.post("/chat", json={"session_id": sid, "message": "no claims at all"}, headers=_token("alice"))
    assert r.status_code == 200
    assert main.intake_store.customer_messages(sid) == ["no claims at all"]
    assert main.intake_store.last_assistant_message(sid) == "hello"        # the stub agent's reply
    assert "hello" in IntakeService(sid, main.intake_store).handoff_prompt("")


# ---- confirming must not make the assistant ask everything again
FULL_RECORD = {
    "age": 34, "occupation": "nurse", "postcode": "M12", "claim_history": 0, "driving_history_points": 0,
    "annual_mileage": 8000, "income": "medium", "car_usage": "commute", "engine_size": 1.4,
    "policy_type": "COMP", "policy_type_source": "user",
}


def test_confirm_says_not_ready_while_other_details_are_still_missing(client):
    sid = _new_session(client)
    _seed(sid)                                                   # only the lookup's year and insurance group
    version = _pending(client, sid)["version"]
    body = _confirm(client, sid, {"version": version, "confirm": ["year", "insurance_grade"]}).json()
    assert body["ready"] is False and body["pending"] == []


def test_confirm_says_ready_once_the_confirmed_values_were_the_last_thing_missing(client):
    sid = _new_session(client)
    for field, value in FULL_RECORD.items():
        main.intake_store.save_user_field(sid, field, value)
    _seed(sid)
    version = _pending(client, sid)["version"]
    assert _confirm(client, sid, {"version": version, "confirm": ["year", "insurance_grade"]}).json()["ready"] is True


def test_confirm_is_not_ready_while_something_else_still_awaits_confirmation(client):
    sid = _new_session(client)
    for field, value in FULL_RECORD.items():
        main.intake_store.save_user_field(sid, field, value)
    _seed(sid)                                                   # year and insurance group, from the lookup
    main.intake_store.replace_pending(sid, "document", {"age": 41})     # and an age read from a document
    version = _pending(client, sid)["version"]
    body = _confirm(client, sid, {"version": version, "confirm": ["year", "insurance_grade"]}).json()
    assert body["ready"] is False and [p["field"] for p in body["pending"]] == ["age"]
