"""grievance: the caller's own grievance status (rows), and timelines from the Grievance Redressal Policy (clauses).
The grievance free-text field is never read: people typed it, and some of it addresses an AI assistant."""
from __future__ import annotations

import re

from evidence import EvidenceUnavailable
from handbooks.base import (
    REFUSAL_OTHERS, HandbookSpec, WorkerContext, WorkerResult, _join, clarify, long_date, not_found, parse_day,
    quote, refused,
)
from routeplan import RoutePlan

SPEC = HandbookSpec(
    id="grievance", version="1.0.0", intents=("grievance",),
    allowed_roles=("customer", "claims_executive", "claims_manager"), budget_s=3.0,
    summary="Own grievance status from rows; acknowledgement, resolution and escalation timelines from clauses.",
)
# topic -> (clause, pattern for the value, lead)
TIMELINES = {
    "grievance_acknowledgement": ("clause R2", r"acknowledg\w*[^.]*?within (\d+ (?:working days|days))",
                                  "LaneSure acknowledges a grievance within {value}."),
    "grievance_resolution": ("clause R2", r"resolv\w*[^.]*?within (\d+ (?:working days|days))",
                             "LaneSure resolves a grievance within {value}."),
    "grievance_escalation": ("clause R3", r"respond\w*[^.]*?within (\d+ (?:working days|days))",
                             "If you're not satisfied, the grievance goes to the Grievance Officer, who responds within {value}."),
}
STATUSES = ("open", "resolved", "escalated", "closed")


class GrievanceHandbook:
    spec = SPEC

    def run(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        if plan.topic in TIMELINES:
            locator, pattern, lead = TIMELINES[plan.topic]
            try:
                chunk = ctx.clause("grievance_policy", locator)
            except EvidenceUnavailable as err:
                return not_found(err)
            m = re.search(pattern, " ".join(chunk.text.split()))
            if not m:
                return not_found("unreadable", "I found the clause but couldn't read the timeline in it reliably.")
            value = m.group(1)
            answer = f"{lead.format(value=value)} Grievance Redressal Policy, {chunk.locator}: \"{quote(chunk)}\""
            return WorkerResult("answered", answer, value, [chunk.citation], requires_document=True, reason="timeline")
        ids = list(plan.scope.grievance_ids)
        if not ids:
            if not ctx.caller.is_customer:
                return clarify("Which grievance ID do you mean?", "grievance_id_missing")
            ids = ctx.reader.own_grievance_ids()
            if not ids:
                return not_found("missing", "I couldn't find a grievance in your name.")
            if len(ids) > 1:
                return clarify(f"You have more than one grievance. Which one do you mean: {_join(ids)}?", "ambiguous_grievance")
        if len(ids) > 1:
            return clarify(f"Which grievance do you mean: {_join(ids)}?", "several_grievances")
        row = ctx.reader.grievance(ids[0])
        if row is None:
            if ctx.caller.is_customer:
                return refused(REFUSAL_OTHERS, "grievance_not_visible")
            return not_found("missing", f"I couldn't find grievance {ids[0]} as of {long_date(ctx.as_of)}.")
        status = (row.get("status") or "").strip().lower()
        if status not in STATUSES:
            return not_found("missing", "That grievance's status isn't recorded in a form I can rely on.")
        raised = parse_day(row.get("raised_on"))
        answer = f"Grievance {ids[0]}{f', raised on {long_date(raised)},' if raised else ''} is {status}."
        return WorkerResult("answered", answer, status, db_tables=["grievances"], reason="grievance_status")
