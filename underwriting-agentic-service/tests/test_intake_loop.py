"""The intake question loop: answers the customer gave were rejected, so the agent kept asking.

Replays the manual test. The customer typed the words in TYPED; the intake agent used to receive only the
orchestrator's paraphrase, so it quoted 'none' / 'under £25,000' / 'comprehensive' (words never typed).
"""
import asyncio
import logging

import pytest

from src.intake.service import IntakeService
from src.intake.store import IntakeStore
from src.intake.tools import build_intake_handoff_tool
from src.tools.schemas import normalise_income, normalise_postcode

# What the customer actually typed in that session (from customer_messages).
TYPED = [
    "Age 21, engine 2.5L , policy type  comp ",
    "student, 1000 , drive to uni , no claims",
    "no claims at all , and 250 miles per year ",
    "no convictions , and I dont earn yet",
    "yes thats right",
    "Yes confirm ",
    "under 25000",
]

# The payloads from the debug log: the paraphrase's words, not the customer's.
PARAPHRASED = {
    "claim_history": {"value": 0, "customer_said": "none"},
    "income": {"value": "low", "customer_said": "under £25,000"},
    "policy_type": {"value": "COMP", "customer_said": "comprehensive"},
}


def said(value, words):
    return {"value": value, "customer_said": words}


@pytest.fixture
def store(tmp_path):
    return IntakeStore(str(tmp_path / "s.db"))


@pytest.fixture
def svc(store):
    for message in TYPED:
        store.add_customer_message("s1", message)
    return IntakeService("s1", store)


def rest_of_the_record(svc):
    """Everything except claim history, income and policy type: present and confirmed."""
    svc.store.add_customer_message("s1", "my postcode is S10 2TN")
    svc.store.replace_pending("s1", "dvla", {"year": 2018, "insurance_grade": 6})
    svc.store.confirm("s1", svc.store.pending_version("s1"), ["year", "insurance_grade"], {})
    out = svc.save_fields({
        "age": said(21, "Age 21"), "occupation": said("student", "student"),
        "postcode": said("S10 2TN", "S10 2TN"), "annual_mileage": said(250, "250 miles"),
        "driving_history_points": said(0, "no convictions"), "car_usage": said("social", "drive to uni"),
        "engine_size": said(2.5, "2.5L"),
    })
    assert out["invalid"] == [], out


# ---- the root cause, pinned
def test_paraphrased_quotes_are_rejected_and_nothing_is_saved(svc):
    """The old behaviour: reproduced so it is clear why the agent kept re-asking."""
    out = svc.save_fields({k: v for k, v in PARAPHRASED.items() if k != "income"})
    assert out["saved"] == []
    assert {(p["field"], p["kind"], p["action"]) for p in out["invalid"]} == {
        ("claim_history", "missing", "ask_user"), ("policy_type", "missing", "ask_user")}
    assert svc.store.confirmed_values("s1") == {} and svc.store.fields("s1") == {}


def test_income_in_the_paraphrase_now_matches_because_formatting_is_ignored(svc):
    # "under £25,000" vs the typed "under 25000": the same words once currency formatting is ignored
    assert svc.save_fields({"income": PARAPHRASED["income"]})["saved"] == ["income"]


def test_the_customers_own_words_save_the_same_values(svc):
    out = svc.save_fields({
        "claim_history": said(0, "no claims"), "income": said("low", "under 25000"),
        "policy_type": said("COMP", "comp"), "policy_type_source": "user",
    })
    assert out["invalid"] == [] and out["saved"] == ["claim_history", "income", "policy_type", "policy_type_source"]


def test_currency_formatting_does_not_defeat_the_check(svc):
    # typed "under 25000"; the agent quotes it with the pound sign and comma
    assert svc.save_fields({"income": said("low", "under £25,000")})["saved"] == ["income"]


# ---- the fix: code gives the intake agent the customer's real words
class FakeIntakeAgent:
    """A deterministic 'model': it can only quote words that are in the prompt it is given."""

    def __init__(self, svc, plan):
        self.svc, self.plan, self.messages, self.prompts = svc, plan, ["stale history"], []

    async def invoke_async(self, prompt):
        self.prompts.append(prompt)
        fields = {}
        for field, (value, words) in self.plan.items():
            assert words in prompt, f"{words!r} is not in the intake agent's input"
            fields[field] = said(value, words)
        self.result = self.svc.save_fields(fields)
        return "I've noted that."


def call(tool, **kw):
    return asyncio.run(tool(**kw))


def test_handoff_gives_the_agent_the_latest_words_verbatim_and_the_status(svc):
    agent = FakeIntakeAgent(svc, {})
    tool = build_intake_handoff_tool(svc, agent)
    call(tool, note="User income is under £25,000, claim history is none.")
    prompt = agent.prompts[0]
    assert '"""under 25000"""' in prompt                                   # their latest message, exactly
    assert "no claims at all" in prompt                                     # earlier messages too
    assert "already_saved" in prompt and "groups" in prompt                 # the current status
    assert "NOT the customer's words" in prompt and "claim history is none" in prompt   # the note is labelled
    assert agent.messages == []                                             # reset: the store is its memory


def test_one_turn_saves_all_three_and_the_loop_is_gone(svc):
    rest_of_the_record(svc)
    agent = FakeIntakeAgent(svc, {"claim_history": (0, "no claims"), "income": ("low", "under 25000"),
                                  "policy_type": ("COMP", "comp")})
    call(build_intake_handoff_tool(svc, agent), note="")
    svc.save_fields({"policy_type_source": "user"})
    assert agent.result["invalid"] == []

    status = svc.status()
    assert not {"claim_history", "income", "policy_type"} & set(status["missing"])
    assert {"claim_history", "income", "policy_type"} <= set(status["already_saved"])
    assert status["groups"] == [] and status["ready_for_final_check"] is True   # nothing left to ask
    assert svc.finalise()["complete"] is True


def test_an_orchestrator_note_cannot_stand_in_for_the_customers_words(svc):
    agent = FakeIntakeAgent(svc, {})
    call(build_intake_handoff_tool(svc, agent), note="The customer said they earn £90,000")
    out = svc.save_fields({"income": said("high", "they earn £90,000")})   # quoting the note
    assert out["invalid"][0]["kind"] == "missing" and svc.store.confirmed_values("s1") == {}


def test_the_assistants_last_reply_is_part_of_the_handoff(svc):
    svc.store.add_assistant_message("s1", "I've noted: no claims. Tell me if that's wrong.")
    assert "I've noted: no claims" in svc.handoff_prompt()


# ---- the retry cap
def test_a_retry_capped_field_is_saveable_again_when_the_customer_restates_it(svc):
    for _ in range(3):
        last = svc.save_fields({"income": said("lots of money", "under 25000")})["invalid"][0]
    assert last["action"] == "ask_user_to_confirm"                          # capped

    svc.store.add_customer_message("s1", "i said under 25000")             # the customer restates it
    out = svc.save_fields({"income": said("low", "under 25000")})
    assert out["saved"] == ["income"] and svc.store.confirmed_values("s1")["income"] == "low"
    assert svc.store.fields("s1")["income"]["source"] == "user"
    assert svc.store.bump_retry("s1", "income") == 1                       # count was reset


def test_a_new_customer_message_clears_every_retry_count(svc):
    svc.save_fields({"income": said("lots of money", "under 25000")})
    svc.save_fields({"age": said("old", "Age 21")})
    svc.store.add_customer_message("s1", "ok, I'm 21")
    assert svc.store.bump_retry("s1", "income") == 1 and svc.store.bump_retry("s1", "age") == 1


# ---- registration vs postcode
@pytest.mark.parametrize("reg", ["ZZ99ZZZ", "AA02AAA", "ab12 cde", "A123 BCD"])
def test_a_registration_is_never_saved_as_a_postcode(svc, reg):
    svc.store.add_customer_message("s1", reg)
    out = svc.save_fields({"postcode": said(reg, reg)})
    assert out["saved"] == [] and "postcode" not in svc.store.confirmed_values("s1")
    problem = out["invalid"][0]
    assert problem["kind"] == "format" and "dvla_lookup" in problem["reason"]


@pytest.mark.parametrize("given,stored", [("m12", "M12"), ("RG1 2AB", "RG1 2AB"), ("rg12ab", "RG1 2AB"),
                                          ("SW1A  2AA", "SW1A 2AA"), ("S10 2TN", "S10 2TN")])
def test_real_postcodes_are_accepted_and_normalised(given, stored):
    assert normalise_postcode(given) == stored


@pytest.mark.parametrize("bad", ["hello", "12345", "", "ZZ99ZZZ9", "1AB 2CD"])
def test_non_postcodes_are_refused(bad):
    with pytest.raises(ValueError, match="postcode"):
        normalise_postcode(bad)


# ---- income wording
@pytest.mark.parametrize("said_it", ["I don't earn yet", "I dont earn yet", "student", "no income",
                                     "I'm unemployed", "£0", 0, "under 25000", "under £25,000"])
def test_no_income_and_low_wording_map_to_low(said_it):
    assert normalise_income(said_it) == "low"


@pytest.mark.parametrize("said_it,band", [("£42,000", "medium"), ("42k", "medium"), ("25000", "medium"),
                                          ("£25,000–£60,000", "medium"), ("over £60,000", "high"),
                                          ("high", "high"), (70000, "high")])
def test_income_amounts_map_to_the_script_bands(said_it, band):
    assert normalise_income(said_it) == band


def test_unreadable_income_is_refused_not_defaulted():
    with pytest.raises(ValueError, match="income"):
        normalise_income("banana")


def test_i_dont_earn_yet_is_saved_as_low(svc):
    out = svc.save_fields({"income": said("I don't earn yet", "I dont earn yet")})
    assert out["saved"] == ["income"] and svc.store.confirmed_values("s1")["income"] == "low"


# ---- policy type source cannot exist without policy type
def test_policy_type_source_alone_is_refused(svc):
    out = svc.save_fields({"policy_type_source": "user"})
    assert out["saved"] == [] and out["invalid"][0]["kind"] == "missing"


def test_policy_type_source_is_accepted_in_the_same_batch_as_policy_type(svc):
    out = svc.save_fields({"policy_type_source": "user", "policy_type": said("COMP", "comp")})
    assert out["saved"] == ["policy_type", "policy_type_source"]


# ---- logging of tool results
def test_tool_results_are_debug_logged_with_the_session_id(svc, caplog):
    with caplog.at_level(logging.DEBUG, logger="fairquote.intake"):
        svc.save_fields({"claim_history": said(0, "no claims")})
        svc.status()
        svc.finalise()
    text = "\n".join(r.getMessage() for r in caplog.records)
    for name in ("save_fields", "status", "finalise"):
        assert f"intake.{name} session=s1" in text
    assert '"saved": ["claim_history"]' in text and '"complete": false' in text
