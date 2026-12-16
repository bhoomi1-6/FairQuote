"""Policy type and car usage at intake: synonyms, strict schemas, and the three-level quote."""
import pytest
from pydantic import ValidationError

from src.tools.clause_selection import select_sections
from src.tools.premium_calculator import compute_all_cover_levels, compute_premium
from src.tools.schemas import (
    CoverInput,
    DriverInput,
    IntakeSummary,
    VehicleInput,
    normalise_car_usage,
    normalise_policy_type,
)


@pytest.mark.parametrize("text,code", [
    ("comprehensive", "COMP"), ("Comp", "COMP"), ("fully comp", "COMP"), ("FULLY COMPREHENSIVE", "COMP"),
    ("third party fire and theft", "TPFT"), ("Third Party, Fire & Theft", "TPFT"),
    ("tpft", "TPFT"), ("TPF&T", "TPFT"), ("third-party fire  and theft", "TPFT"),
    ("third party only", "TPO"), ("Third Party", "TPO"), ("tpo", "TPO"), ("  TPO ", "TPO"),
])
def test_every_policy_type_synonym(text, code):
    assert normalise_policy_type(text) == code


@pytest.mark.parametrize("bad", ["", "   ", None, 3, "gold", "third party fire", "full"])
def test_policy_type_garbage_lists_accepted_values(bad):
    with pytest.raises(ValueError, match=r"policy_type must be one of \['COMP', 'TPFT', 'TPO'\]"):
        normalise_policy_type(bad)


def test_calculator_and_clause_selection_accept_fully_comp():
    out = compute_premium(0.0, 1000.0, {}, {"insurance_grade": 15}, "fully comp")
    assert out["policy_type"] == "COMP" and out["final_premium"] == pytest.approx(1600.0)
    assert select_sections("fully comp", 35, "social")[0]["section"] == "COMP-01"


def test_cover_input_is_strict():
    assert CoverInput(policy_type="fully comp", policy_type_source="user").policy_type == "COMP"
    with pytest.raises(ValidationError):
        CoverInput(policy_type_source="user")                                   # no default
    with pytest.raises(ValidationError):
        CoverInput(policy_type="COMP")                                          # source is explicit too
    with pytest.raises(ValidationError):
        CoverInput(policy_type="gold", policy_type_source="user")
    with pytest.raises(ValidationError):
        CoverInput(policy_type="COMP", policy_type_source="user", extra="x")


@pytest.mark.parametrize("text,code", [
    ("social", "social"), ("SDP", "social"), ("pleasure", "social"),
    ("SDP+C", "commute"), ("commuting", "commute"), ("commute", "commute"),
    ("business", "commercial"), ("Business Use", "commercial"), ("commercial", "commercial"),
])
def test_car_usage_synonyms(text, code):
    assert normalise_car_usage(text) == code


@pytest.mark.parametrize("vague", ["mixed", "work", ""])
def test_vague_usage_asks_the_clarifying_question_instead_of_guessing(vague):
    with pytest.raises(ValueError, match="Apart from getting to and from work"):
        normalise_car_usage(vague)


@pytest.mark.parametrize("job", ["taxi driver", "Uber", "courier", "food delivery apps", "ride-share"])
def test_hire_and_reward_is_not_mapped(job):
    with pytest.raises(ValueError, match="specialist"):
        normalise_car_usage(job)


def test_driver_input_uses_the_usage_normaliser():
    base = dict(age=30, occupation="nurse", postcode="M1", claim_history=0, driving_history_points=0,
                annual_mileage=8000, income="medium")
    assert DriverInput(**base, car_usage="SDP+C").car_usage == "commute"
    with pytest.raises(ValidationError, match="Do not guess"):
        DriverInput(**base, car_usage="mixed")


def test_all_cover_levels_share_one_risk_score_and_put_comp_first():
    out = compute_all_cover_levels(0.2, 500.0, {}, {"insurance_grade": 15})
    assert list(out) == ["COMP", "TPFT", "TPO"]
    assert [out[k]["final_premium"] for k in out] == pytest.approx([650 * 1.6, 650 * 1.25, 650.0])
    assert {v["risk_multiplier"] for v in out.values()} == {1.3}      # same risk score in all three


def test_unsure_must_be_recorded_as_comp_on_the_whole_summary():
    driver = dict(age=30, occupation="nurse", postcode="M1", claim_history=0, driving_history_points=0,
                  annual_mileage=8000, income="medium", car_usage="commute")
    vehicle = dict(year=2020, engine_size=1.4, insurance_grade=12)
    with pytest.raises(ValidationError, match="unsure"):
        IntakeSummary(driver=driver, vehicle=vehicle,
                      cover=dict(policy_type="TPO", policy_type_source="default_unsure"))


def test_intake_summary_needs_all_three_parts():
    driver = dict(age=30, occupation="nurse", postcode="M1", claim_history=0, driving_history_points=0,
                  annual_mileage=8000, income="medium", car_usage="commute")
    vehicle = dict(year=2020, engine_size=1.4, insurance_grade=12)
    cover = dict(policy_type="COMP", policy_type_source="user")
    assert IntakeSummary(driver=driver, vehicle=vehicle, cover=cover).cover.policy_type == "COMP"
    with pytest.raises(ValidationError):
        IntakeSummary(driver=driver, vehicle=vehicle)       # intake is incomplete without policy_type
