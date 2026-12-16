import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from datetime import date

PolicyType = Literal["TPO", "TPFT", "COMP"]
PolicyTypeSource = Literal["user", "default_unsure"]


class BadFormat(ValueError):
    """The value was sent in a form we can't read; the model can fix it and retry."""


class NeedsClarification(ValueError):
    """The customer's answer is too vague to classify; the customer has to be asked."""


class Unsupported(ValueError):
    """The answer is valid but outside what FairQuote offers; do not adjust it."""


def _key(value: str) -> str:
    """Lower-case, '&' -> 'and', punctuation -> space, so 'Third Party, Fire & Theft' is one key."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", value.lower().replace("&", " and ")).split())


_POLICY_TYPE_ALIASES = {
    "COMP": {"comprehensive", "comp", "fully comp", "fully comprehensive"},
    "TPFT": {"third party fire and theft", "third party fire theft", "tpft", "tpf and t"},
    "TPO": {"third party only", "third party", "tpo"},
}


def normalise_policy_type(value: str) -> str:
    """The only place that maps what a customer says to TPO / TPFT / COMP."""
    if isinstance(value, str):
        k = _key(value)
        for code, aliases in _POLICY_TYPE_ALIASES.items():
            if k in aliases:
                return code
    raise BadFormat(
        f"policy_type must be one of {sorted(_POLICY_TYPE_ALIASES)} "
        f"(or a synonym such as 'fully comp' or 'third party only'), got {value!r}"
    )


# ---- postcode vs vehicle registration
_POSTCODE_FULL = re.compile(r"^([A-Z]{1,2}\d[A-Z\d]?)\s?(\d[A-Z]{2})$")
_POSTCODE_OUTWARD = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]?$")
# current (AB12 CDE), prefix (A123 BCD) and suffix (ABC 123 D) registration formats
_REGISTRATION = re.compile(r"^(?:[A-Z]{2}\d{2}[A-Z]{3}|[A-Z]\d{1,3}[A-Z]{3}|[A-Z]{3}\d{1,3}[A-Z])$")


def looks_like_registration(value: str) -> bool:
    return isinstance(value, str) and bool(_REGISTRATION.match(value.upper().replace(" ", "")))


def normalise_postcode(value: str) -> str:
    """A UK postcode (full, or just the outward part like 'M12'), upper-cased with one space.

    A vehicle registration is refused with a pointer to the DVLA lookup, so it can't be stored as a postcode.
    """
    if not isinstance(value, str):
        raise BadFormat(f"postcode must be text, got {value!r}")
    text = " ".join(value.upper().split())
    compact = text.replace(" ", "")
    full = _POSTCODE_FULL.match(compact)
    if full:
        return f"{full.group(1)} {full.group(2)}"
    if _POSTCODE_OUTWARD.match(compact):
        return compact
    if looks_like_registration(text):
        raise BadFormat(
            f"{value!r} looks like a vehicle registration number, not a postcode. Look the vehicle up "
            "with dvla_lookup, and ask the customer for their postcode separately"
        )
    raise BadFormat(f"postcode must be a UK postcode such as 'RG1 2AB' (or just 'RG1'), got {value!r}")


# ---- income
INCOME_LOW_MAX = 25_000        # the bands in the income question: under 25,000 / 25,000-60,000 / over 60,000
INCOME_MEDIUM_MAX = 60_000
_NO_INCOME_PHRASES = ("no income", "no earnings", "dont earn", "don t earn", "do not earn", "not earn",
                      "dont work", "don t work", "unemployed", "student", "zero income")


def _income_band(amount: float) -> str:
    return "low" if amount < INCOME_LOW_MAX else "medium" if amount <= INCOME_MEDIUM_MAX else "high"


def normalise_income(value) -> str:
    """low / medium / high from the band word, an amount, or 'no income' style wording.

    Nobody is priced as having 'a nominal income': a student or someone who doesn't earn yet is the low band.
    """
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise BadFormat(f"income must be low, medium or high (or an amount), got {value!r}")
    if isinstance(value, (int, float)):
        return _income_band(value)
    key = _key(value)
    if key in ("low", "medium", "high"):
        return key
    if any(phrase in key for phrase in _NO_INCOME_PHRASES):
        return "low"
    cleaned = re.sub(r"(?<=\d),(?=\d)", "", value.lower())
    amounts = [float(n) * (1000 if k else 1) for n, k in re.findall(r"(\d+(?:\.\d+)?)\s*(k)?\b", cleaned)]
    if amounts:
        under = any(w in key for w in ("under", "below", "less than", "up to"))
        over = any(w in key for w in ("over", "above", "more than", "at least"))
        bands = {_income_band(a - 1 if under else a + 1 if over else a) for a in amounts}
        if len(bands) == 1:
            return bands.pop()
    raise BadFormat(f"income must be low, medium or high (under £25,000, £25,000-£60,000, over £60,000), got {value!r}")


_CAR_USAGE_ALIASES = {
    "social": {"social", "sdp", "pleasure", "social domestic pleasure", "social domestic and pleasure"},
    "commute": {"commute", "commuting", "sdp c", "sdpc", "sdp and c",
                "social domestic pleasure and commuting"},
    "commercial": {"commercial", "business", "business use"},
}

# Hire-and-reward work is outside the three classes (see commuting-vs-social-use.md).
_HIRE_AND_REWARD = ("taxi", "courier", "uber", "bolt", "ride share", "rideshare",
                    "food delivery", "delivery app", "deliveroo", "just eat", "hire and reward")

_USAGE_QUESTIONS = (
    "Ask: 'Apart from getting to and from work, do you ever drive for your job, like visiting "
    "clients, travelling between sites, or making deliveries?' (yes: commercial). If no: 'Do you "
    "drive to a regular place of work, or to a station on the way to work?' (yes: commute). "
    "Otherwise: social."
)


def normalise_car_usage(value: str) -> str:
    """Maps a customer's wording to social / commute / commercial. 'mixed' and 'work' are
    ambiguous (the customer gets the highest class that applies), so they ask a question instead."""
    if isinstance(value, str):
        k = _key(value)
        for code, aliases in _CAR_USAGE_ALIASES.items():
            if k in aliases:
                return code
        if any(term in k for term in _HIRE_AND_REWARD):
            raise Unsupported(
                "hire-and-reward driving (taxi, courier, ride-share, delivery apps) needs a specialist "
                "policy that FairQuote does not offer; do not map it to a usage class"
            )
    if not isinstance(value, str):
        raise BadFormat(f"car_usage must be text, got {value!r}")
    raise NeedsClarification(
        f"car_usage must be one of ['social', 'commute', 'commercial'] (SDP, SDP+C or Business Use), "
        f"got {value!r}. Do not guess. {_USAGE_QUESTIONS}"
    )

class DriverInput(BaseModel):
    model_config = ConfigDict(extra="forbid")       # unknown keys like "claims" raise an error

    age: int = Field(ge=18, le=100)
    occupation: str
    postcode: str
    claim_history: int = Field(ge=0)                # no default, so it's required
    driving_history_points: int = Field(ge=0, le=12)
    annual_mileage: int = Field(ge=0)
    income: Literal["low", "medium", "high"]        # "£35,000" is rejected
    car_usage: Literal["commute", "commercial", "social"]
    security: dict[str, bool] = {}                  # the only optional field

    @field_validator("car_usage", mode="before")
    @classmethod
    def _normalise_usage(cls, v):
        return normalise_car_usage(v)

    @field_validator("postcode", mode="before")
    @classmethod
    def _normalise_postcode(cls, v):
        return normalise_postcode(v)

    @field_validator("income", mode="before")
    @classmethod
    def _normalise_income(cls, v):
        return normalise_income(v)


class VehicleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    year: int = Field(ge=1980)
    engine_size: float = Field(gt=0, le=10)
    insurance_grade: float = Field(ge=1, le=50)

    @field_validator("year")
    @classmethod
    def not_in_future(cls, v):
        if v > date.today().year + 1:
            raise ValueError("year cannot be in the future")
        return v


class CoverInput(BaseModel):
    """The customer's level-of-cover choice. A product choice, not a risk attribute, so it is
    kept off DriverInput: the risk engine's contract is unchanged and it never sees it."""
    model_config = ConfigDict(extra="forbid")

    policy_type: PolicyType                         # no default: intake must set it
    policy_type_source: PolicyTypeSource            # "default_unsure" means quote all three levels

    @field_validator("policy_type", mode="before")
    @classmethod
    def _normalise_policy_type(cls, v):
        return normalise_policy_type(v)


class IntakeSummary(BaseModel):
    """What intake hands to pricing and policy. Complete only when all three parts validate."""
    model_config = ConfigDict(extra="forbid")

    driver: DriverInput
    vehicle: VehicleInput
    cover: CoverInput

    # Cross-field rules live here, not on the sub-models, so a single field can be
    # validated on its own while intake is still being filled in.
    @model_validator(mode="after")
    def _unsure_means_comprehensive(self):
        if self.cover.policy_type_source == "default_unsure" and self.cover.policy_type != "COMP":
            raise ValueError("a customer who is unsure is recorded as COMP so all three levels are quoted")
        return self
