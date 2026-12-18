"""The conversation list, the per-user cap, and deleting a conversation (database and AgentCore)."""
import asyncio

import httpx
import pytest
import sqlalchemy as sa

import main
from src.api import agentcore
from src.api.sessions import SessionStore, memory_ids
from test_api import StubAgent, _token, client  # noqa: F401  (client is a fixture)


def create(client, user="alice"):
    return client.post("/sessions/create", headers=_token(user))


def say(client, sid, text, user="alice"):
    r = client.post("/chat", json={"session_id": sid, "message": text}, headers=_token(user))
    assert r.status_code == 200
    return r


def listing(client, user="alice"):
    r = client.get("/sessions", headers=_token(user))
    assert r.status_code == 200
    return r.json()


def used_session(client, text="hello", user="alice"):
    sid = create(client, user).json()["session_id"]
    say(client, sid, text, user)
    return sid


@pytest.fixture
def purged(monkeypatch):
    """Records what the AgentCore purge was asked to delete, instead of calling AWS."""
    calls = []
    monkeypatch.setattr(main, "purge_agentcore_session", lambda sid, owner: calls.append((sid, owner)) or 3)
    return calls


# ---- the list
def test_the_list_is_empty_to_begin_with_and_needs_a_login(client):
    assert listing(client) == {"sessions": [], "limit": 5}
    assert client.get("/sessions").status_code == 401


def test_each_conversation_shows_its_first_message_and_when_it_started(client):
    sid = used_session(client, "I want a quote for my Corolla")
    say(client, sid, "and I'm 34")
    (card,) = listing(client)["sessions"]
    assert card["session_id"] == sid
    assert card["preview"] == "I want a quote for my Corolla"          # the first message, not the latest
    assert isinstance(card["created_at"], float) and card["created_at"] > 1_700_000_000


def test_newest_conversation_comes_first(client):
    first = used_session(client, "older one")
    second = used_session(client, "newer one")
    assert [s["session_id"] for s in listing(client)["sessions"]] == [second, first]


def test_a_conversation_nobody_has_typed_in_has_no_preview(client):
    sid = create(client).json()["session_id"]
    assert listing(client)["sessions"] == [{"session_id": sid, "created_at": pytest.approx(listing(client)["sessions"][0]["created_at"]), "preview": None}]


def test_long_and_untidy_first_messages_are_shortened_and_tidied(client):
    used_session(client, "  hello\n\n   there  " + "x" * 300)
    preview = listing(client)["sessions"][0]["preview"]
    assert preview.startswith("hello there xxx") and preview.endswith("…") and len(preview) <= 121


def test_people_only_see_their_own_conversations(client):
    mine = used_session(client, "alice's message", "alice")
    theirs = used_session(client, "bob's message", "bob")
    assert [s["session_id"] for s in listing(client, "alice")["sessions"]] == [mine]
    assert [s["session_id"] for s in listing(client, "bob")["sessions"]] == [theirs]
    assert client.delete(f"/sessions/{mine}", headers=_token("bob")).status_code == 404


# ---- starting a new conversation
def test_a_conversation_nobody_has_used_is_reused_instead_of_piling_up(client):
    first = create(client)
    second = create(client)
    assert first.json()["status"] == "created" and second.json()["status"] == "reused"
    assert second.json()["session_id"] == first.json()["session_id"]
    assert len(listing(client)["sessions"]) == 1


def test_once_it_has_been_used_the_next_click_makes_a_new_one(client):
    a = used_session(client)
    b = create(client).json()
    assert b["status"] == "created" and b["session_id"] != a


def test_the_limit_blocks_a_new_conversation_until_one_is_deleted(client, monkeypatch, purged):
    monkeypatch.setattr(main, "MAX_SESSIONS_PER_USER", 3)
    ids = [used_session(client, f"message {i}") for i in range(3)]
    blocked = create(client)
    assert blocked.status_code == 409 and "3 conversations" in blocked.json()["detail"]
    assert "Delete one" in blocked.json()["detail"]
    assert len(listing(client)["sessions"]) == 3                       # nothing was deleted for them

    assert client.delete(f"/sessions/{ids[0]}", headers=_token("alice")).status_code == 200
    assert create(client).status_code == 200


def test_the_limit_is_per_person(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_SESSIONS_PER_USER", 1)
    used_session(client, "alice", "alice")
    assert create(client, "alice").status_code == 409
    assert create(client, "bob").status_code == 200


def test_an_unused_conversation_is_offered_even_at_the_limit(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_SESSIONS_PER_USER", 2)
    used_session(client, "one")
    empty = create(client).json()["session_id"]                        # now at 2, one of them empty
    again = create(client)
    assert again.status_code == 200 and again.json()["session_id"] == empty


def test_the_default_limit_is_five():
    assert main.MAX_SESSIONS_PER_USER == 5


# ---- deleting
def test_deleting_removes_the_database_rows_and_asks_aws_to_remove_the_messages(client, purged):
    sid = used_session(client, "delete me")
    r = client.delete(f"/sessions/{sid}", headers=_token("alice"))
    assert r.status_code == 200 and r.json() == {"session_id": sid, "status": "deleted", "memory_purged": True}
    assert purged == [(sid, "alice")]
    assert listing(client)["sessions"] == []
    assert main.intake_store.customer_messages(sid) == []


def test_if_aws_cannot_be_reached_the_conversation_is_still_deleted_and_the_user_is_told(client, monkeypatch):
    def boom(sid, owner):
        raise RuntimeError("no credentials")
    monkeypatch.setattr(main, "purge_agentcore_session", boom)
    sid = used_session(client)
    r = client.delete(f"/sessions/{sid}", headers=_token("alice"))
    assert r.status_code == 200 and r.json()["memory_purged"] is False
    assert listing(client)["sessions"] == []


def test_a_conversation_cannot_be_deleted_while_a_reply_is_being_written(client, monkeypatch, purged):
    class Gated(StubAgent):
        def __init__(self, memory_session_id, actor_id, session_id=None):
            super().__init__(memory_session_id, actor_id)

        async def invoke_async(self, prompt):
            Gated.started.set()
            await Gated.release.wait()
            return await super().invoke_async(prompt)

    monkeypatch.setattr(main, "build_agent", Gated)
    monkeypatch.setattr(main, "TURN_TIMEOUT_SECONDS", 30)
    headers = _token("alice")

    async def scenario():
        Gated.started, Gated.release = asyncio.Event(), asyncio.Event()
        transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            sid = (await http.post("/sessions/create", headers=headers)).json()["session_id"]
            running = asyncio.create_task(http.post("/chat", json={"session_id": sid, "message": "one"}, headers=headers))
            await asyncio.wait_for(Gated.started.wait(), 5)
            refused = await http.delete(f"/sessions/{sid}", headers=headers)
            still_there = (await http.get("/sessions", headers=headers)).json()["sessions"]
            Gated.release.set()
            await running
            deleted = await http.delete(f"/sessions/{sid}", headers=headers)
            return sid, refused, still_there, deleted

    sid, refused, still_there, deleted = asyncio.run(scenario())
    assert refused.status_code == 409 and "still being processed" in refused.json()["detail"]
    assert [s["session_id"] for s in still_there] == [sid]
    assert deleted.status_code == 200


# ---- the AgentCore purge itself
class FakeAgentCore:
    def __init__(self, pages):
        self.pages, self.log = pages, []

    def list_events(self, **kw):
        self.log.append(("list", kw.get("nextToken")))
        index = int(kw.get("nextToken") or 0)
        page = {"events": [{"eventId": e} for e in self.pages[index]]}
        if index + 1 < len(self.pages):
            page["nextToken"] = str(index + 1)
        self.kw = kw
        return page

    def delete_event(self, **kw):
        self.log.append(("delete", kw["eventId"]))
        self.last_delete = kw


def test_purge_deletes_every_event_across_pages_using_the_apps_ids():
    fake = FakeAgentCore([["e1", "e2"], ["e3"], ["e4", "e5"]])
    assert agentcore.purge_session("11111111-2222-3333-4444-555555555555", "alice", client=fake, memory_id="mem-1") == 5
    actor, session = memory_ids("11111111-2222-3333-4444-555555555555", "alice")
    assert fake.kw["memoryId"] == "mem-1" and fake.kw["actorId"] == actor and fake.kw["sessionId"] == session
    assert fake.last_delete == {"memoryId": "mem-1", "actorId": actor, "sessionId": session, "eventId": "e5"}
    assert [e for kind, e in fake.log if kind == "delete"] == ["e1", "e2", "e3", "e4", "e5"]


def test_purge_lists_everything_before_deleting_anything():
    fake = FakeAgentCore([["e1"], ["e2"]])
    agentcore.purge_session("s", "alice", client=fake, memory_id="m")
    kinds = [kind for kind, _ in fake.log]
    assert kinds == ["list", "list", "delete", "delete"]                # deleting while paging could skip items


def test_purge_does_nothing_when_memory_is_not_configured(monkeypatch):
    monkeypatch.delenv("MEM_ID", raising=False)

    class Boom:
        def __getattr__(self, name):
            raise AssertionError("AWS must not be called")
    assert agentcore.purge_session("s", "alice", client=Boom()) == 0


def test_a_conversation_with_no_events_purges_zero():
    assert agentcore.purge_session("s", "alice", client=FakeAgentCore([[]]), memory_id="m") == 0


# ---- the database index behind the list
def test_the_owner_index_exists(tmp_path):
    store = SessionStore(str(tmp_path / "s.db"))
    names = {i["name"] for i in sa.inspect(store.engine).get_indexes("sessions")}
    assert "ix_sessions_owner_created" in names


# ---- the inspection helpers used by scripts/show_agentcore_memory.py
class FakeInspect:
    def list_actors(self, **kw):
        return {"actorSummaries": [{"actorId": "u-1"}, {"actorId": "u-2"}]}

    def list_sessions(self, **kw):
        return {"sessionSummaries": [{"sessionId": "s-a"}], "nextToken": None} if kw["actorId"] == "u-1" else {"sessionSummaries": []}

    def list_events(self, **kw):
        self.include = kw["includePayloads"]
        return {"events": [
            {"eventId": "1", "payload": [{"conversational": {"role": "USER", "content": {"text": "hello"}}}]},
            {"eventId": "2", "payload": [{"blob": {"x": 1}}]},
        ]}


def test_the_listing_helpers_page_through_actors_sessions_and_events():
    fake = FakeInspect()
    assert [a["actorId"] for a in agentcore.list_actors(fake, "m")] == ["u-1", "u-2"]
    assert [s["sessionId"] for s in agentcore.list_sessions(fake, "m", "u-1")] == ["s-a"]
    events = list(agentcore.list_events(fake, "m", "u-1", "s-a", include_payloads=True))
    assert len(events) == 2 and fake.include is True


def test_event_messages_show_roles_and_text_and_hide_state_blobs():
    events = list(agentcore.list_events(FakeInspect(), "m", "u-1", "s-a"))
    assert agentcore.event_messages(events[0]) == [("USER", "hello")]
    assert agentcore.event_messages(events[1]) == [("STATE", "(state)")]
    assert agentcore.event_messages({}) == []


def test_the_script_hides_message_text_unless_asked(monkeypatch, capsys):
    import importlib.util
    import os
    spec = importlib.util.spec_from_file_location(
        "show_agentcore_memory", os.path.join(os.path.dirname(__file__), "..", "scripts", "show_agentcore_memory.py"))
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    fake = FakeInspect()
    script.show_session(fake, "m", "u-1", "s-a", text=False)
    assert "2 event(s)" in capsys.readouterr().out
    script.show_session(fake, "m", "u-1", "s-a", text=True)
    out = capsys.readouterr().out
    assert "'hello'" in out


# ---- finding leftovers (scripts/show_agentcore_memory.py --prune)
class FakeMemory:
    """actors -> sessions -> event ids"""
    def __init__(self, data):
        self.data, self.deleted = data, []

    def list_actors(self, **kw):
        return {"actorSummaries": [{"actorId": a} for a in self.data]}

    def list_sessions(self, **kw):
        return {"sessionSummaries": [{"sessionId": s} for s in self.data[kw["actorId"]]]}

    def list_events(self, **kw):
        return {"events": [{"eventId": e} for e in self.data[kw["actorId"]][kw["sessionId"]]]}

    def delete_event(self, **kw):
        self.deleted.append((kw["sessionId"], kw["eventId"]))


def test_find_orphans_skips_known_empty_and_legacy_sessions():
    fake = FakeMemory({
        "u-1": {"s-aaaa": ["e1", "e2"], "s-bbbb": ["e3"], "s-cccc": []},
        "orchestrator_actor_1": {"orchestrator_session_1": ["e9"]},
    })
    assert agentcore.find_orphans(fake, "m", ["AAAA"]) == [("u-1", "s-bbbb", 1)]
    legacy = agentcore.find_orphans(fake, "m", ["aaaa"], include_legacy=True)
    assert ("orchestrator_actor_1", "orchestrator_session_1", 1) in legacy


def test_delete_session_events_deletes_only_that_session():
    fake = FakeMemory({"u-1": {"s-a": ["e1", "e2"]}})
    assert agentcore.delete_session_events(fake, "m", "u-1", "s-a") == 2
    assert fake.deleted == [("s-a", "e1"), ("s-a", "e2")]


def test_all_ids_lists_every_session(tmp_path):
    store = SessionStore(str(tmp_path / "s.db"))
    store.create("11111111-2222-3333-4444-555555555555", "alice")
    store.create("11111111-2222-3333-4444-666666666666", "bob")
    assert sorted(store.all_ids()) == ["11111111-2222-3333-4444-555555555555", "11111111-2222-3333-4444-666666666666"]


# ---- demo limits
def test_daily_message_limit_stops_the_next_message_with_a_429(client, monkeypatch):
    monkeypatch.setattr(main, "DAILY_MESSAGE_LIMIT", 2)
    sid = used_session(client, "one")
    say(client, sid, "two")
    r = client.post("/chat", json={"session_id": sid, "message": "three"}, headers=_token("alice"))
    assert r.status_code == 429 and "2 messages per day" in r.json()["detail"]
    other = used_session(client, "bob's first", user="bob")          # the limit is per user
    assert other


def test_no_daily_limit_by_default(client):
    sid = used_session(client, "one")
    for i in range(6):
        say(client, sid, f"m{i}")


def test_uploads_can_be_switched_off(client, monkeypatch):
    monkeypatch.setattr(main, "UPLOADS_ENABLED", False)
    sid = create(client).json()["session_id"]
    r = client.post("/chat/upload", data={"session_id": sid, "message": "here"},
                    files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")}, headers=_token("alice"))
    assert r.status_code == 403 and "switched off" in r.json()["detail"]


def test_messages_since_counts_only_that_users_recent_messages(tmp_path):
    from src.intake.store import IntakeStore
    store = SessionStore(str(tmp_path / "s.db"))
    intake = IntakeStore(str(tmp_path / "s.db"))
    a, b = "11111111-2222-3333-4444-555555555555", "11111111-2222-3333-4444-666666666666"
    store.create(a, "alice")
    store.create(b, "bob")
    intake.add_customer_message(a, "hi", True)
    intake.add_customer_message(a, "again", True)
    intake.add_customer_message(b, "bob", True)
    assert store.messages_since("alice", 0) == 2
    assert store.messages_since("alice", 9_999_999_999) == 0
    assert store.messages_since("bob", 0) == 1
