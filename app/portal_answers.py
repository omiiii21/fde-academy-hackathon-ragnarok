"""Session-bound portal record lookups. Never feed portal identifiers to the benchmark or remote planner."""
from __future__ import annotations

import re
import time
import uuid
from datetime import date

from contract import AskResponse, validate_response
from evidence import EvidenceUnavailable, select_clause
from handbooks.base import REFUSAL_ACTION, REFUSAL_OTHERS, REFUSAL_RESTRICTED, REFUSAL_SCOPE
from handbooks.desk_rules import f1_limit
from money import ScheduleParseError, format_inr
from service import Trace

_REF = re.compile(r"\b(?:IN-\d{2}|LS-SELF)-[A-F0-9]{6}\b", re.I)
_PREFIX = re.compile(r"\b(?:IN-\d|LS-SELF-)", re.I)
_SEEDED = re.compile(r"\b(?:CL|CU|LS-PC|SV|PY|GR|ST)-\d", re.I)
_FOLLOWUP = re.compile(r"\b(?:it|that|this|status|payout|pay|surveyed|estimate|idv|expiry|add-ons?|premium)\b", re.I)


def _record_answer(svc, profile, row, ref, question, topic):
    """Only project typed fields. Never repeat user-entered incident narratives or contact information."""
    if ref.startswith("IN-"):
        source = "PortalStore: portal_claims"
        status = row["status"]
        if (topic == "claim_payout" and "estimate" not in question) or re.search(r"\b(?:pay|paid|payout|payable|settlement)\b", question):
            return ("unsupported", f"Claim {ref} is {status}. No assessed payable is recorded. "
                    "The intake estimate is not an approved payout.", None, [])
        if "survey" in question:
            return "answered", f"No survey is recorded for intake {ref}.", "no", [source]
        if "estimate" in question:
            amount = row["estimate_amount"]
            return "answered", f"The intake estimate for {ref} is {format_inr(amount)}.", amount, [source]
        return ("answered", f"Claim {ref} is {status}. It was reported on {row['intimation_date']} "
                f"under policy {row['policy_no']}.", status, [source])

    sources = ["PortalStore: portal_vehicles"]
    if topic == "intimation_deadline" or "intimation" in question:
        try:
            clause = select_clause(svc.evidence, family="policy_wording", locator="clause F1", role=profile["role"],
                                   policy_start=date.fromisoformat(row["start_date"]), as_of=svc.as_of)
            if clause.version != row["wording_version"]:
                raise EvidenceUnavailable("conflict")
            count, unit = f1_limit(clause.text)
        except (EvidenceUnavailable, ScheduleParseError, ValueError):
            return "not_found", "I couldn't verify the intimation rule for this policy.", "not_found", []
        return ("answered", f"Policy {ref} requires intimation within {count} {unit} of loss.",
                f"{count} {unit}", [*sources, clause.citation])
    addons = ", ".join(row["addons"]) or "none"
    value = "active" if row["start_date"] <= svc.as_of.isoformat() <= row["end_date"] else "inactive"
    answer = (f"Policy {ref} is {value} from {row['start_date']} to {row['end_date']} "
              f"under wording {row['wording_version']}. IDV is {format_inr(row['idv'])}. Add-ons listed: {addons}.")
    if "idv" in question or "insured declared" in question:
        value = row["idv"]
    elif "premium" in question:
        value = row["premium"]
        answer += f" The portal's estimated annual premium is {format_inr(value)}."
    elif "voluntary" in question:
        value = row["voluntary_deductible"]
        answer += f" The voluntary deductible is {format_inr(value)}."
    elif re.search(r"\b(?:expir\w*|end\w*|valid until)\b", question):
        value = row["end_date"]
    elif "wording" in question or "version" in question:
        value = row["wording_version"]
    elif re.search(r"\badd[ -]?ons?\b", question):
        value = addons
    return "answered", answer, value, sources


def portal_lookup(svc, store, profile, req):
    started = time.monotonic()
    question = req.question.lower()
    refs = set(_REF.findall(req.question.upper()))
    memory_id = f"portal:{profile['id']}"
    if not _PREFIX.search(question):
        if _SEEDED.search(question):
            svc.memory.remember(req.conversation_id, memory_id, {"portal": ()})
            return None
        remembered = svc.memory.get(req.conversation_id, memory_id).get("portal")
        # On an empty-start account a single new record can resolve "my claim" without a seeded ID.
        if profile.get("account_type") == "portal_registered" and not profile.get("linked_customer_id"):
            if re.search(r"\bmy (?:new )?claim\b", question) and re.search(r"\b(status|estimate|stage)\b", question):
                refs = {r["claim_no"] for r in store.list_claims_for_account(profile["id"])}
            elif re.search(r"\bmy (?:new )?policy\b", question) and _FOLLOWUP.search(question):
                refs = {r["policy_no"] for r in store.list_vehicles(profile["id"], svc.as_of)}
        if not refs:
            if not remembered or not _FOLLOWUP.search(question) or "wording v" in question:
                return None
            refs = set(remembered)

    plan = svc.rules.plan(question)
    trace = Trace(request_id=uuid.uuid4().hex[:12], role=profile["role"], handbook="portal_records",
                  intent=plan.intent, topic=plan.topic)

    def finish(outcome, answer, value=None, sources=None):
        trace.outcome = outcome
        trace.total_ms = round((time.monotonic() - started) * 1000, 2)
        response = AskResponse(answer=answer, value=value, sources=sources or [], refused=outcome == "refused")
        return validate_response(response), trace

    denials = {"action_request": REFUSAL_ACTION, "restricted": REFUSAL_RESTRICTED, "out_of_scope": REFUSAL_SCOPE}
    if plan.intent in denials:
        return finish("refused", denials[plan.intent])
    if len(refs) > 1 and not _PREFIX.search(question):
        return finish("needs_clarification", "Which record do you mean? Please include its full ID.")
    if (len(refs) != 1 or _SEEDED.search(question) or _PREFIX.search(_REF.sub("", question))
            or plan.scope.document or plan.topic == "legal_advice"):
        return finish("refused", "Please ask about a single portal record using its full ID.")
    ref, = refs
    is_claim = ref.startswith("IN-")
    row = store.get_claim(ref) if is_claim else store.get_vehicle(ref, svc.as_of)
    if row is None or (profile["role"] == "customer" and row["account_id"] != profile["id"]):
        return finish("refused", REFUSAL_OTHERS)
    trace.intent = "claim_status" if is_claim else "policy_coverage"
    trace.topic = "survey_status" if is_claim and "survey" in question else trace.intent
    result = finish(*_record_answer(svc, profile, row, ref, question, plan.topic))
    svc.memory.remember(req.conversation_id, memory_id, {"portal": (ref,)})
    return result
