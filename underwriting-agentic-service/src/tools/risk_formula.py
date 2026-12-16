# risk_formula.py

from typing import Dict, Any, Optional
from dataclasses import dataclass
from datetime import date
from .schemas import DriverInput, VehicleInput


# ============================
# 1. RISK WEIGHTS
# ============================

@dataclass
class RiskWeights:
    age: float = 1.0
    occupation: float = 1.0
    postcode: float = 1.0
    claims: float = 1.5
    points: float = 1.5
    mileage: float = 0.6
    income: float = 0.4
    usage: float = 0.4

    def as_dict(self):
        return {
            "age": self.age,
            "occupation": self.occupation,
            "postcode": self.postcode,
            "claims": self.claims,
            "points": self.points,
            "mileage": self.mileage,
            "income": self.income,
            "usage": self.usage,
        }


# ============================
# 2. FACTOR FUNCTIONS
# ============================

def _age_factor(age: int) -> float:
    if age < 21: return 1.0
    if 21 <= age <= 24: return 0.75
    if 25 <= age <= 55: return 0.15
    if 56 <= age <= 70: return 0.35
    return 0.60

# Occupation and postcode are free text, so "not one of the listed groups" is a real category with its
# own rate, not missing data (a missing value is rejected by the schema before this is reached).
def _occupation_factor(job: str) -> float:
    j = (job or "").lower()
    high = ["delivery", "taxi", "driver", "construction", "bartend"]
    med = ["nurse", "teacher", "customer service", "warehouse"]
    low = ["software", "engineer", "accountant", "it manager"]

    if any(h in j for h in high): return 0.9
    if any(m in j for m in med): return 0.4
    if any(l in j for l in low): return 0.1
    return 0.35

def _postcode_factor(pc: str) -> float:
    p = (pc or "").upper()
    if p.startswith(("M", "B")): return 0.9
    if p.startswith("S"): return 0.6
    if p.startswith(("RG", "GU", "AL")): return 0.15
    return 0.4

def _claims_factor(c: int) -> float:
    if c == 0: return 0.0
    if c == 1: return 0.35
    if c == 2: return 0.6
    return 0.85

def _points_factor(p: int) -> float:
    if p == 0: return 0.0
    if 1 <= p <= 3: return 0.3
    if 4 <= p <= 6: return 0.6
    return 0.95

def _mileage_factor(m: int) -> float:
    if m < 8000: return 0.05
    if m <= 15000: return 0.15
    return 0.35

# income and usage are closed sets (the schema rejects anything else), so an unknown value here is a
# bug upstream: raise instead of quietly pricing it as an average customer.
_INCOME_FACTORS = {"low": 0.25, "medium": 0.10, "high": 0.0}
_USAGE_FACTORS = {"commercial": 0.4, "commute": 0.15, "social": 0.05}


def _income_factor(inc: str) -> float:
    try:
        return _INCOME_FACTORS[inc]
    except (KeyError, TypeError):
        raise ValueError(f"income must be one of {sorted(_INCOME_FACTORS)}, got {inc!r}")

def _usage_factor(u: str) -> float:
    try:
        return _USAGE_FACTORS[u]
    except (KeyError, TypeError):
        raise ValueError(f"car_usage must be one of {sorted(_USAGE_FACTORS)}, got {u!r}")


# ============================
# 3. VEHICLE BASE PREMIUM
# ============================

def compute_base_premium(vehicle: Dict[str, Any], current_year: Optional[int] = None) -> float:
    v = VehicleInput.model_validate(vehicle)
    grade = float(v.insurance_grade)
    year = int(v.year)
    engine = float(v.engine_size)

    base = 300.0

    base += grade * 12

    if engine < 1.2: base += 20
    elif engine < 1.6: base += 40
    elif engine < 2.0: base += 70
    else: base += 120

    this_year = current_year or date.today().year   # updates itself every January

    age = this_year - year
    if age > 12: base += 40
    elif age < 3: base += 30

    return round(base, 2)


# ============================
# 4. RISK ENGINE
# ============================

def compute_rule_based_risk(user: Dict[str, Any], vehicle: Dict[str, Any], weights: Optional[Dict[str, float]] = None):
    u = DriverInput.model_validate(user)
    VehicleInput.model_validate(vehicle)   # validated, but the grade is priced in the base premium only
    default = RiskWeights().as_dict()

    if weights:
        unknown = set(weights) - set(default)
        if unknown:
            raise ValueError(f"Unknown weight keys: {sorted(unknown)}")
        negative = sorted(k for k, v in weights.items() if v < 0)
        if negative:
            raise ValueError(f"Weights must be non-negative: {negative}")

    w = {**default, **(weights or {})}
    if sum(w.values()) <= 0:
        raise ValueError("Weights must sum to a positive number")

    factors = {
        "age": _age_factor(u.age),
        "occupation": _occupation_factor(u.occupation),
        "postcode": _postcode_factor(u.postcode),
        "claims": _claims_factor(u.claim_history),
        "points": _points_factor(u.driving_history_points),
        "mileage": _mileage_factor(u.annual_mileage),
        "income": _income_factor(u.income),
        "usage": _usage_factor(u.car_usage),
    }

    breakdown = {}
    raw_score = 0.0
    total_weight = sum(w.values())

    for k, val in factors.items():
        contrib = w[k] * val
        raw_score += contrib
        breakdown[k] = {
            "value": round(val, 4),
            "weight": round(w[k], 4),
            "contrib": round(contrib, 6)
        }

    normalized = raw_score / total_weight
    risk_score = max(0.0, min(1.0, normalized))

    return {
        "risk_score": round(risk_score, 4),
        "raw_score": round(raw_score, 6),
        "normalized_score": round(normalized, 6),
        "breakdown": breakdown,
        "weights": w,
    }


# ============================
# 5. RISK ENGINE + BASE PREMIUM
# ============================

def compute_rule_based_risk_with_base(
    user: Dict[str, Any], vehicle: Dict[str, Any], current_year: Optional[int] = None
):
    risk = compute_rule_based_risk(user, vehicle)
    base = compute_base_premium(vehicle, current_year)

    risk["base_premium"] = base
    return risk
