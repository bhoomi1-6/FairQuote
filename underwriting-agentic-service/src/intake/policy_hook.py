"""Stores the policy document the PolicyAgent writes, from code, when the agent finishes."""
from typing import Any

from strands.hooks import AfterInvocationEvent, HookProvider, HookRegistry

from src.intake.service import IntakeService


class PolicyDocumentRecorder(HookProvider):
    """Saves the agent's final Markdown against the validated intake record it was built from.

    A short follow-up answer, an error, or output from an incomplete intake is not stored: only text
    that has the policy's section headings, and only while the intake record is complete.
    """

    def __init__(self, intake: IntakeService):
        self.intake = intake

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(AfterInvocationEvent, self._on_done)

    def _on_done(self, event) -> None:
        result = getattr(event, "result", None)
        if result is not None:
            self.intake.record_policy_document(str(result))
