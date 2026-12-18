"""Strands tools bound to one session's IntakeService."""
from strands import tool

from src.intake.service import IntakeService
from src.tools.dvla_lookup import lookup_vehicle


def build_intake_tools(svc: IntakeService) -> list:
    @tool(name="save_intake_fields")
    def save_intake_fields(fields: dict) -> dict:
        """
        Save details the customer has told you or confirmed IN THE CHAT. Each field is validated on
        its own. Use the exact field names from get_intake_status (e.g. claim_history, not claims).

        Every value must carry the customer's own words. The system checks that those words appear in
        what the customer actually typed; a value with no supporting words, or words the customer never
        said, is rejected as "missing". Never fill in a field the customer has not mentioned.

        Args:
            fields: Field name to {"value": ..., "customer_said": "<their exact words>"}, e.g.
                {"claim_history": {"value": 0, "customer_said": "no claims"}}.

        Returns:
            {"saved": [...], "invalid": [{field, value, kind, reason, action}], "missing": [...],
            "read_back": [...]}. Use the read_back lines, word for word, to tell the customer what you saved.
            kind "format": you sent it wrongly; fix it and call again without asking the customer.
            kind "missing": the customer's answer was too vague; ask them.
            kind "evidence_mismatch": your quoted words don't support the value; do not retry, ask them.
            kind "invalid": the customer's real answer is not acceptable; explain, never adjust it.
            kind "needs_confirmation": a DVLA/document value is pending; the customer confirms it in the app.
        """
        return svc.save_fields(fields)

    @tool(name="get_intake_status")
    def get_intake_status() -> dict:
        """
        What is saved, what is missing, and what still needs the customer's confirmation.
        Rely on this, not your memory of the conversation, to decide what to ask next.

        Returns:
            {"saved", "values", "already_saved", "provenance", "invalid", "missing", "groups",
            "ready_for_final_check", "complete"}, plus "opening" when nothing is saved yet.
            "groups" is everything still to ask, already grouped and ordered, with the exact wording of each
            question; "provenance" is the only thing that says where a value came from.
        """
        return svc.status()

    @tool(name="dvla_lookup")
    async def dvla_lookup(registration: str) -> dict:
        """
        Look up a vehicle by registration number (spaces removed). The details found are stored as
        PENDING: they only count once the customer confirms them in the app.

        Args:
            registration: The vehicle registration number.
        """
        result = await lookup_vehicle(registration)
        body = result.get("body") if isinstance(result, dict) else None
        if not isinstance(body, dict) or result.get("statusCode") not in (None, 200) or "error" in body:
            return {"found": False, "detail": body if body is not None else result}
        recorded = svc.record_dvla(body)
        return {
            "found": True,
            "vehicle": {k: body.get(k) for k in ("registration", "make", "model", "year")},
            **recorded,
            # newer than the status at the start of this turn: it now knows what the lookup did and didn't provide,
            # so the list you ask the customer for must be built from THIS, not from the earlier status
            "intake_status": svc.status(),
            "next_step": ("Show the customer these details and ask them to confirm them in the app, and in the same "
                          "message ask for everything in intake_status.groups, as written."),
        }

    return [save_intake_fields, get_intake_status, dvla_lookup]


def build_intake_handoff_tool(svc: IntakeService, agent):
    """The orchestrator's `intake_agent` tool.

    Strands' own agent-as-tool resets the agent on every call and passes only what the orchestrator
    chose to write, which is a paraphrase ("income is under 25,000"). That is how the intake agent
    ended up quoting words the customer never typed. Here code builds the agent's whole input from the
    store (their latest message verbatim, its own last reply, the current status), so the orchestrator
    can't alter or summarise the customer's words. The agent starts each call empty; the store is its memory.
    """
    @tool(name="intake_agent")
    async def intake_agent(note: str = "") -> str:
        """
        Hand the conversation to the intake specialist, who collects and saves the customer's details,
        DVLA lookups included. The system gives it the customer's exact latest message and the current
        intake status, so you do NOT need to restate or summarise what the customer said.

        Args:
            note: Optional short instruction for the specialist (not a summary of the customer's answers).
        """
        agent.messages.clear()
        result = await agent.invoke_async(svc.handoff_prompt(note))
        return str(result)

    return intake_agent


def build_finalise_tool(svc: IntakeService):
    @tool(name="finalise_intake")
    def finalise_intake() -> dict:
        """
        Check that everything needed for a quote has been given and confirmed. Pricing and policy
        refuse to run until this passes. If it fails, send the customer back to intake with the lists.

        Returns:
            {"complete": true, ...} or {"complete": false, "missing": [...], "invalid": [...]}.
        """
        return svc.finalise()

    return finalise_intake


def build_pricing_tools(svc: IntakeService) -> list:
    @tool(name="risk_rule_engine")
    def risk_rule_engine() -> dict:
        """
        The customer's risk score (0 to 1), base premium and per-factor breakdown, computed from
        the validated intake record. Takes no arguments.
        """
        return svc.risk_rule_engine()

    @tool(name="premium_calculator")
    def premium_calculator() -> dict:
        """
        The premium quote from the validated intake record. Takes no arguments. Returns either one
        quote for the customer's chosen cover, or the quote at every cover level (Comprehensive,
        Third Party Fire and Theft, Third Party Only) if the customer was unsure.
        """
        return svc.premium_calculator()

    return [risk_rule_engine, premium_calculator]


def build_policy_tools(svc: IntakeService) -> list:
    @tool(name="relevant_clause_retrieval")
    def relevant_clause_retrieval() -> str:
        """
        The policy clauses that apply to THIS customer, chosen from their validated cover level,
        usage and age. Takes no arguments. Returns sections, each with the reason it applies.
        """
        return svc.relevant_clauses()

    return [relevant_clause_retrieval]
