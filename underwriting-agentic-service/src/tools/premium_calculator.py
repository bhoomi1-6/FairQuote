# premium_calculator.py

from typing import Dict, Any
from .schemas import normalise_policy_type


# ============================
# 1. POLICY TYPE
# ============================

# Each rating factor is priced once: vehicle grade in the base premium,
# mileage and usage in the risk score. Policy type is the only other multiplier.
POLICY_MULTIPLIERS = {"TPO": 1.00, "TPFT": 1.25, "COMP": 1.60}


# ============================
# 2. SECURITY DISCOUNTS
# ============================

SECURITY_DISCOUNTS = {
    "alarm_cat1": 0.05,
    "immobiliser": 0.03,
    "tracker": 0.05,
    "telematics": 0.20,
}

def apply_security_discounts(premium: float, security: Dict[str, bool]):
    total_discount = 0.0
    for feature, enabled in security.items():
        if enabled:
            total_discount += SECURITY_DISCOUNTS.get(feature, 0.0)

    total_discount = min(total_discount, 0.40)
    return premium * (1 - total_discount), total_discount


# ============================
# 3. FULL PREMIUM CALCULATOR
# ============================

def compute_premium(
    risk_score: float, base_premium: float, user: Dict[str, Any], vehicle: Dict[str, Any],
    policy_type: str,
) -> Dict[str, Any]:
    ptype = normalise_policy_type(policy_type)

    security = user.get("security", {})

    p_mult = POLICY_MULTIPLIERS[ptype]
    risk_mult = 1 + (risk_score * 1.5)

    before_sec = base_premium * risk_mult * p_mult
    after_sec, sec_discount = apply_security_discounts(before_sec, security)

    return {
        "base_premium": round(base_premium, 2),
        "risk_multiplier": round(risk_mult, 3),
        "policy_type": ptype,
        "policy_multiplier": round(p_mult, 3),
        "premium_before_security": round(before_sec, 2),
        "security_discount_rate": round(sec_discount, 3),
        "final_premium": round(after_sec, 2),
    }


# Order shown to a customer who is unsure: Comprehensive first.
COVER_LEVEL_ORDER = ("COMP", "TPFT", "TPO")


def compute_all_cover_levels(
    risk_score: float, base_premium: float, user: Dict[str, Any], vehicle: Dict[str, Any]
) -> Dict[str, Dict[str, Any]]:
    """The quote at every cover level from ONE risk score, so the risk engine runs once."""
    return {
        ptype: compute_premium(risk_score, base_premium, user, vehicle, ptype)
        for ptype in COVER_LEVEL_ORDER
    }
