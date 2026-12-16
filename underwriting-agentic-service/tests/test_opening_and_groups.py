"""The opening reply and the grouped, ordered list of everything still missing."""
import json
from pathlib import Path

import pytest

from src.intake.questions import (
    CHECK_GROUP_TITLE, GROUPS, OPENING_SCRIPT, PENDING_REMINDER, QUESTION_SCRIPTS, build_groups, noted_line,
)
from src.intake.service import IntakeService
from src.intake.store import IntakeStore
from src.intake.validation import REQUIRED_FIELDS

MOCK = Path(__file__).resolve().parents[2] / "dvla-mock-server" / "vehicles.json"
COROLLA = next(v for v in json.loads(MOCK.read_text()) if v["registration"] == "AA02AAA")


def said(value, words):
    return {"value": value, "customer_said": words}


@pytest.fixture
def svc(tmp_path):
    return IntakeService("s1", IntakeStore(str(tmp_path / "s.db")))


def listed(status):
    return [i["field"] for g in status["groups"] for i in g["items"]]


def titles(status):
    return [g["title"] for g in status["groups"]]


# ---- Task 4: the opening
def test_an_empty_record_returns_the_opening(svc):
    status = svc.status()
    assert status["opening"] == OPENING_SCRIPT


def test_the_opening_offers_both_ways_to_start_and_asks_for_the_registration(svc):
    text = OPENING_SCRIPT.lower()
    assert "upload your driving licence" in text and "date of birth" in text and "postcode" in text
    assert "or just type your details" in text
    assert "vehicle registration number" in text and "lookup fills in most of the vehicle details" in text
    assert text.startswith("welcome to fairquote")


def test_the_opening_lists_what_will_be_needed_from_the_same_groups_code_uses():
    for title, fields in GROUPS:
        assert title in OPENING_SCRIPT                                 # cannot drift from the grouping
    for needed in ("age", "occupation", "postcode", "annual income band", "claims in the last 5 years",
                   "penalty points or convictions", "annual mileage", "how you use the car", "level of cover"):
        assert needed in OPENING_SCRIPT


def test_the_opening_goes_away_once_anything_is_saved_or_looked_up(svc):
    svc.store.add_customer_message("s1", "I am 25")
    svc.save_fields({"age": said(25, "I am 25")})
    assert "opening" not in svc.status()


def test_a_lookup_alone_ends_the_opening(svc):
    svc.record_dvla(COROLLA)
    assert "opening" not in svc.status()


# ---- Task 5: grouped, ordered, complete
def test_an_empty_record_asks_for_the_registration_first_and_everything_else_in_group_order(svc):
    status = svc.status()
    assert titles(status) == [title for title, _ in GROUPS]
    assert listed(status) == ["registration", "age", "occupation", "postcode", "income", "claim_history",
                              "driving_history_points", "annual_mileage", "car_usage", "policy_type"]
    first = status["groups"][0]["items"][0]
    assert first["question"] == QUESTION_SCRIPTS["registration"] and "dvla_lookup" in first["save_as"]


def test_vehicle_fields_are_asked_after_the_lookup_not_alongside_the_registration(svc):
    assert not {"engine_size", "year", "insurance_grade"} & set(listed(svc.status()))


def test_every_missing_field_is_in_the_list(svc):
    status = svc.status()
    covered = set(listed(status)) | {"engine_size", "year", "insurance_grade", "policy_type_source"}
    assert set(status["missing"]) <= covered                         # the vehicle trio is covered by registration
    assert set(REQUIRED_FIELDS) - {"policy_type_source"} - {"engine_size", "year", "insurance_grade"} <= set(listed(status))


def test_after_the_lookup_only_what_it_did_not_provide_is_asked_with_the_app_reminder(svc):
    svc.record_dvla(COROLLA)
    status = svc.status()
    vehicle = status["groups"][0]
    assert vehicle["title"] == "Your vehicle"
    assert [i["field"] for i in vehicle["items"]] == ["engine_size", "pending_confirmation"]
    assert vehicle["items"][1]["question"] == PENDING_REMINDER
    assert "registration" not in listed(status) and "year" not in listed(status)


def test_the_reminder_goes_away_when_nothing_is_pending(svc):
    svc.record_dvla(COROLLA)
    svc.store.confirm("s1", svc.store.pending_version("s1"), ["year", "insurance_grade"], {})
    assert "pending_confirmation" not in listed(svc.status())


def test_saved_fields_are_never_asked_again(svc):
    svc.store.add_customer_message("s1", "I am 25, a software developer, postcode CV1 2JU")
    svc.save_fields({"age": said(25, "I am 25"), "occupation": said("software developer", "software developer"),
                     "postcode": said("CV1 2JU", "CV1 2JU")})
    status = svc.status()
    assert not set(status["already_saved"]) & set(listed(status))
    assert {"age", "occupation", "postcode"} == set(status["already_saved"])
    assert listed(status)[:2] == ["registration", "income"]          # the About you group shrinks to what's left


def test_a_group_with_nothing_missing_disappears(svc):
    svc.store.add_customer_message("s1", "no claims, no points, 8000 miles")
    svc.save_fields({"claim_history": said(0, "no claims"), "driving_history_points": said(0, "no points"),
                     "annual_mileage": said(8000, "8000 miles")})
    assert "Your driving" not in titles(svc.status())


def test_scripted_wording_is_carried_into_the_list_with_its_options(svc):
    items = {i["field"]: i for g in svc.status()["groups"] for i in g["items"]}
    assert "Third Party Only" in items["policy_type"]["question"] and "nothing for your own car" in items["policy_type"]["question"]
    assert "Under £25,000" in items["income"]["question"]
    assert items["car_usage"]["question"] == QUESTION_SCRIPTS["car_usage"] and "follow_up" in items["car_usage"]


# ---- invalid answers first
def test_an_unacceptable_answer_goes_in_the_first_group_with_its_reason(svc):
    svc.store.add_customer_message("s1", "I am 16")
    out = svc.save_fields({"age": said(16, "I am 16")})
    assert out["invalid"][0]["kind"] == "invalid"
    status = svc.status()
    assert titles(status)[0] == CHECK_GROUP_TITLE
    first = status["groups"][0]["items"][0]
    assert first["field"] == "age" and "at least 18" in first["problem"] and first["question"] == QUESTION_SCRIPTS["age"]
    assert status["invalid"][0]["field"] == "age" and status["invalid"][0]["kind"] == "invalid"
    assert listed(status).count("age") == 1                          # not repeated in its normal group


def test_the_problem_clears_when_the_customer_gives_a_valid_answer(svc):
    svc.store.add_customer_message("s1", "I am 16")
    svc.save_fields({"age": said(16, "I am 16")})
    svc.store.add_customer_message("s1", "sorry, I am 26")
    svc.save_fields({"age": said(26, "I am 26")})
    status = svc.status()
    assert CHECK_GROUP_TITLE not in titles(status) and status["invalid"] == [] and "age" in status["already_saved"]


def test_the_problem_stays_at_the_top_until_it_is_fixed(svc):
    svc.store.add_customer_message("s1", "I am 16")
    svc.save_fields({"age": said(16, "I am 16")})
    svc.store.add_customer_message("s1", "I earn 35000")
    svc.save_fields({"income": said("medium", "35000")})
    assert titles(svc.status())[0] == CHECK_GROUP_TITLE


def test_engine_size_out_of_range_is_reported_in_plain_words_first(svc):
    svc.record_dvla(COROLLA)
    svc.store.add_customer_message("s1", "my engine is 12 litres")
    svc.save_fields({"engine_size": said(12, "12 litres")})
    status = svc.status()
    first = status["groups"][0]
    assert first["title"] == CHECK_GROUP_TITLE and first["items"][0]["field"] == "engine_size"
    assert "at most 10" in first["items"][0]["problem"]


# ---- partial answers and completion
def test_answering_part_of_the_list_leaves_the_rest_in_the_same_grouped_format(svc):
    svc.store.add_customer_message("s1", "no claims and no points")
    svc.save_fields({"claim_history": said(0, "no claims"), "driving_history_points": said(0, "no points")})
    status = svc.status()
    assert titles(status) == ["Your vehicle", "About you", "Your driving", "How you use the car", "Your cover"]
    assert listed(status).count("annual_mileage") == 1 and "claim_history" not in listed(status)


def test_policy_type_source_is_an_internal_item_when_cover_is_saved_without_it(svc):
    svc.store.add_customer_message("s1", "comp")
    svc.save_fields({"policy_type": said("COMP", "comp")})
    items = [i for g in svc.status()["groups"] if g["title"] == "Your cover" for i in g["items"]]
    assert items == [{"field": "policy_type_source", "internal": True, "save_as": items[0]["save_as"]}]


def test_nothing_left_means_ready_for_the_final_check(svc):
    from test_provenance import said as _said  # noqa: F401  (same helper shape)
    svc.store.add_customer_message("s1", "everything: 25, nurse, CV1 2JU, 35000, no claims, no points, 2000 miles, "
                                        "1.8 litre, 2020, 7, I drive to work, comp")
    svc.save_fields({
        "age": said(25, "25"), "occupation": said("nurse", "nurse"), "postcode": said("CV1 2JU", "CV1 2JU"),
        "income": said("medium", "35000"), "claim_history": said(0, "no claims"),
        "driving_history_points": said(0, "no points"), "annual_mileage": said(2000, "2000 miles"),
        "engine_size": said(1.8, "1.8 litre"), "year": said(2020, "2020"), "insurance_grade": said(7, "7"),
        "car_usage": said("commute", "I drive to work"), "policy_type": said("COMP", "comp"),
        "policy_type_source": "user",
    })
    status = svc.status()
    assert status["groups"] == [] and status["missing"] == [] and status["ready_for_final_check"] is True
    assert svc.finalise()["complete"] is True


def test_build_groups_is_pure_and_takes_the_pending_flag():
    groups = build_groups(["engine_size", "age"], {}, has_pending=True)
    assert [g["title"] for g in groups] == ["Your vehicle", "About you"]
    assert groups[0]["items"][-1]["field"] == "pending_confirmation"


# ---- the "I've noted" line
def test_noted_line_reads_back_what_was_saved():
    assert noted_line({"age": 25, "occupation": "software developer", "postcode": "CV1 2JU"}) == \
        "Thanks — I've noted: age 25, software developer, CV1 2JU."
    assert noted_line({"claim_history": 0, "driving_history_points": 0, "annual_mileage": 8000}) == \
        "Thanks — I've noted: no claims, no penalty points, about 8,000 miles a year."
    assert "income in the under £25,000 band" in noted_line({"income": "low"})
    assert noted_line({}) == ""
