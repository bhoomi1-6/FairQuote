# clause_selection.py
#
# Decides which policy sections apply to a customer. Plain code, no AWS, so it
# can be tested. The section/document names match policy-documents/.
#
# Adding or changing a document in policy-documents/ does not update the Bedrock
# knowledge base by itself: upload the file to the knowledge base's S3 bucket and
# run a data-source sync (console, or `aws bedrock-agent start-ingestion-job`).
# third-party-only-terms.md (TPO-01) needs that step before retrieval can return it.

from typing import Any, Dict, List, Optional

from .schemas import normalise_policy_type

# DRIVER-COND-01 defines young drivers as 17-24 and restricts engines over 2.0 litres.
YOUNG_DRIVER_MAX_AGE = 24
HIGH_PERFORMANCE_ENGINE = 2.0

_COVER_SECTIONS = {
    "TPO": ("TPO-01", "third-party-only-terms", "Third Party Only"),
    "COMP": ("COMP-01", "comprehensive-cover-terms", "Comprehensive"),
    "TPFT": ("TPFT-01", "third-party-fire-theft-terms", "Third Party, Fire and Theft"),
}

_USAGE_WORDS = {
    "social": "social, domestic and pleasure",
    "commute": "commuting",
    "commercial": "business or commercial",
}


def select_sections(
    policy_type: str, age: int, car_usage: str, engine_size: Optional[float] = None
) -> List[Dict[str, Any]]:
    """Return the sections that apply to this customer, each with a retrieval query and a reason."""
    ptype = normalise_policy_type(policy_type)

    ref, doc, name = _COVER_SECTIONS[ptype]
    sections: List[Dict[str, Any]] = [{
        "section": ref, "document": doc,
        "query": f"What is covered and not covered under {name} cover",
        "reason": f"customer chose {ptype}",
    }]

    usage = (car_usage or "").lower()
    sections.append({
        "section": "USE-DEF-01", "document": "commuting-vs-social-use",
        "query": f"{_USAGE_WORDS.get(usage, usage)} use: what is covered and what is not",
        "reason": f"declared usage is {usage or 'unknown'}",
    })

    if age <= YOUNG_DRIVER_MAX_AGE:
        query = "young driver conditions: higher excess and telematics"
        reason = f"driver is {age}"
        if engine_size is not None and engine_size > HIGH_PERFORMANCE_ENGINE:
            query += ", high-performance vehicles and engines over 2.0 litres"
            reason += f" with a {engine_size}L engine"
        sections.append({
            "section": "DRIVER-COND-01", "document": "young-new-driver-overseas-licence",
            "query": query, "reason": reason,
        })

    sections.append({
        "section": "GEN-EXCL-01", "document": "general-exclusions",
        "query": "general exclusions that apply regardless of cover level",
        "reason": "applies to every policy",
    })
    sections.append({
        "section": "CLAIMS-01", "document": "claims-procedure-and-excess",
        "query": "how to report a claim and excess rules",
        "reason": "applies to every policy",
    })
    return sections
