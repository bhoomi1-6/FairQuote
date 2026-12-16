"""Baseline tests for the deterministic pricing engine (no LLM involved).

Expected numbers were worked out by hand from the formulas in
src/tools/risk_formula.py and src/tools/premium_calculator.py, not copied
from the code's output. If a test is later added for a KNOWN BUG, mark it
xfail(strict=True): when the bug is fixed the test starts passing, strict mode
fails the run, and you remove the marker.
"""
from pydantic import ValidationError

import pytest

from src.tools.premium_calculator import compute_premium
from src.tools.risk_formula import (
    RiskWeights,
    compute_base_premium,
    compute_rule_based_risk,
    compute_rule_based_risk_with_base,
)

# Vehicle-age surcharges depend on the calendar year, so pin it for stable tests.
YEAR = 2026


@pytest.fixture
def low_risk_user():
    return {
        "age": 30, "occupation": "software engineer", "postcode": "RG1",
        "claim_history": 0, "driving_history_points": 0, "annual_mileage": 6000,
        "income": "high", "car_usage": "social",
    }


@pytest.fixture
def low_risk_vehicle():
    return {"insurance_grade": 12, "year": 2020, "engine_size": 1.4}


def test_weights_sum_is_7_4():
    # 1+1+1 (age, occupation, postcode) + 1.5+1.5 (claims, points)
    # + 0.6 (mileage) + 0.4 + 0.4 (income, usage) = 7.4. The risk score is normalised by this.
    # Vehicle grade is not a risk factor: it is priced once, in the base premium.
    assert sum(RiskWeights().as_dict().values()) == pytest.approx(7.4)


def test_low_risk_worked_example():
    user = {
        "age": 30, "occupation": "software engineer", "postcode": "RG1",
        "claim_history": 0, "driving_history_points": 0, "annual_mileage": 6000,
        "income": "high", "car_usage": "social",
    }
    vehicle = {"insurance_grade": 12, "year": 2020, "engine_size": 1.4}

    risk = compute_rule_based_risk_with_base(user, vehicle, current_year=YEAR)
    # raw = .15 + .10 + .15 + 0 + 0 + .6*.05 + 0 + .4*.05 = 0.45
    # 0.45 / 7.4 = 0.0608
    assert risk["risk_score"] == pytest.approx(0.0608, abs=1e-4)
    # base = 300 + 12*12 + 40 (engine 1.4L) + 0 (vehicle age 5) = 484
    assert risk["base_premium"] == pytest.approx(484.0)

    premium = compute_premium(risk["risk_score"], risk["base_premium"], user, vehicle, "TPO")
    # TPO is 1.00, so only the risk multiplier applies: 1 + 0.0608*1.5 = 1.0912
    # 484 * 1.0912 = 528.14
    assert premium["final_premium"] == pytest.approx(528.14, abs=0.01)


def test_high_risk_worked_example_with_security_discount():
    user = {
        "age": 19, "occupation": "Delivery Driver", "postcode": "M12",
        "claim_history": 1, "driving_history_points": 3, "annual_mileage": 16000,
        "income": "low", "car_usage": "commercial",
        "security": {"immobiliser": True},
    }
    vehicle = {"insurance_grade": 28, "year": 2018, "engine_size": 1.6}

    risk = compute_rule_based_risk_with_base(user, vehicle, current_year=YEAR)
    # raw = 1.0 + .9 + .9 + 1.5*.35 + 1.5*.3 + .6*.35 + .4*.25 + .4*.4 = 4.245
    # 4.245 / 7.4 = 0.5736
    assert risk["risk_score"] == pytest.approx(0.5736, abs=1e-4)
    # base = 300 + 28*12 + 70 (engine 1.6 to <2.0) + 0 = 706
    assert risk["base_premium"] == pytest.approx(706.0)

    premium = compute_premium(risk["risk_score"], risk["base_premium"], user, vehicle, "COMP")
    # 706 * (1 + 0.5736*1.5 = 1.8604) * 1.60 (COMP) = 2101.51
    assert premium["premium_before_security"] == pytest.approx(2101.51, abs=0.01)
    # immobiliser = 3% discount -> 2038.46
    assert premium["final_premium"] == pytest.approx(2038.46, abs=0.01)


def test_all_security_features_add_up_to_33_percent():
    # NOTE: premium_calculator caps the discount at 40%, but the discount table
    # can only ever add up to 0.05 + 0.03 + 0.05 + 0.20 = 0.33, so the cap is
    # currently unreachable (dead code). Worth knowing if asked about it.
    user = {"security": {"alarm_cat1": True, "immobiliser": True, "tracker": True,
                         "telematics": True}}
    out = compute_premium(0.0, 1000.0, user, {"insurance_grade": 15}, "TPO")
    assert out["security_discount_rate"] == pytest.approx(0.33)


def test_risk_score_stays_between_0_and_1_for_worst_case():
    worst = {
        "age": 18, "occupation": "taxi", "postcode": "M1", "claim_history": 9,
        "driving_history_points": 12, "annual_mileage": 50000, "income": "low",
        "car_usage": "commercial",
    }
    vehicle = {"insurance_grade": 50, "year": 2010, "engine_size": 3.0}
    score = compute_rule_based_risk(worst, vehicle)["risk_score"]
    assert 0.0 <= score <= 1.0


def test_surcharge_starts_at_age_13_not_12():
    v1 = {"insurance_grade": 15, "year": 2014, "engine_size": 1.4}
    v2 = {"insurance_grade": 15, "year": 2013, "engine_size": 1.4}
    age_12 = compute_base_premium(v1, current_year=YEAR)   # age 12, no surcharge
    age_13 = compute_base_premium(v2, current_year=YEAR)   # age 13, +40
    assert age_13 - age_12 == 40


def test_misnamed_field_is_rejected(low_risk_user, low_risk_vehicle):
    bad = {k: v for k, v in low_risk_user.items() if k != "claim_history"}
    bad["claims_history"] = 3          # typo'd name
    with pytest.raises(ValidationError) as exc:
        compute_rule_based_risk(bad, low_risk_vehicle)
    fields = {err["loc"][0] for err in exc.value.errors()}
    assert "claim_history" in fields    # reported as missing
    assert "claims_history" in fields   # reported as not allowed


def test_unknown_weight_key_is_rejected(low_risk_user, low_risk_vehicle):
    with pytest.raises(ValueError, match="mileges"):
        compute_rule_based_risk(low_risk_user, low_risk_vehicle, weights={"mileges": 2.0})


def test_negative_weight_is_rejected(low_risk_user, low_risk_vehicle):
    with pytest.raises(ValueError, match="non-negative"):
        compute_rule_based_risk(low_risk_user, low_risk_vehicle, weights={"age": -1.0})


def test_all_zero_weights_are_rejected(low_risk_user, low_risk_vehicle):
    zero = {k: 0.0 for k in RiskWeights().as_dict()}
    with pytest.raises(ValueError, match="positive"):
        compute_rule_based_risk(low_risk_user, low_risk_vehicle, weights=zero)


def test_insurance_grade_on_driver_is_rejected(low_risk_user, low_risk_vehicle):
    # The grade belongs to the vehicle only; sending it on the driver is an error.
    low_risk_user["insurance_grade"] = 12
    with pytest.raises(ValidationError) as exc:
        compute_rule_based_risk(low_risk_user, low_risk_vehicle)
    assert "insurance_grade" in {err["loc"][0] for err in exc.value.errors()}


def test_vehicle_grade_is_priced_once_in_the_base_premium(low_risk_user, low_risk_vehicle):
    low = {**low_risk_vehicle, "insurance_grade": 5}
    high = {**low_risk_vehicle, "insurance_grade": 45}
    # Not a risk factor: the score is identical whatever the grade...
    assert "vehicle_grade" not in compute_rule_based_risk(low_risk_user, low)["breakdown"]
    assert (compute_rule_based_risk(low_risk_user, low)["risk_score"]
            == compute_rule_based_risk(low_risk_user, high)["risk_score"])
    # ...and it moves the base premium by 12 per grade point.
    assert compute_base_premium(high, YEAR) - compute_base_premium(low, YEAR) == 40 * 12


@pytest.mark.parametrize("ptype,mult", [("TPO", 1.00), ("TPFT", 1.25), ("COMP", 1.60), ("comp", 1.60)])
def test_policy_multiplier_is_applied_in_code(ptype, mult):
    out = compute_premium(0.0, 1000.0, {}, {"insurance_grade": 15}, ptype)
    assert out["policy_multiplier"] == mult
    assert out["final_premium"] == pytest.approx(1000.0 * mult)


@pytest.mark.parametrize("bad", ["", None, "FULL", "gold cover"])
def test_unknown_policy_type_is_rejected(bad):
    with pytest.raises(ValueError, match="policy_type"):
        compute_premium(0.0, 1000.0, {}, {"insurance_grade": 15}, bad)


def test_mileage_and_usage_only_act_through_the_risk_score(low_risk_user, low_risk_vehicle):
    # No separate multipliers any more: with the same risk score the premium is identical.
    a = compute_premium(0.2, 500.0, {**low_risk_user, "annual_mileage": 1000, "car_usage": "social"}, low_risk_vehicle, "TPO")
    b = compute_premium(0.2, 500.0, {**low_risk_user, "annual_mileage": 30000, "car_usage": "commercial"}, low_risk_vehicle, "TPO")
    assert a["final_premium"] == b["final_premium"] == pytest.approx(650.0)
