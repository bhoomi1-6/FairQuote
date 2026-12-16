"""Problem 2: the policy document reaches the customer from stored state, not from model output."""
from types import SimpleNamespace

import pytest

import main
from test_api import PDF, StubAgent, _new_session, _token, client  # noqa: F401  (client is a fixture)
from src.intake.policy_hook import PolicyDocumentRecorder
from src.intake.service import IntakeService, looks_like_policy_document
from src.intake.store import IntakeStore

FULL = {
    "age": 34, "occupation": "nurse", "postcode": "M12", "claim_history": 0, "driving_history_points": 0,
    "annual_mileage": 8000, "income": "medium", "car_usage": "commute",
    "year": 2020, "engine_size": 1.4, "insurance_grade": 12,
    "policy_type": "COMP", "policy_type_source": "user",
}
DOC = ("# FairQuote Motor Policy\n\n## Definitions\n- Terms.\n\n## Coverage\n- Accidental damage.\n\n"
       "## Exclusions\n- Unlicensed driving.\n\n## Limits\n- None.\n\n## Conditions\n- Report within 48 hours.\n")


def seed(store, sid, **override):
    """A finalised intake record, written the way the confirmed values are stored."""
    for field, value in {**FULL, **override}.items():
        store.save_user_field(sid, field, value)
    assert IntakeService(sid, store).finalise()["complete"] is True


@pytest.fixture
def store(tmp_path):
    return IntakeStore(str(tmp_path / "s.db"))


# ---- recording
def test_document_is_stored_with_type_time_and_a_hash_of_the_record(store):
    seed(store, "s1")
    svc = IntakeService("s1", store)
    assert svc.record_policy_document(DOC) is True
    doc = store.policy_document("s1")
    assert doc["markdown"] == DOC and doc["policy_type"] == "COMP" and doc["generated_at"] > 0
    assert doc["intake_hash"] == store.intake_hash("s1")


def test_nothing_is_stored_before_intake_is_finalised(store):
    store.save_user_field("s1", "age", 34)
    assert IntakeService("s1", store).record_policy_document(DOC) is False
    assert store.policy_document("s1") is None


@pytest.mark.parametrize("text", ["", "intake incomplete: call finalise_intake", "The excess is £250.",
                                  "## Coverage\nonly one section"])
def test_short_answers_and_errors_are_not_mistaken_for_the_document(store, text):
    seed(store, "s1")
    assert not looks_like_policy_document(text)
    assert IntakeService("s1", store).record_policy_document(text) is False


def test_a_follow_up_answer_does_not_overwrite_the_stored_document(store):
    seed(store, "s1")
    svc = IntakeService("s1", store)
    svc.record_policy_document(DOC)
    svc.record_policy_document("Your excess is shown on the schedule.")
    assert store.policy_document("s1")["markdown"] == DOC


def test_the_hook_stores_what_the_policy_agent_returns(store):
    seed(store, "s1")
    recorder = PolicyDocumentRecorder(IntakeService("s1", store))
    recorder._on_done(SimpleNamespace(result=None))
    assert store.policy_document("s1") is None
    recorder._on_done(SimpleNamespace(result=DOC))
    assert store.policy_document("s1")["markdown"] == DOC


def test_hash_changes_when_a_detail_changes_and_not_when_it_is_resaved_unchanged(store):
    seed(store, "s1")
    before = store.intake_hash("s1")
    store.save_user_field("s1", "annual_mileage", 8000)
    assert store.intake_hash("s1") == before
    store.save_user_field("s1", "annual_mileage", 20000)
    assert store.intake_hash("s1") != before


# ---- endpoint
def _generate(sid, **override):
    seed(main.intake_store, sid, **override)
    assert IntakeService(sid, main.intake_store).record_policy_document(DOC)


def _get(client, sid, user="alice", **params):
    return client.get(f"/sessions/{sid}/policy", params=params, headers=_token(user))


def test_owner_gets_the_document(client):
    sid = _new_session(client)
    _generate(sid)
    r = _get(client, sid)
    assert r.status_code == 200
    body = r.json()
    assert body["markdown"] == DOC and body["policy_type"] == "COMP" and body["generated_at"] > 0


def test_markdown_download(client):
    sid = _new_session(client)
    _generate(sid)
    r = _get(client, sid, format="markdown")
    assert r.status_code == 200 and r.text == DOC
    assert "attachment" in r.headers["content-disposition"] and r.headers["content-type"].startswith("text/markdown")


def test_pdf_is_not_offered_without_a_pdf_library(client):
    sid = _new_session(client)
    _generate(sid)
    assert _get(client, sid, format="pdf").status_code == 422


def test_anyone_else_gets_404(client):
    sid = _new_session(client, "alice")
    _generate(sid)
    assert _get(client, sid, user="mallory").status_code == 404
    assert client.get(f"/sessions/{sid}/policy").status_code == 401


def test_404_when_no_document_has_been_generated(client):
    sid = _new_session(client)
    assert _get(client, sid).status_code == 404


def test_a_document_goes_stale_when_the_intake_record_changes(client):
    sid = _new_session(client)
    _generate(sid)
    main.intake_store.save_user_field(sid, "annual_mileage", 20000)
    r = _get(client, sid)
    assert r.status_code == 409 and "new one" in r.json()["detail"]
    assert _get(client, sid, format="markdown").status_code == 409


def test_regenerating_clears_the_stale_state(client):
    sid = _new_session(client)
    _generate(sid)
    main.intake_store.save_user_field(sid, "annual_mileage", 20000)
    assert IntakeService(sid, main.intake_store).finalise()["complete"] is True
    assert IntakeService(sid, main.intake_store).record_policy_document(DOC + "\nregenerated")
    assert _get(client, sid).status_code == 200


def test_deleting_a_session_removes_its_document_and_messages(client):
    sid = _new_session(client)
    _generate(sid)
    main.intake_store.add_customer_message(sid, "hello")
    assert client.delete(f"/sessions/{sid}", headers=_token("alice")).status_code == 200
    assert main.intake_store.policy_document(sid) is None and main.intake_store.customer_messages(sid) == []


# ---- the chat response
class Generating(StubAgent):
    """Writes the policy document during the turn, as the real PolicyAgent hook does."""
    after = None

    def __init__(self, memory_session_id, actor_id, session_id=None):
        super().__init__(memory_session_id, actor_id)
        self.sid = session_id

    async def invoke_async(self, prompt):
        seed(main.intake_store, self.sid)
        IntakeService(self.sid, main.intake_store).record_policy_document(DOC)
        if Generating.after:
            Generating.after(self.sid)
        return await super().invoke_async(prompt)


def _chat(client, sid, text="yes give official policy doc"):
    r = client.post("/chat", json={"session_id": sid, "message": text}, headers=_token("alice"))
    assert r.status_code == 200
    return r.json()


def test_chat_response_links_the_document_generated_this_turn(client, monkeypatch):
    monkeypatch.setattr(main, "build_agent", Generating)
    sid = _new_session(client)
    body = _chat(client, sid)
    assert body["documents"] == [{"type": "policy", "url": f"/sessions/{sid}/policy", "policy_type": "COMP"}]
    assert DOC not in body["message"]                       # the document itself is not in the chat text


def test_a_later_turn_without_a_new_document_has_no_link(client, monkeypatch):
    monkeypatch.setattr(main, "build_agent", Generating)
    sid = _new_session(client)
    _chat(client, sid)
    monkeypatch.setattr(main, "build_agent", StubAgent)
    main._agents.clear()
    assert _chat(client, sid, "thanks")["documents"] == []


def test_a_document_made_stale_in_the_same_turn_is_not_linked(client, monkeypatch):
    Generating.after = lambda sid: main.intake_store.save_user_field(sid, "annual_mileage", 30000)
    monkeypatch.setattr(main, "build_agent", Generating)
    try:
        sid = _new_session(client)
        assert _chat(client, sid)["documents"] == []
    finally:
        Generating.after = None


def test_a_plain_chat_turn_has_no_documents(client):
    sid = _new_session(client)
    assert _chat(client, sid, "hello")["documents"] == []


# ---- what counts as the customer's own words
def test_chat_messages_are_recorded_for_the_intake_checks(client):
    sid = _new_session(client)
    _chat(client, sid, "I earn about £42,000")
    assert main.intake_store.customer_messages(sid) == ["I earn about £42,000"]


def test_upload_records_the_customers_message_not_the_document_text(client, monkeypatch):
    async def fake_extract(data):
        return {"markdown": "Surname: SMITH\nDate of birth: 03.07.1985"}
    monkeypatch.setattr(main, "extract_document", fake_extract)
    sid = _new_session(client)
    r = client.post("/chat/upload", data={"session_id": sid, "message": "read my licence"},
                    headers=_token("alice"), files={"file": ("a.pdf", PDF, "application/pdf")})
    assert r.status_code == 200
    assert main.intake_store.customer_messages(sid) == ["read my licence"]
