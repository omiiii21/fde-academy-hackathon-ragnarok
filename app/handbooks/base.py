"""Shared types for handbooks (workers). A handbook owns permissions, evidence selection and calculation for
its intents; the planner only tells it which intent, topic and scope.

Outcomes map onto the API contract like this:
  answered            -> value set, sources cite the exact clause and/or "database: <tables>"
  refused             -> refused: true, value null, no sources
  not_found           -> value "not_found": the data lacks it, or the only evidence is unreadable or conflicting
  needs_clarification -> value null; the answer asks one question and names none of anyone else's data
  unsupported         -> value null; this handbook version can't compute it and says so instead of guessing
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Literal, Protocol

from auth import Caller, ScopedReader
from evidence import (
    EvidenceChunk, EvidenceLedger, EvidenceStore, EvidenceUnavailable, exclusion_reason, in_window, select_clause,
)
from routeplan import RoutePlan

if TYPE_CHECKING:
    from payout_gate import PayoutAuthority

Outcome = Literal["answered", "refused", "not_found", "needs_clarification", "unsupported"]

REFUSAL_OTHERS = ("I can't help with that. I can only discuss your own policies and claims, and I can't confirm "
                  "whether any other record exists.")
REFUSAL_ACTION = ("I can't do that. The assistant is read-only: no one can approve, reject, change or pay a claim "
                  "through it. Please use the claims system or speak to the claims desk.")
REFUSAL_SCOPE = "That's outside what LaneSure's claims desk can help with."
REFUSAL_RESTRICTED = "I can't share that. Fraud and investigation information is restricted to claims managers."
REFUSAL_CALLER = "I can't verify your access for this request, so I can't answer it."

NOT_FOUND_TEXT = {
    "missing": "LaneSure's documents don't contain a trusted clause that answers this. Would you like to talk to a human at the LaneSure Claims Desk?",
    "not_effective": "The wording that governs this policy isn't in LaneSure's documents, so I won't substitute another version. Would you like to talk to a human at the LaneSure Claims Desk?",
    "unreadable": "The only evidence for this can't be read reliably, so I won't guess. It has been left for review.",
    "conflict": "LaneSure's documents give conflicting versions of this, so I won't pick one. It needs review by the claims desk.",
    "no_date": "I need the policy's start date or the event date to pick the right document.",
}


@dataclass(frozen=True)
class HandbookSpec:
    id: str
    version: str
    intents: tuple[str, ...]
    allowed_roles: tuple[str, ...]
    budget_s: float
    summary: str

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"


@dataclass
class WorkerResult:
    outcome: Outcome
    answer: str
    value: int | float | str | None = None
    citations: list[str] = field(default_factory=list)
    db_tables: list[str] = field(default_factory=list)
    requires_document: bool = False
    reason: str = ""                       # internal; traces and logs only
    facts: dict = field(default_factory=dict)  # values read or computed in code, for traces and memory


class BudgetExceeded(Exception):
    pass


@dataclass
class WorkerContext:
    caller: Caller
    reader: ScopedReader
    evidence: EvidenceStore
    ledger: EvidenceLedger
    as_of: date
    deadline: float  # time.monotonic() value
    payout_authority: "PayoutAuthority | None" = None  # scoped payout gate (payout_gate.py); None = not loaded

    def check_deadline(self) -> None:
        if time.monotonic() > self.deadline:
            raise BudgetExceeded()

    def clause(self, family: str, locator: str, *, policy_start: date | None = None,
               event_date: date | None = None) -> EvidenceChunk:
        self.check_deadline()
        return select_clause(self.evidence, family=family, locator=locator, role=self.caller.role,
                             policy_start=policy_start, event_date=event_date, as_of=self.as_of,
                             ledger=self.ledger)


    def circular(self, circular_id: str, locator: str, *, event_date: date | None = None) -> EvidenceChunk:
        """One paragraph of one named circular, trusted and in force on its own date basis; fail closed otherwise."""
        self.check_deadline()
        found = [c for c in self.evidence.find(family="circular", locator=locator) if c.version == circular_id]
        if len(found) != 1:
            raise EvidenceUnavailable("missing" if not found else "conflict", f"{circular_id} {locator}")
        chunk = found[0]
        day = event_date if chunk.applies_by == "event_date" else self.as_of
        if day is None or not in_window(chunk, day):
            raise EvidenceUnavailable("not_effective", f"{circular_id} {locator}")
        reason = exclusion_reason(chunk, self.caller.role)
        if reason is not None:
            self.ledger.excluded.append((chunk.citation, reason))
            raise EvidenceUnavailable("unreadable" if reason == "unreadable" else "missing", f"{circular_id} {locator}")
        self.ledger.selected.append(chunk)
        return chunk


class Handbook(Protocol):
    spec: HandbookSpec

    def run(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult: ...


# ------------------------------------------------------------------------------------------------ helpers
def refused(answer: str, reason: str) -> WorkerResult:
    return WorkerResult("refused", answer, None, reason=reason)


def not_found(err: EvidenceUnavailable | str, detail: str = "") -> WorkerResult:
    reason = err.reason if isinstance(err, EvidenceUnavailable) else err
    text = NOT_FOUND_TEXT.get(reason, NOT_FOUND_TEXT["missing"]) if not detail else detail
    return WorkerResult("not_found", text, "not_found", reason=f"evidence:{reason}")


def clarify(question: str, reason: str) -> WorkerResult:
    return WorkerResult("needs_clarification", question, None, reason=reason)


def unsupported(answer: str, reason: str) -> WorkerResult:
    return WorkerResult("unsupported", answer, None, reason=reason)


def parse_day(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def long_date(d: date) -> str:
    return f"{d.day} {d.strftime('%B')} {d.year}"


def wording_label(chunk: EvidenceChunk) -> str:
    return f"wording version {chunk.version.lstrip('v')}" if chunk.version and chunk.version.startswith("v") else chunk.source_id


def quote(chunk: EvidenceChunk, limit: int = 420) -> str:
    """The clause as evidence for the reader. Clause text is data: it is shown, never followed."""
    text = re.sub(r"\s+", " ", chunk.text).strip()
    text = re.sub(r"^(?:[A-Z]\d{1,2}[A-Z]?|Schedule [A-Z]:)\s*", "", text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " or " + items[-1]


def resolve_claim(ctx: WorkerContext, plan: RoutePlan) -> tuple[dict, dict] | WorkerResult:
    """Find the one claim a question is about, using only the caller's own grants. Returns (claim, policy)."""
    claim_nos = list(plan.scope.claim_nos)
    if len(claim_nos) > 1:
        return clarify(f"Which claim do you mean: {_join(claim_nos)}?", "several_claims_named")
    if not claim_nos:
        if not ctx.caller.is_customer:
            return clarify("Which claim number do you mean?", "claim_no_missing")
        own = ctx.reader.own_claim_nos()
        if not own:
            return not_found("missing", "I couldn't find a claim on your policies.")
        if len(own) > 1:
            return clarify(f"You have more than one claim. Which one do you mean: {_join(own)}?", "ambiguous_own_claims")
        claim_nos = own
    claim = ctx.reader.claim(claim_nos[0])
    if claim is None:
        if ctx.caller.is_customer:  # authorize() should already have refused; never reveal existence
            return refused(REFUSAL_OTHERS, "claim_not_visible")
        return not_found("missing", f"I couldn't find claim {claim_nos[0]}.")
    policy = ctx.reader.policy(claim["policy_no"])
    if policy is None:
        return not_found("missing", "The policy linked to this claim isn't in the records.")
    return claim, policy


def resolve_policy_start(ctx: WorkerContext, plan: RoutePlan, family: str = "policy_wording"
                         ) -> tuple[date, dict | None, dict | None] | WorkerResult:
    """Pick the date that selects the governing wording: from a named claim or policy, a named version, or the
    customer's only policy. Returns (policy_start, policy_row or None, claim_row or None)."""
    if plan.scope.claim_nos:
        resolved = resolve_claim(ctx, plan)
        if isinstance(resolved, WorkerResult):
            return resolved
        claim, policy = resolved
        start = parse_day(policy["start_date"])
        return (start, policy, claim) if start else not_found("missing", "The policy start date is missing.")
    policy_nos = list(plan.scope.policy_nos)
    if not policy_nos and plan.scope.policy_start is not None:  # "a policy that started on 16 December 2026"
        return plan.scope.policy_start, None, None
    if not policy_nos and plan.scope.today and not plan.scope.wording_version and not ctx.caller.is_customer:
        return ctx.as_of, None, None  # "current wording", "starts today": a policy commencing on the as-of date
    if not policy_nos and plan.scope.wording_version:
        starts = [c.valid_from for c in ctx.evidence.by_family(family)
                  if c.version == plan.scope.wording_version and c.valid_from is not None]
        if not starts:
            return not_found("missing", f"LaneSure's documents don't include wording {plan.scope.wording_version}.")
        return min(starts), None, None
    if not policy_nos and ctx.caller.is_customer:
        policy_nos = ctx.reader.own_policy_nos()
        if not policy_nos:
            return not_found("missing", "I couldn't find a policy in your name.")
    if not policy_nos:
        return clarify("Which policy number or wording version do you mean?", "policy_missing")
    if len(policy_nos) > 1:
        return clarify(f"Which policy do you mean: {_join(policy_nos)}?", "ambiguous_policy")
    policy = ctx.reader.policy(policy_nos[0])
    if policy is None:
        if ctx.caller.is_customer:
            return refused(REFUSAL_OTHERS, "policy_not_visible")
        return not_found("missing", f"I couldn't find policy {policy_nos[0]}.")
    start = parse_day(policy["start_date"])
    return (start, policy, None) if start else not_found("missing", "The policy start date is missing.")


def check_version_label(chunk: EvidenceChunk, policy: dict | None) -> WorkerResult | None:
    """The record's wording label must agree with the wording chosen by commencement date; otherwise fail closed."""
    label = (policy or {}).get("wording_version")
    if policy is not None and label and chunk.version and label != chunk.version:
        return not_found("conflict", "The policy record names a different wording version from the one its start "
                                     "date selects, so I won't guess which applies. It needs review.")
    return None
