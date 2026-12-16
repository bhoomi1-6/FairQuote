import os
import boto3
from strands import tool

@tool(name="rag_clause_retrieval")
def rag_clause_retrieval(query: str, policy_id: str = None) -> str:
    """
    Retrieves the most relevant policy clauses from the knowledge base using RAG.

    Core Feature:
        ✅ Pure RAG-based clause retrieval (no summarization, no rewriting)

    Args:
        query: Natural language query requesting a clause, rule, exclusion, or condition.
        policy_id: Optional filter to retrieve clauses belonging to a specific policy.

    Returns:
        A formatted string containing the top retrieved clauses.
    """

    region = os.environ.get("AWS_REGION", "us-east-1")
    kb_id = os.environ.get("KNOWLEDGE_BASE_ID")
    client = boto3.client("bedrock-agent-runtime", region_name=region)

    retrieval_config = {
        "managedSearchConfiguration": {
            "numberOfResults": 5
        }
    }

    # Add optional policy-level filter
    if policy_id:
        retrieval_config["managedSearchConfiguration"]["filter"] = {
            "equals": {"key": "policy_id", "value": policy_id}
        }

    try:
        response = client.retrieve(
            knowledgeBaseId=kb_id,
            retrievalQuery={"text": query},
            retrievalConfiguration=retrieval_config
        )

        results = []
        for r in response.get("retrievalResults", []):
            clause = r.get("content", {}).get("text", "")
            doc_id = r.get("document", {}).get("id", "UnknownDoc")
            score = r.get("score", None)

            if clause:
                results.append(
                    f"📄 **Document:** {doc_id}\n"
                    f"🔍 **Score:** {score}\n"
                    f"📝 **Clause:**\n{clause}"
                )

        return "\n\n---\n\n".join(results) if results else "No matching clauses found."

    except Exception as e:
        return f"Error during clause retrieval: {str(e)}"


# ============================
# Customer-specific retrieval
# ============================

from typing import Optional

from .clause_selection import select_sections

CLAUSES_PER_SECTION = 3
# Retrieval searches the whole knowledge base, so ask for more than we keep and
# then keep only the chunks that came from the section's own document.
FETCH_PER_SECTION = 15


def _source_of(result: dict) -> str:
    uri = (result.get("location", {}).get("s3Location", {}) or {}).get("uri", "")
    return uri or result.get("metadata", {}).get("x-amz-bedrock-kb-source-uri", "")


def fetch_relevant_clauses(
    policy_type: str, age: int, car_usage: str, engine_size: Optional[float] = None, client=None
) -> list:
    """The clauses that apply to this customer, grouped by section. `client` is for tests."""
    region = os.environ.get("AWS_REGION", "us-east-1")
    kb_id = os.environ.get("POLICY_KNOWLEDGE_BASE_ID") or os.environ.get("KNOWLEDGE_BASE_ID")
    client = client or boto3.client("bedrock-agent-runtime", region_name=region)

    out = []
    for sec in select_sections(policy_type, age, car_usage, engine_size):
        response = client.retrieve(
            knowledgeBaseId=kb_id,
            retrievalQuery={"text": sec["query"]},
            retrievalConfiguration={"managedSearchConfiguration": {"numberOfResults": FETCH_PER_SECTION}},
        )
        results = response.get("retrievalResults", [])
        # Only filter when sources are reported; otherwise keep the top results as they are.
        if any(_source_of(r) for r in results):
            results = [r for r in results if sec["document"] in _source_of(r)]
        clauses = [r["content"]["text"] for r in results[:CLAUSES_PER_SECTION] if r.get("content", {}).get("text")]
        out.append({"section": sec["section"], "reason": sec["reason"], "clauses": clauses})
    return out


def format_clauses(found: list) -> str:
    blocks = []
    for item in found:
        body = "\n\n".join(item["clauses"]) or "No relevant clauses found."
        blocks.append(f"## {item['section']} (applies because {item['reason']})\n{body}")
    return "\n\n---\n\n".join(blocks)
