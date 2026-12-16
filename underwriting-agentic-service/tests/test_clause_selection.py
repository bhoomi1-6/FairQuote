"""Which policy sections apply to which customer, and how retrieval uses that."""
import pytest

from src.tools.clause_selection import select_sections
from src.tools.rag_policy_generation import fetch_relevant_clauses


def refs(*args, **kw):
    return [s["section"] for s in select_sections(*args, **kw)]


def test_adult_comprehensive_social_driver():
    assert refs("COMP", 35, "social") == ["COMP-01", "USE-DEF-01", "GEN-EXCL-01", "CLAIMS-01"]


def test_tpft_gets_its_own_cover_section():
    assert refs("TPFT", 35, "commute")[0] == "TPFT-01"


def test_tpo_gets_its_own_cover_section():
    assert refs("TPO", 35, "social") == ["TPO-01", "USE-DEF-01", "GEN-EXCL-01", "CLAIMS-01"]


def test_synonyms_are_accepted():
    assert refs("fully comp", 35, "social")[0] == "COMP-01"
    assert refs("Third Party, Fire & Theft", 35, "social")[0] == "TPFT-01"


@pytest.mark.parametrize("age,expected", [(24, True), (25, False), (18, True)])
def test_young_driver_section_stops_after_24(age, expected):
    assert ("DRIVER-COND-01" in refs("COMP", age, "social")) is expected


def test_high_performance_engine_is_added_to_the_young_driver_query():
    big = next(s for s in select_sections("COMP", 20, "social", 2.5) if s["section"] == "DRIVER-COND-01")
    small = next(s for s in select_sections("COMP", 20, "social", 1.2) if s["section"] == "DRIVER-COND-01")
    assert "2.0 litres" in big["query"] and "2.0 litres" not in small["query"]


def test_usage_changes_the_query():
    q = lambda u: next(s for s in select_sections("COMP", 35, u) if s["section"] == "USE-DEF-01")["query"]
    assert "commuting" in q("commute") and "business" in q("commercial")


def test_unknown_policy_type_is_rejected():
    with pytest.raises(ValueError, match="policy_type"):
        select_sections("FULL", 35, "social")


class FakeKB:
    """Returns chunks from several documents for every query, like a real shared knowledge base."""
    def __init__(self):
        self.queries = []

    def retrieve(self, knowledgeBaseId, retrievalQuery, retrievalConfiguration):
        self.queries.append(retrievalQuery["text"])
        docs = ["general-exclusions", "comprehensive-cover-terms", "commuting-vs-social-use",
                "claims-procedure-and-excess", "young-new-driver-overseas-licence"]
        return {"retrievalResults": [
            {"content": {"text": f"{d} chunk {i}"}, "location": {"s3Location": {"uri": f"s3://kb/{d}.md"}}}
            for d in docs for i in range(4)
        ]}


def test_retrieval_keeps_only_each_sections_own_document():
    kb = FakeKB()
    out = fetch_relevant_clauses("COMP", 35, "social", client=kb)
    by = {o["section"]: o["clauses"] for o in out}
    assert by["COMP-01"] == [f"comprehensive-cover-terms chunk {i}" for i in range(3)]   # capped at 3
    assert all("general-exclusions" in c for c in by["GEN-EXCL-01"])
    assert len(kb.queries) == 4          # one search per applicable section, none for the young-driver rules


def test_young_driver_gets_their_clauses_older_driver_does_not():
    young = {o["section"] for o in fetch_relevant_clauses("COMP", 20, "social", client=FakeKB())}
    adult = {o["section"] for o in fetch_relevant_clauses("COMP", 40, "social", client=FakeKB())}
    assert "DRIVER-COND-01" in young and "DRIVER-COND-01" not in adult
