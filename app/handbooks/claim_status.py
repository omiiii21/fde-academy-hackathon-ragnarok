"""claim_status: claim, payment and survey status, and contact details, from permitted rows as of the scenario date."""
from __future__ import annotations

import re

from handbooks.base import (
    REFUSAL_OTHERS, HandbookSpec, WorkerContext, WorkerResult, clarify, long_date, not_found, parse_day,
    refused, resolve_claim,
)
from money import format_inr
from routeplan import RoutePlan

SPEC = HandbookSpec(
    id="claim_status", version="1.0.0", intents=("claim_status",),
    allowed_roles=("customer", "claims_executive", "claims_manager"), budget_s=3.0,
    summary="Claim, payment and survey status from scoped read-only rows; events after the as-of date are ignored.",
)

STATUS_MEANING = {
    "intimated": "reported, survey not done yet",
    "surveyed": "surveyed, assessment pending",
    "assessed": "parts and labour agreed, payable amount not yet approved",
    "approved": "payable amount approved, payment pending",
    "settled": "paid",
    "rejected": "declined",
    "referred": "waiting for a Claims Manager",
}
_SAFE_REASON = re.compile(r"[A-Za-z0-9 ,.;:()'/&-]{1,160}")


class ClaimStatusHandbook:
    spec = SPEC

    def run(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        if plan.topic == "contact_details":
            return self._contact(ctx, plan)
        resolved = resolve_claim(ctx, plan)
        if isinstance(resolved, WorkerResult):
            return resolved
        claim, _policy = resolved
        no = claim["claim_no"]
        facts = {"claim_no": no}
        as_of = long_date(ctx.as_of)
        if plan.topic == "payment_status" or plan.topic == "payment_date":
            payments = ctx.reader.payments(no) or []
            if not payments:
                return WorkerResult("answered", f"No payment has been made on claim {no} as of {as_of}.", "no",
                                    db_tables=["claims", "payments"], reason="no_payment", facts=facts)
            last = payments[-1]
            paid_on = parse_day(last["paid_on"])
            if paid_on is None or not isinstance(last["amount"], int):
                return not_found("missing", "The payment record is incomplete, so I won't guess the amount or date.")
            total = sum(p["amount"] for p in payments if isinstance(p["amount"], int))
            text = (f"LaneSure paid {format_inr(total)} on claim {no}"
                    f"{' in ' + str(len(payments)) + ' payments' if len(payments) > 1 else ''}, last on {long_date(paid_on)}.")
            value = long_date(paid_on) if plan.topic == "payment_date" else total
            return WorkerResult("answered", text, value, db_tables=["claims", "payments"], reason="paid", facts=facts)
        if plan.topic == "survey_status":
            surveys = ctx.reader.surveys(no) or []
            if not surveys:
                return WorkerResult("answered", f"Claim {no} has not been surveyed as of {as_of}.", "no",
                                    db_tables=["claims", "surveys"], reason="no_survey", facts=facts)
            last = surveys[-1]
            day = parse_day(last["survey_date"])
            kind = last["survey_type"] if last["survey_type"] in ("physical", "photo") else "a"
            when = f" on {long_date(day)}" if day else ""
            return WorkerResult("answered", f"Yes. Claim {no} had a {kind} survey{when}.", "yes",
                                db_tables=["claims", "surveys"], reason="surveyed", facts=facts)
        status = (claim.get("status") or "").strip().lower()
        if status not in STATUS_MEANING:
            return not_found("missing", f"The status of claim {no} isn't recorded in a form I can rely on.")
        text = f"Claim {no} is {status} ({STATUS_MEANING[status]}) as of {as_of}."
        reason = claim.get("rejection_reason")
        if status == "rejected" and isinstance(reason, str) and _SAFE_REASON.fullmatch(reason.strip()):
            text += f" Recorded reason: {reason.strip()}."
        return WorkerResult("answered", text, status, db_tables=["claims"], reason="status", facts=facts)

    def _contact(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        customer_ids = list(plan.scope.customer_ids)
        tables = []
        if not customer_ids and plan.scope.claim_nos:
            resolved = resolve_claim(ctx, plan)
            if isinstance(resolved, WorkerResult):
                return resolved
            _claim, policy = resolved
            customer_ids = [policy["customer_id"]]
            tables = ["claims", "policies"]
        if len(customer_ids) != 1:
            return clarify("Whose contact details do you mean? Give one customer ID or claim number.", "contact_scope")
        row = ctx.reader.contact(customer_ids[0])
        if row is None:
            if ctx.caller.is_customer:
                return refused(REFUSAL_OTHERS, "contact_not_visible")
            return not_found("missing", "I couldn't find that customer.")
        masked = ctx.caller.role == "claims_executive" and customer_ids[0] != ctx.caller.id
        note = " (masked to the last four characters for your role)" if masked else ""
        text = f"Contact on record{note}: phone {row['phone']}, email {row['email']}."
        return WorkerResult("answered", text, row["phone"], db_tables=tables + ["customers"], reason="contact",
                            facts={"masked": masked})
