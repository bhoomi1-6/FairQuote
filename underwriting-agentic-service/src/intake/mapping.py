"""Turn DVLA and document-extraction output into candidate intake fields.

Pure functions, no network. They only return a field when the source states it
unambiguously; anything unclear is skipped, never guessed. Every value they return
is still validated and stays pending until the customer confirms it.
"""
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional

_POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", re.I)
_NUMERIC_DATE = re.compile(r"\b(\d{1,2})[./\- ](\d{1,2})[./\- ](\d{4})\b")
_NAMED_DATE = re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})\b")
_CC = re.compile(r"\b(\d{3,5})\s*(?:cc)?\b", re.I)
_NUMBERED = re.compile(r"^(\d)\s*[.)]\s*(.+)$")      # UK photocard licence: "3. 03.07.1985", "8. address"


def dvla_to_fields(body: Dict[str, Any]) -> Dict[str, Any]:
    """The Lambda's vehicle record -> vehicle intake fields."""
    out: Dict[str, Any] = {}
    for src, field in (("year", "year"), ("insuranceGrade", "insurance_grade"),
                       ("engineSize", "engine_size"), ("engine_size", "engine_size")):
        if body.get(src) is not None:
            out[field] = body[src]
    # The real DVLA record gives cubic centimetres. Only converted when it is there: a record without an
    # engine size leaves engine_size missing, to be asked for. It is never defaulted.
    capacity = body.get("engineCapacity")
    if isinstance(capacity, (int, float)) and not isinstance(capacity, bool) and capacity >= 100:
        out.setdefault("engine_size", round(capacity / 1000, 1))
    return out


def _pairs(markdown: str) -> List[tuple]:
    """(label, value) from 'Label: value' lines and '| Label | value |' table rows."""
    pairs = []
    for line in markdown.splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" in line:
            cells = [c.strip(" *_#") for c in line.strip("|").split("|")]
            if len(cells) >= 2 and not set(cells[0]) <= set("-: "):
                pairs.append((cells[0].lower(), " ".join(cells[1:])))
        elif ":" in line:
            label, _, value = line.partition(":")
            pairs.append((label.strip(" *_#").lower(), value.strip(" *_")))
        elif _NUMBERED.match(line):
            n, value = _NUMBERED.match(line).groups()
            pairs.append((f"licence field {n}", value.strip(" *_")))
    return pairs


def _dates(text: str) -> List[date]:
    found = []
    for d, m, y in _NUMERIC_DATE.findall(text):
        try:
            found.append(date(int(y), int(m), int(d)))
        except ValueError:
            pass
    for d, mon, y in _NAMED_DATE.findall(text):
        for fmt in ("%d %B %Y", "%d %b %Y"):
            try:
                found.append(datetime.strptime(f"{d} {mon} {y}", fmt).date())
                break
            except ValueError:
                pass
    return found


def _only(values: list) -> Optional[Any]:
    """The value if every candidate agrees; None if there is none or they conflict."""
    distinct = set(values)
    return next(iter(distinct)) if len(distinct) == 1 else None


def document_to_fields(extracted: Dict[str, Any], today: Optional[date] = None) -> Dict[str, Any]:
    """Licence / V5C text -> age, postcode, year, engine_size, where each is unambiguous."""
    markdown = extracted.get("markdown") if isinstance(extracted, dict) else None
    if not isinstance(markdown, str):
        return {}
    today = today or date.today()
    pairs = _pairs(markdown)
    licence = "driving licence" in markdown.lower()     # numbered fields only mean something on a licence

    ages, years, engines, postcodes = [], [], [], []
    for label, value in pairs:
        if label in ("date of birth", "dob", "birth date") or (licence and label == "licence field 3"):
            for d in _dates(value):
                if d < today:
                    ages.append(today.year - d.year - ((today.month, today.day) < (d.month, d.day)))
        elif label in ("date of first registration", "date of manufacture"):
            years += [d.year for d in _dates(value)]
        elif label == "year of manufacture":
            years += [int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", value)]
        elif "cylinder capacity" in label or "engine capacity" in label or label == "engine size":
            for cc in _CC.findall(value):
                engines.append(round(int(cc) / 1000, 1))
        if "address" in label or label == "postcode" or (licence and label == "licence field 8"):
            postcodes += [f"{a.upper()} {b.upper()}" for a, b in _POSTCODE.findall(value)]

    out: Dict[str, Any] = {}
    for field, values in (("age", ages), ("year", years), ("engine_size", engines), ("postcode", postcodes)):
        value = _only(values)
        if value is not None:
            out[field] = value
    return out
