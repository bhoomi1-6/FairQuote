"""Car usage: 'yes I drive to my job' is commuting, never business use."""
import pytest

from src.intake.service import IntakeService
from src.intake.store import IntakeStore


def said(value, words):
    return {"value": value, "customer_said": words}


@pytest.fixture
def svc(tmp_path):
    return IntakeService("s1", IntakeStore(str(tmp_path / "s.db")))


def customer_says(svc, text):
    svc.store.add_customer_message("s1", text)


@pytest.mark.parametrize("words", ["yes I drive to my job", "yes thats right, to work", "I drive to the office every day",
                                   "I commute", "yes", "yes I drive to my job and use the car at weekends too"])
def test_commuting_or_a_bare_yes_is_never_saved_as_business_use(svc, words):
    customer_says(svc, words)
    out = svc.save_fields({"car_usage": said("commercial", words)})
    assert out["saved"] == [] and "car_usage" not in svc.store.confirmed_values("s1")
    problem = out["invalid"][0]
    assert problem["kind"] == "evidence_mismatch" and problem["action"] == "ask_user"
    assert "TO a job" in problem["reason"] and "commuting" in problem["reason"]


def test_the_same_words_are_saved_as_commuting(svc):
    customer_says(svc, "yes I drive to my job")
    out = svc.save_fields({"car_usage": said("commute", "I drive to my job")})
    assert out["saved"] == ["car_usage"] and svc.store.confirmed_values("s1")["car_usage"] == "commute"


@pytest.mark.parametrize("words", [
    "yes, I visit clients all day", "I drive between sites for work", "I do deliveries", "yes I drive for my job",
    "I travel to meetings in my car", "it's for business use", "I drive as part of my job",
])
def test_driving_during_work_is_business_use(svc, words):
    customer_says(svc, words)
    assert svc.save_fields({"car_usage": said("commercial", words)})["saved"] == ["car_usage"]


@pytest.mark.parametrize("value", ["commute", "social"])
def test_business_driving_cannot_be_saved_as_a_lower_class(svc, value):
    customer_says(svc, "I drive to the office but also visit clients")
    out = svc.save_fields({"car_usage": said(value, "I drive to the office but also visit clients")})
    assert out["saved"] == [] and out["invalid"][0]["kind"] == "evidence_mismatch"
    assert "Business use" in out["invalid"][0]["reason"]


def test_hire_and_reward_is_still_refused_outright(svc):
    customer_says(svc, "I drive for Uber")
    out = svc.save_fields({"car_usage": said("taxi", "I drive for Uber")})
    assert out["saved"] == [] and out["invalid"][0]["kind"] == "invalid"


def test_a_mismatch_is_a_question_for_the_customer_not_a_problem_to_show_at_the_top(svc):
    customer_says(svc, "yes I drive to my job")
    svc.save_fields({"car_usage": said("commercial", "yes I drive to my job")})
    assert svc.store.problems("s1") == {}                       # nothing the customer got wrong


# ---- the read-back names the class in plain words
@pytest.mark.parametrize("value,sentence", [
    ("commute", "So that's Social, Domestic, Pleasure and Commuting: you drive to work, but not as part of your job."),
    ("commercial", "So that's Business Use: you drive as part of your job"),
    ("social", "So that's Social, Domestic and Pleasure"),
])
def test_the_save_returns_a_plain_words_read_back_for_the_class(svc, value, sentence):
    words = {"commute": "I drive to work", "commercial": "I visit clients", "social": "just for fun"}[value]
    customer_says(svc, words)
    out = svc.save_fields({"car_usage": said(value, words)})
    assert any(line.startswith(sentence) for line in out["read_back"])
    assert out["read_back"][0].startswith("Thanks — I've noted:")


def test_the_cover_read_back_says_what_is_and_isnt_covered(svc):
    customer_says(svc, "third party fire and theft please")
    out = svc.save_fields({"policy_type": said("TPFT", "third party fire and theft"), "policy_type_source": "user"})
    assert any("not accident damage to your own car" in line for line in out["read_back"])


def test_the_guidance_given_to_the_agent_matches_the_rule():
    from src.intake.questions import SAVE_GUIDANCE
    text = SAVE_GUIDANCE["car_usage"]
    assert "DURING work" in text and "is COMMUTING" in text and "'yes' on its own is not enough" in text
