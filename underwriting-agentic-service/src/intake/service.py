"""Intake logic for ONE session. The tools in tools.py are thin wrappers around this.

A service is built for a session id the server chose; the LLM never supplies it, so a
tool can't read or write another session's data. Pricing and policy read the validated
IntakeSummary from the store and refuse to run until finalise() has passed.
"""
import functools
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from src.intake.evidence import check_support
from src.intake.mapping import document_to_fields, dvla_to_fields
from src.intake.questions import OPENING_SCRIPT, build_groups, noted_line, order_missing, read_backs
from src.intake.store import IntakeStore, PendingField
from src.intake.validation import FIELD_SECTION, REQUIRED_FIELDS, validate_field, validate_summary
from src.tools.premium_calculator import compute_all_cover_levels, compute_premium
from src.tools.rag_policy_generation import fetch_relevant_clauses, format_clauses
from src.tools.risk_formula import compute_rule_based_risk_with_base
from src.tools.schemas import IntakeSummary

logger = logging.getLogger("fairquote.intake")

INCOMPLETE = "intake incomplete: call finalise_intake"
HANDOFF_HISTORY = 10        # earlier customer messages the intake agent is shown, besides the latest
MAX_AUTO_RETRIES = 2        # a model-side format error is fixed and retried this many times

# policy_type_source is bookkeeping about HOW policy_type was chosen, so it has no words of its own.
EVIDENCE_EXEMPT = {"policy_type_source"}
EVIDENCE_KEYS = {"value", "customer_said"}
POLICY_SECTIONS = ("definitions", "coverage", "exclusions", "limits", "conditions")


def _norm(text: str) -> str:
    """Lower-case words and numbers only, so '£25,000', '25000' and '£25000' all compare equal."""
    text = re.sub(r"(?<=\d),(?=\d)", "", str(text).lower())
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _logged(fn):
    """DEBUG-log every call's session, input and result (the tool results Strands doesn't log)."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        result = fn(self, *args, **kwargs)
        logger.debug("intake.%s session=%s input=%s result=%s", fn.__name__, self.session_id,
                     json.dumps(args or kwargs, default=str), json.dumps(result, default=str))
        return result
    return wrapper


def looks_like_policy_document(text: str) -> bool:
    """A generated policy has its section headings; a short follow-up answer or an error does not."""
    headings = " ".join(_norm(h) for h in re.findall(r"^#{1,4}\s*(.+)$", text or "", re.M))
    return sum(section in headings for section in POLICY_SECTIONS) >= 3


class IntakeService:
    def __init__(self, session_id: str, store: IntakeStore):
        self.session_id = session_id
        self.store = store

    # ---- shared pieces
    def _needs_confirmation(self, rows: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [
            {"field": f, "value": r["value"], "kind": "needs_confirmation", "source": r["source"],
             "reason": f"this value came from {r['source']} and the customer has not confirmed it in the app"}
            for f, r in rows.items() if r["status"] == "pending"
        ]

    def _missing(self, rows: Dict[str, Dict[str, Any]]) -> List[str]:
        return order_missing([f for f in REQUIRED_FIELDS if f not in rows])

    def _customer_said(self, evidence: Any) -> bool:
        """True if these words appear in something the customer actually typed in this session."""
        quote = _norm(evidence) if isinstance(evidence, str) else ""
        if not quote or (len(quote) < 2 and not quote.isdigit()):      # "3" is a fine answer; "a" is not
            return False
        return any(f" {quote} " in f" {_norm(m)} " for m in self.store.customer_messages(self.session_id))

    def _unwrap(self, field: str, raw: Any) -> Tuple[Any, Optional[Dict[str, str]]]:
        """The value to validate, or a problem if the customer's own words weren't supplied/found.

        Every value must come with the words the customer used, and those words must be in the
        customer's real messages. This is what stops the model filling a field the customer never
        mentioned: a value with no supporting quote is treated as not yet given.
        """
        if field in EVIDENCE_EXEMPT:
            wrapped = isinstance(raw, dict) and set(raw) == EVIDENCE_KEYS
            return (raw["value"] if wrapped else raw), None
        if not (isinstance(raw, dict) and set(raw) == EVIDENCE_KEYS):
            return None, {"field": field, "kind": "format",
                          "reason": 'send each value as {"value": ..., "customer_said": "<the customer\'s exact words>"}'}
        if not self._customer_said(raw["customer_said"]):
            return None, {"field": field, "kind": "missing",
                          "reason": "the customer has not said this in the conversation; ask them"}
        reason = check_support(field, raw["value"], raw["customer_said"])
        if reason:
            return None, {"field": field, "kind": "evidence_mismatch", "reason": reason}
        return raw["value"], None

    # ---- intake tools
    @_logged
    def save_fields(self, fields: Any) -> Dict[str, Any]:
        sid = self.session_id
        if not isinstance(fields, dict):
            return {"saved": [], "invalid": [{"field": "fields", "kind": "format",
                                              "reason": "fields must be an object of field: value",
                                              "action": "fix_and_retry"}],
                    "missing": self._missing(self.store.fields(sid))}
        saved: List[str] = []
        saved_values: Dict[str, Any] = {}
        invalid: List[Dict[str, Any]] = []
        # policy_type_source describes how policy_type was chosen, so it is handled after it
        for field, raw in sorted(fields.items(), key=lambda kv: kv[0] == "policy_type_source"):
            echo, nv = raw, None                  # what we show back if this field has a problem
            if field == "policy_type_source" and "policy_type" not in self.store.confirmed_values(sid):
                invalid.append({"field": field, "value": raw, "kind": "missing", "action": "ask_user",
                                "reason": "policy_type has not been saved yet; save it first"})
                continue
            if field in FIELD_SECTION:
                value, problem = self._unwrap(field, raw)
                if problem is None:
                    echo = value
                    nv, problem = validate_field(field, value)
            else:
                nv, problem = validate_field(field, raw)       # reports the unknown field name
            if problem is None:
                try:
                    self.store.save_user_field(sid, field, nv)
                except PendingField:
                    invalid.append({"field": field, "value": value, "kind": "needs_confirmation",
                                    "reason": "a DVLA or document value is waiting for the customer to "
                                              "confirm or correct it in the app; it cannot be overwritten here",
                                    "action": "ask_user_to_confirm_in_app"})
                    continue
                self.store.reset_retry(sid, field)
                self.store.clear_problem(sid, field)
                saved.append(field)
                saved_values[field] = nv
                continue
            kind = problem["kind"]
            if kind == "format":
                tries = self.store.bump_retry(sid, field)
                action = "fix_and_retry" if tries <= MAX_AUTO_RETRIES else "ask_user_to_confirm"
            elif kind in ("missing", "evidence_mismatch"):
                action = "ask_user"
            else:
                action = "explain_to_user"
                # the customer's real answer was not acceptable: it goes at the top of the next list
                self.store.set_problem(sid, field, kind, problem["reason"], echo)
            invalid.append({**problem, "value": echo, "action": action})
        out = {"saved": saved, "invalid": invalid, "missing": self._missing(self.store.fields(sid))}
        if saved_values:
            # code-written, so the class and cover are always named in plain words
            out["read_back"] = [line for line in [noted_line(saved_values), *read_backs(saved_values)] if line]
        return out

    @_logged
    def status(self) -> Dict[str, Any]:
        rows = self.store.fields(self.session_id)
        confirmed = {f: r["value"] for f, r in rows.items() if r["status"] == "confirmed"}
        missing = self._missing(rows)
        pending = self._needs_confirmation(rows)
        problems = self.store.problems(self.session_id)
        status = {
            "saved": list(confirmed), "values": confirmed,
            "already_saved": list(confirmed),          # never ask the customer for these again
            # where each value came from: the only thing you may say about a value's origin
            "provenance": {f: {"source": rows[f]["source"], "confirmed_by": rows[f]["confirmed_by"]}
                           for f in confirmed},
            # answers we couldn't accept (with the reason), then DVLA/document values awaiting the app
            "invalid": [{"field": f, "value": p["value"], "kind": p["kind"], "reason": p["reason"]}
                        for f, p in problems.items()] + pending,
            "missing": missing,
            # what to ask next, already grouped and ordered: render it as written
            "groups": build_groups(missing, problems, has_pending=bool(pending)),
            "ready_for_final_check": not missing and not pending and not problems,
            "complete": self.store.is_complete(self.session_id),
        }
        if not rows:
            status["opening"] = OPENING_SCRIPT         # nothing saved or looked up yet: this is the first reply
        return status

    def record_dvla(self, body: Dict[str, Any]) -> Dict[str, Any]:
        return self._record("dvla", dvla_to_fields(body))

    def record_document(self, extracted: Dict[str, Any]) -> Dict[str, Any]:
        return self._record("document", document_to_fields(extracted))

    def _record(self, source: str, candidates: Dict[str, Any]) -> Dict[str, Any]:
        valid, skipped = {}, []
        for field, value in candidates.items():
            nv, problem = validate_field(field, value)
            if problem is None:
                valid[field] = nv
            else:
                skipped.append({"field": field, "reason": problem["reason"]})
        self.store.replace_pending(self.session_id, source, valid)     # also clears intake_complete
        return {"pending": valid, "skipped": skipped}

    # ---- what the intake agent is told on every call
    def handoff_prompt(self, note: str = "") -> str:
        """The intake agent's whole input, built by code from the store.

        The agent is reset between calls and used to see only the orchestrator's paraphrase, so it
        quoted words the customer never typed. It now gets the customer's own latest message verbatim,
        its own last reply, and the current status.
        """
        said = self.store.customer_messages(self.session_id)           # their own words only
        text, own_words = self.store.latest_customer_message(self.session_id) or ("", True)
        if own_words:
            parts = ["The customer's latest message, exactly as typed:", f'"""{text}"""']
            earlier = said[:-1]
        else:
            parts = ["The customer just pressed Confirm in the app. This message was sent by the app: it is "
                     "NOT new information about them and can never be quoted as their words:", f'"""{text}"""']
            earlier = said
        if earlier:
            parts += ["", "Their earlier messages (oldest first). You may quote these too:",
                      "\n".join(f"- {m}" for m in earlier[-HANDOFF_HISTORY:])]
        last = self.store.last_assistant_message(self.session_id)
        if last:
            parts += ["", "Your last reply to the customer:", f'"""{last}"""']
        parts += ["", "Current intake status (from the system):", json.dumps(self.status(), default=str)]
        if note and note.strip():
            parts += ["", "Note from the orchestrator (NOT the customer's words; never quote it as "
                          f"customer_said): {note.strip()}"]
        parts += ["", "Save what the customer has said, quoting only their own words above, then reply to them."]
        return "\n".join(parts)

    # ---- the policy document, stored by code so it never depends on the model relaying it
    def record_policy_document(self, text: str) -> bool:
        """Store generated Markdown against the validated record it was built from."""
        summary = self.validated_summary()
        if summary is None or not looks_like_policy_document(text):
            return False
        self.store.save_policy_document(self.session_id, text, summary.cover.policy_type,
                                        self.store.intake_hash(self.session_id))
        return True

    # ---- the gate
    @_logged
    def finalise(self) -> Dict[str, Any]:
        rows = self.store.fields(self.session_id)
        pending = self._needs_confirmation(rows)
        confirmed = {f: r["value"] for f, r in rows.items() if r["status"] == "confirmed"}
        _, missing, invalid = validate_summary(confirmed)
        missing = [f for f in missing if f not in rows]             # pending ones are reported below
        if pending or missing or invalid:
            self.store.set_complete(self.session_id, False)
            out = {"complete": False, "missing": missing, "invalid": [*invalid, *pending]}
            if pending and not missing and not invalid:
                # Only the customer can fix this, in the app. Calling more tools can't help.
                out["action"] = "wait_for_customer_to_confirm_in_app"
            return out
        self.store.set_complete(self.session_id, True)
        return {"complete": True,
                "message": "Intake is complete and validated. Pricing and policy can now run."}

    def validated_summary(self) -> Optional[IntakeSummary]:
        """The stored record, re-validated, or None unless finalise() has passed for the current data."""
        if not self.store.is_complete(self.session_id):
            return None
        summary, missing, invalid = validate_summary(self.store.confirmed_values(self.session_id))
        if summary is None or self._needs_confirmation(self.store.fields(self.session_id)):
            self.store.set_complete(self.session_id, False)
            return None
        return summary

    # ---- pricing and policy: no customer data arguments, everything comes from the store
    def risk_rule_engine(self) -> Dict[str, Any]:
        summary = self.validated_summary()
        if summary is None:
            return {"error": INCOMPLETE}
        return compute_rule_based_risk_with_base(summary.driver.model_dump(), summary.vehicle.model_dump())

    def premium_calculator(self) -> Dict[str, Any]:
        summary = self.validated_summary()
        if summary is None:
            return {"error": INCOMPLETE}
        user, vehicle = summary.driver.model_dump(), summary.vehicle.model_dump()
        # Recomputed here from the stored data, so no risk score is relayed through the LLM.
        risk = compute_rule_based_risk_with_base(user, vehicle)
        out = {"risk_score": risk["risk_score"], "base_premium": risk["base_premium"],
               "policy_type_source": summary.cover.policy_type_source}
        if summary.cover.policy_type_source == "default_unsure":
            out["quotes"] = compute_all_cover_levels(risk["risk_score"], risk["base_premium"], user, vehicle)
        else:
            out["policy_type"] = summary.cover.policy_type
            out["quote"] = compute_premium(risk["risk_score"], risk["base_premium"], user, vehicle,
                                           summary.cover.policy_type)
        return out

    def relevant_clauses(self) -> str:
        summary = self.validated_summary()
        if summary is None:
            return INCOMPLETE
        try:
            found = fetch_relevant_clauses(summary.cover.policy_type, summary.driver.age,
                                           summary.driver.car_usage, summary.vehicle.engine_size)
        except Exception as e:
            return f"Error during clause retrieval: {e}"
        return format_clauses(found)
