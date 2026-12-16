"""Per-field validation for intake, and the error kinds the intake tools report.

IntakeSummary is the single source of truth: the field list below is read from it,
and a field is validated by the same pydantic definition that the full record uses.

kind:
  missing            the customer hasn't told us yet (or was too vague): ask them
  format             the value was sent in a form we can't read: fix it and retry
  invalid            the customer's real answer is outside what we accept: never adjust it
  needs_confirmation a DVLA or document value the customer hasn't confirmed in the app
"""
from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError

from src.tools.schemas import BadFormat, IntakeSummary, NeedsClarification, Unsupported

SECTIONS = {name: f.annotation for name, f in IntakeSummary.model_fields.items()}
FIELD_SECTION = {field: section for section, model in SECTIONS.items() for field in model.model_fields}
REQUIRED_FIELDS = [
    field for model in SECTIONS.values()
    for field, info in model.model_fields.items() if info.is_required()
]

_RANGE_WORDS = {
    "greater_than_equal": ("at least", "ge"), "greater_than": ("more than", "gt"),
    "less_than_equal": ("at most", "le"), "less_than": ("less than", "lt"),
}
_TYPE_WORDS = {
    "int_parsing": "a whole number", "int_type": "a whole number", "int_from_float": "a whole number",
    "float_parsing": "a number", "float_type": "a number", "string_type": "text",
}


def _label(field: str) -> str:
    return field.replace("_", " ")


def _problem(field: str, err: Dict[str, Any]) -> Dict[str, str]:
    """One pydantic error -> {field, kind, reason}, without pydantic's wording."""
    kind_exc = (err.get("ctx") or {}).get("error")
    etype = err["type"]
    label = _label(field)
    if isinstance(kind_exc, NeedsClarification):
        return {"field": field, "kind": "missing", "reason": str(kind_exc)}
    if isinstance(kind_exc, Unsupported):
        return {"field": field, "kind": "invalid", "reason": str(kind_exc)}
    if isinstance(kind_exc, BadFormat):
        return {"field": field, "kind": "format", "reason": str(kind_exc)}
    if etype == "missing":
        return {"field": field, "kind": "missing", "reason": f"{label} has not been given yet"}
    if etype in _RANGE_WORDS:
        word, key = _RANGE_WORDS[etype]
        return {"field": field, "kind": "invalid", "reason": f"{label} must be {word} {err['ctx'][key]}"}
    if etype == "value_error":          # our own validators' messages (e.g. year in the future)
        return {"field": field, "kind": "invalid", "reason": str(kind_exc)}
    if etype == "literal_error":
        return {"field": field, "kind": "format", "reason": f"{label} must be one of {err['ctx']['expected']}"}
    if etype in _TYPE_WORDS:
        return {"field": field, "kind": "format", "reason": f"{label} must be {_TYPE_WORDS[etype]}"}
    return {"field": field, "kind": "format", "reason": f"{label} is not in a form we can read"}


def validate_field(field: str, value: Any) -> Tuple[Any, Optional[Dict[str, str]]]:
    """Validate (and normalise) one field on its own. Returns (value, None) or (None, problem)."""
    section = FIELD_SECTION.get(field)
    if section is None:
        return None, {"field": str(field), "kind": "format",
                      "reason": f"unknown field; valid fields are {sorted(FIELD_SECTION)}"}
    model = SECTIONS[section]
    try:
        out = model.__pydantic_validator__.validate_assignment(model.model_construct(), field, value)
    except ValidationError as e:
        return None, _problem(field, e.errors()[0])
    return getattr(out, field), None


def validate_summary(fields: Dict[str, Any]) -> Tuple[Optional[IntakeSummary], List[str], List[Dict[str, str]]]:
    """Validate the whole record, cross-field rules included. Returns (summary, missing, invalid)."""
    data = {
        section: {f: fields[f] for f in model.model_fields if f in fields}
        for section, model in SECTIONS.items()
    }
    try:
        return IntakeSummary(**data), [], []
    except ValidationError as e:
        missing: List[str] = []
        invalid: List[Dict[str, str]] = []
        for err in e.errors():
            loc = err["loc"]
            field = str(loc[-1]) if len(loc) >= 2 else "policy_type"     # model-level rule
            problem = _problem(field, err)
            if problem["kind"] == "missing":
                if field not in missing:
                    missing.append(field)
            else:
                invalid.append(problem)
        return None, missing, invalid
