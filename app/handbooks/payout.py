"""payout_rates: own-damage payout on a repair basis, and depreciation / compulsory deductible rate lookups.

Every figure comes from code: rates parsed from the cited schedule of the governing wording, amounts from
permitted claim rows, arithmetic in money.py. v1 computes only the plain case and says so otherwise.
"""
from __future__ import annotations

from decimal import Decimal

from evidence import EvidenceUnavailable, check_time_bound_exceptions
from handbooks.base import (
    HandbookSpec, WorkerContext, WorkerResult, check_version_label, clarify, not_found, parse_day,
    resolve_claim, resolve_policy_start, unsupported, wording_label,
)
from money import (
    ScheduleParseError, UnsupportedClaim, completed_months, compute_repair_payout, format_inr, format_pct,
    parse_schedule_a, parse_schedule_b,
)
from routeplan import RoutePlan

SPEC = HandbookSpec(
    id="payout_rates", version="1.0.0", intents=("payout", "rate_lookup"),
    allowed_roles=("customer", "claims_executive", "claims_manager"), budget_s=8.0,
    summary="Repair-basis payout per clause C8 and Schedules A/B of the governing wording; rate lookups.",
)
PAYOUT_TOPICS = ("depreciation", "deductible", "payout", "consumables", "total_loss")
TOTAL_LOSS_SHARE = Decimal("0.75")  # used only to detect C7 cases, which v1 refers rather than computes


class PayoutRatesHandbook:
    spec = SPEC

    def run(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        if plan.intent == "rate_lookup":
            return self._rate(ctx, plan)
        return self._payout(ctx, plan)

    # ------------------------------------------------------------------------------------------ payout
    def _payout(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        resolved = resolve_claim(ctx, plan)
        if isinstance(resolved, WorkerResult):
            return resolved
        claim, policy = resolved
        no = claim["claim_no"]
        facts: dict = {"claim_no": no}
        status = (claim.get("status") or "").lower()
        if status == "rejected":
            return WorkerResult("answered", f"LaneSure is not paying on claim {no}: it was rejected.", 0,
                                db_tables=["claims"], reason="rejected", facts=facts)
        start, loss, registered = (parse_day(policy.get("start_date")), parse_day(claim.get("loss_date")),
                                   parse_day(policy.get("registration_date")))
        if not (start and loss and registered):
            return not_found("missing", "A date needed for this calculation is missing from the records.")
        try:
            c8 = ctx.clause("policy_wording", "clause C8", policy_start=start)
            sched_a = ctx.clause("policy_wording", "Schedule A", policy_start=start)
            sched_b = ctx.clause("policy_wording", "Schedule B", policy_start=start)
        except EvidenceUnavailable as err:
            return not_found(err)
        if len({c8.source_id, sched_a.source_id, sched_b.source_id}) != 1:
            return not_found("conflict")
        mismatch = check_version_label(c8, policy)
        if mismatch:
            return mismatch
        reason = self._outside_v1(claim, policy)
        if reason:
            return unsupported(f"I can't calculate claim {no} automatically yet: {reason}. The claims desk will "
                               "confirm the amount.", f"unsupported:{reason}")
        check = check_time_bound_exceptions(ctx.evidence, event_date=loss, topics=PAYOUT_TOPICS, role=ctx.caller.role)
        if check.status != "none":
            return not_found("unreadable" if check.status == "unverified" else "conflict",
                             "A time-bound circular or bulletin may change this amount and I couldn't verify it, "
                             "so I won't give a figure. It needs review by the claims desk.")
        items = ctx.reader.claim_items(no) or []
        try:
            dep = parse_schedule_a(sched_a.text)
            compulsory = parse_schedule_b(sched_b.text).for_engine(int(policy["engine_cc"]))
            age = completed_months(registered, loss)
            gross = sum(int(i.get("part_cost") or 0) + int(i.get("labour_cost") or 0) for i in items)
            idv = int(policy["idv"])
            estimate = claim.get("estimate_amount")
            if Decimal(gross) > TOTAL_LOSS_SHARE * idv or (isinstance(estimate, int) and Decimal(estimate) > TOTAL_LOSS_SHARE * idv):
                return unsupported(f"Claim {no} may be a constructive total loss (repairs above 75% of the IDV), which "
                                   "this version refers to the claims desk rather than calculating.", "unsupported:total_loss")
            voluntary = int(policy.get("voluntary_deductible") or 0)
            result = compute_repair_payout(items, depreciation=dep, vehicle_age_months=age,
                                           compulsory_deductible=compulsory, voluntary_deductible=voluntary)
        except ScheduleParseError:
            return not_found("unreadable", "I couldn't read the rate schedule reliably, so I won't give a figure.")
        except (UnsupportedClaim, TypeError, ValueError) as exc:
            return unsupported(f"I can't calculate claim {no} automatically yet: {exc}. The claims desk will confirm "
                               "the amount.", "unsupported:items")
        facts.update({"wording": c8.version, "vehicle_age_months": age, "payable": result.payable,
                      "parts_after_depreciation": str(result.parts_after_depreciation), "labour": result.labour})
        answer = (f"LaneSure's payable amount on claim {no} is {format_inr(result.payable)} under {wording_label(c8)} "
                  f"({c8.locator}): parts after depreciation {format_inr(result.parts_after_depreciation)}, plus labour "
                  f"{format_inr(result.labour)}, less the compulsory deductible {format_inr(compulsory)} and the "
                  f"voluntary deductible {format_inr(voluntary)}.")
        stored = claim.get("payable_amount")
        if isinstance(stored, int) and abs(stored - result.payable) > 1:
            answer += (f" Note: LaneSure's record shows {format_inr(stored)} for this claim, which differs from the "
                       "wording calculation; the claims desk should review it.")
            facts["stored_payable_differs"] = True
        tables = ["claims", "claim_items", "policies"]
        return WorkerResult("answered", answer, result.payable, [c8.citation, sched_a.citation, sched_b.citation],
                            tables, requires_document=True, reason="computed", facts=facts)

    @staticmethod
    def _outside_v1(claim: dict, policy: dict) -> str | None:
        if (claim.get("cause") or "").lower() != "collision":
            return "flood and other non-collision causes need exclusion and add-on checks"
        if (policy.get("addons") or "").strip():
            return "add-on covers (Nil Depreciation, Consumables, Engine Protect) need their own rules"
        if not isinstance(policy.get("engine_cc"), int) or not isinstance(policy.get("idv"), int):
            return "the policy record is missing engine capacity or IDV"
        return None

    # ------------------------------------------------------------------------------------------ rates
    def _rate(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        if plan.topic == "depreciation_rate" and plan.scope.material is None:
            return clarify("Which kind of part do you mean: plastic, rubber, fibreglass, glass, metal, or tyres and "
                           "batteries?", "material_missing")
        resolved = resolve_policy_start(ctx, plan)
        if isinstance(resolved, WorkerResult):
            return resolved
        start, policy, claim = resolved
        locator = "Schedule A" if plan.topic == "depreciation_rate" else "Schedule B"
        try:
            chunk = ctx.clause("policy_wording", locator, policy_start=start)
        except EvidenceUnavailable as err:
            return not_found(err)
        mismatch = check_version_label(chunk, policy)
        if mismatch:
            return mismatch
        tables = [t for t, row in (("claims", claim), ("policies", policy)) if row is not None]
        try:
            if plan.topic == "depreciation_rate":
                table = parse_schedule_a(chunk.text)
                material = plan.scope.material
                age = None
                if material == "metal":
                    loss = parse_day((claim or {}).get("loss_date"))
                    registered = parse_day((policy or {}).get("registration_date"))
                    if not (loss and registered):
                        return clarify("Metal parts depreciate by the car's age at the date of loss. Which claim do "
                                       "you mean?", "metal_age_missing")
                    age = completed_months(registered, loss)
                rate = table.rate_for(material, age)
                value = format_pct(rate)
                answer = (f"Depreciation on {material} parts is {value} under {wording_label(chunk)}, {chunk.locator}"
                          f"{f' (car {age} completed months old at the loss)' if age is not None else ''}. Labour is "
                          "never depreciated.")
                return WorkerResult("answered", answer, value, [chunk.citation], tables, requires_document=True,
                                    reason="rate", facts={"wording": chunk.version})
            engine = (policy or {}).get("engine_cc")
            if not isinstance(engine, int):
                return clarify("The compulsory deductible depends on engine size. Which policy do you mean?", "engine_missing")
            amount = parse_schedule_b(chunk.text).for_engine(engine)
            answer = (f"The compulsory deductible is {format_inr(amount)} for a {engine:,} cc car under "
                      f"{wording_label(chunk)}, {chunk.locator}.")
            return WorkerResult("answered", answer, amount, [chunk.citation], tables, requires_document=True,
                                reason="deductible", facts={"wording": chunk.version})
        except ScheduleParseError:
            return not_found("unreadable", "I couldn't read the rate schedule reliably, so I won't give a figure.")
        except UnsupportedClaim as exc:
            return unsupported(f"I can't give that rate: {exc}.", "unsupported:rate")
