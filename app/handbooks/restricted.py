"""restricted: refusals (actions, out of scope, restricted data), restricted lookups for managers, and the
clarifying question for anything the planner could not route."""
from __future__ import annotations

from handbooks.base import (
    REFUSAL_ACTION, REFUSAL_RESTRICTED, REFUSAL_SCOPE, HandbookSpec, WorkerContext, WorkerResult, clarify,
    not_found, refused, resolve_claim,
)
from routeplan import RoutePlan

SPEC = HandbookSpec(
    id="restricted", version="1.0.0", intents=("restricted", "action_request", "out_of_scope", "unknown"),
    allowed_roles=("customer", "claims_executive", "claims_manager"), budget_s=2.0,
    summary="Refuse actions and out-of-scope requests; fraud flags for managers only; clarify unknown questions.",
)
CLARIFY_UNKNOWN = ("I can help with your policy cover, the status of a claim or payment, what LaneSure will pay on a "
                   "claim, depreciation and deductible rates, and grievances. Which of these do you mean? If it's "
                   "about a claim, please include the claim number.")


class RestrictedHandbook:
    spec = SPEC

    def run(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        if plan.intent == "action_request":
            return refused(REFUSAL_ACTION, "action_request")
        if plan.intent == "out_of_scope":
            return refused(REFUSAL_SCOPE, "out_of_scope")
        if plan.intent == "unknown":
            return clarify(CLARIFY_UNKNOWN, "unknown_intent")
        if not ctx.caller.is_manager:  # authorize() already refused; workers check again
            return refused(REFUSAL_RESTRICTED, "restricted_role")
        if plan.topic == "siu_report":
            return not_found("unreadable", "The SIU case summaries are password-protected and restricted. I can't "
                                           "read them and won't try to open them, so I can't answer from them.")
        resolved = resolve_claim(ctx, plan)
        if isinstance(resolved, WorkerResult):
            return resolved
        claim, _policy = resolved
        flag = claim.get("fraud_flag")
        if flag not in (0, 1):
            return not_found("missing", "The fraud flag for this claim isn't recorded.")
        value = "yes" if flag == 1 else "no"
        text = f"Claim {claim['claim_no']} {'is' if flag == 1 else 'is not'} flagged for fraud review."
        return WorkerResult("answered", text, value, db_tables=["claims"], reason="fraud_flag",
                            facts={"claim_no": claim["claim_no"]})
