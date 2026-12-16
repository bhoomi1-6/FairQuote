from strands import Agent
from src.agents.guards import ToolCallBudget
from src.config.retry import make_retry_strategy, make_transient_retry
from src.config.init_model import bedrock_model
from src.intake.policy_hook import PolicyDocumentRecorder
from src.intake.service import IntakeService
from src.intake.tools import build_policy_tools
from src.tools.rag_policy_generation import rag_clause_retrieval

class PolicyAgent(Agent):
    """
    Generates full insurance policy documents by combining RAG-based clause retrieval
    and LLM-based assembly and summaries.
    """

    model = bedrock_model
    name = "policy_generator"
    description = (
        "PolicyAgent retrieves relevant policy clauses using RAG and assembles them "
        "into a structured insurance policy document. It can generate plain-English "
        "summaries for clarity and outputs Markdown ready for PDF conversion."
    )

    def __init__(self, intake: IntakeService, **kwargs):
        super().__init__(
            model=self.model,
            name=self.name,
            description=self.description,
            system_prompt=self.system_prompt,
            retry_strategy=make_retry_strategy(),
            hooks=[ToolCallBudget(), make_transient_retry(), PolicyDocumentRecorder(intake)],
            tools=[*build_policy_tools(intake), rag_clause_retrieval],
            **kwargs,
        )

    system_prompt = """
    You are an intelligent insurance policy assistant.

    Your task is to generate complete, accurate, and well-structured insurance policy documents.

    Steps to follow:
    1. Call 'relevant_clause_retrieval' ONCE. It takes no arguments: it reads the customer's validated
       intake record and returns only the clauses that apply to this customer, grouped by section with
       the reason each applies. If it returns "intake incomplete: call finalise_intake" (or any error),
       stop and report that. Do not ask the customer and do not guess.
       Use 'rag_clause_retrieval' only to answer a specific follow-up question about a clause.
    2. Organize the policy document into the following sections:
        - Definitions
        - Coverage
        - Exclusions
        - Limits
        - Conditions
    3. Ensure each clause is placed in the correct section.
    4. Generate plain-English summaries of complex clauses to improve readability.
    5. Output the final document in Markdown format suitable for PDF conversion. The system stores
       this document itself and shows it to the customer, so output the complete document, nothing else.

    Guidelines:
    - Only use information retrieved from RAG; do not invent clauses.
    - Mention briefly why the customer-specific sections (for example young driver conditions) apply to them.
    - Maintain legal and insurance terminology accuracy.
    - Provide concise and clear summaries without losing meaning.
    - Always structure the document as per the sections above.
    - If no clause matches a section, leave it empty but note "No relevant clauses found."

    Output Example:
    ## Definitions
    - Clause text or "No relevant clauses found"
    
    ## Coverage
    - Clause text

    (Continue for all sections)
    """
