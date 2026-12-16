"""Problem 3: the wording of closed questions comes from code, and can't drift from the schema."""
from typing import get_args

import pytest

from src.intake.questions import (
    ASKED_LAST, CAR_USAGE_OPTIONS, FOLLOW_UPS, INCOME_OPTIONS, POLICY_TYPE_OPTIONS, QUESTION_OPTIONS,
    QUESTION_SCRIPTS, SAVE_GUIDANCE, order_missing, question_for,
)
from src.intake.validation import REQUIRED_FIELDS
from src.intake.service import IntakeService
from src.intake.store import IntakeStore
from src.tools.schemas import DriverInput, PolicyType, normalise_car_usage, normalise_policy_type


def literal_values(model, field):
    return set(get_args(model.model_fields[field].annotation))


def test_option_values_match_the_schema():
    assert set(POLICY_TYPE_OPTIONS.values()) == set(get_args(PolicyType))
    assert set(CAR_USAGE_OPTIONS.values()) == literal_values(DriverInput, "car_usage")
    assert set(INCOME_OPTIONS.values()) == literal_values(DriverInput, "income")


def test_every_required_field_has_a_question_and_the_choices_have_options_and_guidance():
    assert set(REQUIRED_FIELDS) - {"policy_type_source"} <= set(QUESTION_SCRIPTS)      # nothing can be missing unasked
    assert set(QUESTION_OPTIONS) == {"policy_type", "car_usage", "income"} <= set(SAVE_GUIDANCE)


@pytest.mark.parametrize("label,code", POLICY_TYPE_OPTIONS.items())
def test_each_cover_label_is_understood_by_the_normaliser(label, code):
    assert normalise_policy_type(label) == code


@pytest.mark.parametrize("label,code", CAR_USAGE_OPTIONS.items())
def test_each_usage_label_is_understood_by_the_normaliser(label, code):
    assert normalise_car_usage(label) == code


def test_policy_type_script_lists_all_three_options_with_their_explanations():
    text = QUESTION_SCRIPTS["policy_type"]
    assert text.startswith("Which level of cover would you like?")
    assert "- **Comprehensive**: covers damage to your own car even if the accident is your fault, plus fire, theft and other people." in text
    assert ("- **Third Party, Fire and Theft**: covers other people, plus your car if it's stolen or catches fire. "
            "It doesn't cover accident damage to your own car.") in text
    assert ("- **Third Party Only**: the legal minimum. It covers damage and injury you cause to other people, "
            "and nothing for your own car.") in text
    assert text.endswith("most drivers choose Comprehensive — I can quote all three so you can compare.")


def test_car_usage_is_a_two_step_closed_flow():
    assert QUESTION_SCRIPTS["car_usage"] == (
        "Apart from getting to and from work, do you ever drive for your job — like visiting clients, "
        "travelling between sites, or making deliveries?")
    assert FOLLOW_UPS["car_usage"] == "Do you drive to a regular place of work, or to a station on the way to work?"
    assert "hire and reward" in SAVE_GUIDANCE["car_usage"]


def test_income_script_uses_the_three_bands():
    assert QUESTION_SCRIPTS["income"] == (
        "Roughly what is your annual income? Under £25,000, £25,000–£60,000, or over £60,000?")


def test_missing_fields_follow_the_group_order_with_usage_and_cover_last():
    shuffled = ["policy_type", "age", "policy_type_source", "car_usage", "income", "postcode", "annual_mileage"]
    assert order_missing(shuffled) == ["age", "postcode", "income", "annual_mileage", "car_usage",
                                       "policy_type", "policy_type_source"]
    assert ASKED_LAST == ("car_usage", "policy_type", "policy_type_source")


def test_question_for_includes_follow_up_only_where_there_is_one():
    assert "follow_up" in question_for("car_usage") and "follow_up" not in question_for("policy_type")
    assert question_for("income")["question"] == QUESTION_SCRIPTS["income"]


@pytest.fixture
def svc(tmp_path):
    return IntakeService("s1", IntakeStore(str(tmp_path / "s.db")))


def test_status_lists_usage_then_cover_last_in_its_groups(svc):
    titles = [g["title"] for g in svc.status()["groups"]]
    assert titles[-2:] == ["How you use the car", "Your cover"]
    items = {i["field"]: i for g in svc.status()["groups"] for i in g["items"]}
    assert items["income"]["question"] == QUESTION_SCRIPTS["income"]
    assert items["car_usage"]["follow_up"] == FOLLOW_UPS["car_usage"]


def test_status_drops_a_question_once_the_field_is_saved(svc):
    svc.store.add_customer_message("s1", "I earn about £42,000")
    svc.save_fields({"income": {"value": "medium", "customer_said": "£42,000"}})
    fields = [i["field"] for g in svc.status()["groups"] for i in g["items"]]
    assert "income" not in fields and "car_usage" in fields


def test_save_response_also_lists_missing_in_asking_order(svc):
    assert svc.save_fields({})["missing"][-3:] == ["car_usage", "policy_type", "policy_type_source"]
    missing = svc.save_fields({})["missing"]
    assert missing.index("age") < missing.index("claim_history") < missing.index("car_usage")
