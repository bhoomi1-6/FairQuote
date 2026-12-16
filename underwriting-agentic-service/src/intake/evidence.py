"""Checks that the words a customer is quoted as saying actually support the value being saved.

service.py already checks that the quoted words appear in something the customer typed. That alone
proved nothing about the value: a model could quote any real phrase next to an invented number. These
checks tie the two together for the fields where that matters.
"""
import re
from typing import Any, List, Optional

from src.tools.schemas import normalise_car_usage

NUMERIC_FIELDS = {"age", "annual_mileage", "engine_size", "year", "insurance_grade",
                  "claim_history", "driving_history_points"}
ZERO_OK_FIELDS = {"claim_history", "driving_history_points"}      # "no claims" / "none" mean 0

_ZERO_WORDS = re.compile(r"\b(no|none|nil|zero|nothing|never|clean|0)\b")
# A number is a standalone figure, optionally with a unit ("8k", "1800cc", "1.8 litre"). Digits that are part of
# a code (the 1 in "CV1 2JU", the 2 in "2JU") are not numbers.
_NUMBER = re.compile(r"(?<![a-z0-9.])(\d+(?:\.\d+)?)(?:\s*(k|cc|l|litres?|liters?|ltr)\b|(?![a-z0-9]))")

# Business use is driving DURING work. "to my job / to work / to the office" is commuting and is not here.
_BUSINESS = re.compile(
    r"\b(clients?|customers|sites?|deliver(?:y|ies|ing|ed)?|meetings?|business|work trips?)\b"
    r"|\bfor (?:my |our )?(?:job|work)\b|\bpart of (?:my |the )?(?:job|work)\b|\bduring work\b|\bon the job\b"
)


def _numbers(text: str) -> List[float]:
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text.lower())
    out = []
    for amount, unit in _NUMBER.findall(text):
        n = float(amount)
        out.append(n * 1000 if unit == "k" else n)
    return out


def _supports_number(field: str, value: float, quote: str) -> bool:
    quote = quote.lower()
    if value == 0 and field in ZERO_OK_FIELDS and _ZERO_WORDS.search(quote):
        return True
    for n in _numbers(quote):
        if field == "engine_size":
            # litres ("1.8L"), or cubic centimetres ("1800cc")
            if abs(n - value) < 0.051 or (n >= 100 and abs(n / 1000 - value) < 0.051):
                return True
        elif abs(n - value) < 0.001:
            return True
    return False


def check_support(field: str, value: Any, quote: str) -> Optional[str]:
    """None if the quote supports the value, otherwise why not (written for the agent)."""
    if field in NUMERIC_FIELDS:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None                                  # not a number: the schema reports that
        if not _supports_number(field, number, quote):
            return (f"the words you quoted don't contain {value!r} for {field.replace('_', ' ')}, so the "
                    "customer hasn't given you this value. Ask them; never fill it in yourself")
        return None

    if field == "car_usage":
        try:
            usage = normalise_car_usage(value)
        except ValueError:
            return None
        business = bool(_BUSINESS.search(quote.lower()))
        if usage == "commercial" and not business:
            return ("Business use means driving as part of the job (visiting clients, travelling between "
                    "sites, deliveries). Driving TO a job or workplace is commuting. Ask what they do, "
                    "or save commute if they only drive to work")
        if usage in ("commute", "social") and business:
            return ("the customer describes driving as part of their job, which is Business use. "
                    "Clarify with them before saving a lower class")
    return None
