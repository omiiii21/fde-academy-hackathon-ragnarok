"""payout_rates: own-damage payout under the governing wording, and depreciation / compulsory deductible rates.

Every figure comes from code: rates and limits parsed from the cited clauses of the governing wording and the
add-on wording, amounts from permitted claim rows, arithmetic in money.py. A stored payable is never an input.

Order for a payout (handbook 2.1.0):
  1. one claim the caller may see (authorize() already ran); rejected pays nil; only conditional illustrations before assessment;
  2. the governing wording by policy commencement date (A1, A2), with C8 and Schedules A/B from that one file;
  3. cover: the cause must be a peril in C1 of that wording. Flood engine damage is excluded by E4 when the car was
     driven or cranked in water, unless Engine Protect (P1) is in force; the records don't say whether it was,
     so without Engine Protect there is no figure;
  4. the scoped payout gate (payout_gate.py): records, parts register, bulletins and circulars for this claim;
  5. clause C7: all parts, consumables and labour before depreciation, compared with the IDV ("exceeds", so the
     threshold itself stays on a repair basis). A constructive total loss pays the IDV less both deductibles;
  6. otherwise clause C8 on a repair basis, with Nil Depreciation (N1-N5) and consumables (C4, C4A, K1, K2)
     applied only when the policy record lists the add-on and its conditions are met.
Anything unresolved is not_found or unsupported with a plain reason, never a guess.
"""
from __future__ import annotations

from datetime import date

from evidence import EvidenceChunk, EvidenceUnavailable, check_time_bound_exceptions
from handbooks import desk_rules
from handbooks.base import (
    HandbookSpec, WorkerContext, WorkerResult, check_version_label, clarify, long_date, not_found, parse_day,
    refused, resolve_claim, resolve_policy_start, unsupported, wording_label,
)
from money import (
    ScheduleParseError, UnsupportedClaim, completed_months, compute_repair_payout, constructive_total_loss_payout,
    exceeds_total_loss_share, format_inr, format_pct, is_consumable, parse_c4a_cap, parse_c7, parse_schedule_a,
    parse_schedule_b,
)
from payout_gate import ASSESSED_STATUSES, SLICE_ADDONS, ClaimFacts, GateResult
from routeplan import RoutePlan

SPEC = HandbookSpec(
    id="payout_rates", version="2.1.0", intents=("payout", "rate_lookup"),
    allowed_roles=("customer", "claims_executive", "claims_manager"), budget_s=8.0,
    summary="Own-damage payout per clauses C1, E4, C7, C8, C4/C4A and the add-on wording; rate lookups.",
)
PAYOUT_TOPICS = ("depreciation", "deductible", "payout", "consumables", "total_loss")
REVIEW = "It needs review by the claims desk."
# claims.cause value -> the words of clause C1 that cover it. Checked against the selected clause text at run time.
C1_PERILS = {
    "collision": "accident by external means",
    "flood_body": "flood",
    "flood_engine": "flood",
}
ADDON_NAMES = {"ZD": "Nil Depreciation", "CON": "Consumables", "EP": "Engine Protect"}
GATE_OUTSIDE = {
    "cause": "the recorded cause isn't one I can match to the cover in clause C1",
    "addons": "the policy lists an add-on code I don't recognise",
    "wording_version": "the governing wording version isn't one I can check",
    "item_action": "only replaced parts are supported",
}
GATE_CONFLICT = {
    "material_group_mismatch": "a part's recorded material group doesn't match LaneSure's Surveyor Guidelines, and the "
                               "group decides its depreciation",
    "loss_outside_policy_period": "the loss date in LaneSure's records falls outside the policy period",
}
GATE_UNVERIFIED = {
    "part_not_in_register": "a part on this claim isn't in LaneSure's reviewed parts register, so I can't confirm its "
                            "depreciation group",
    "material_register_not_in_force": "the claim was surveyed before the parts register I can check against took effect",
    "no_survey_on_record": "there is no survey on record for this claim",
}


def _addon_codes(policy: dict) -> list[str]:
    return [c.strip() for c in (policy.get("addons") or "").split(",") if c.strip()]


class PayoutRatesHandbook:
    spec = SPEC

    def run(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        if plan.intent == "rate_lookup":
            return self._rate(ctx, plan)
        if plan.topic == "approval_authority":
            return self._authority(ctx, plan)
        return self._payout(ctx, plan)

    # ------------------------------------------------------------------------------------------ approval authority
    def _authority(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        """Manual 8.1-8.3 and SOP 5: authority follows the payable amount (not the estimate), as varied by a circular
        in force for the region; every constructive total loss goes to the Head of Claims. The amount is computed
        here exactly as for a payout question; if it can't be, neither can the authority."""
        if ctx.caller.is_customer:
            return refused("Who approves a claim inside LaneSure is a desk matter. I can tell you your claim's status "
                           "or what LaneSure pays on it.", "authority_staff_only")
        result = self._payout(ctx, plan)
        no = (result.facts or {}).get("claim_no")
        if result.reason == "not_assessed":
            out = not_found("missing", f"Approval authority depends on the payable amount, not the estimate (manual "
                                       f"8.2), and claim {no} hasn't been assessed yet, so there is no amount to "
                                       "decide it by.")
            out.reason = "authority:not_assessed"
            return out
        if result.reason == "rejected":
            return WorkerResult("answered", f"Claim {no} was rejected, so there is no payable amount to approve.",
                                "none", db_tables=["claims"], reason="authority:rejected", facts=result.facts)
        if result.outcome != "answered" or not isinstance(result.value, int):
            return result
        amount = result.value
        total_loss = result.facts.get("basis") == "constructive_total_loss"
        claim = ctx.reader.claim(no) or {}
        intimated = parse_day(claim.get("intimation_date"))
        status = (claim.get("status") or "").lower()
        if status == "assessed":
            window = (ctx.as_of, ctx.as_of)  # approval is still to come
        else:
            surveyed = [d for d in (parse_day(s.get("survey_date")) for s in ctx.reader.surveys(no) or []) if d]
            paid = [d for d in (parse_day(p.get("paid_on")) for p in ctx.reader.payments(no) or []) if d]
            window = (min(surveyed) if surveyed else intimated or ctx.as_of, min(paid) if paid else ctx.as_of)
        try:
            sop5 = ctx.clause("sop", "section 5")
            m82 = ctx.clause("claims_manual", "section 8.2")
            extra = [ctx.clause("claims_manual", "section 8.3")] if total_loss else []
            bands = desk_rules.sop_authority(sop5.text)
        except EvidenceUnavailable as err:
            return not_found(err)
        except ScheduleParseError:
            return not_found("unreadable", "I found SOP section 5 but couldn't read the approval limits reliably.")
        cause, city = claim.get("cause") or "", claim.get("loss_city")
        c44_bands, c44_cited = None, []
        if not total_loss and desk_rules.circular_44_reach(cause, city, intimated, window) != "no":
            try:
                c44_cited = [ctx.circular("LS/CL/2026/44", f"paragraph {n}", event_date=intimated) for n in (1, 2)]
                c44_bands = desk_rules.circular_44_bands(c44_cited[1].text)
            except (EvidenceUnavailable, ScheduleParseError):
                c44_bands, c44_cited = None, []
        roles = desk_rules.approval_authorities(amount, total_loss=total_loss, sop=bands, cause=cause, city=city,
                                                intimated=intimated, approval=window, c44=c44_bands)
        facts = dict(result.facts, authority=sorted(roles))
        if len(roles) != 1:
            out = not_found("conflict", f"The payable amount on claim {no} is {format_inr(amount)}, but a circular for "
                                        "the region that may vary the approval limits for flood claims awaits a human "
                                        "check, and the readings give different approvers, so I won't name one. "
                                        f"{REVIEW}")
            out.reason, out.facts = "authority:conflict", facts
            return out
        role = roles.pop()
        by_c44 = c44_bands is not None and desk_rules.circular_44_reach(cause, city, intimated, window) == "sure"
        if total_loss:
            why = ("it is a constructive total loss, and every constructive total loss goes to the Head of Claims "
                   "(SOP section 5, manual 8.3)")
        elif by_c44:
            why = (f"authority is decided by the payable amount, not the estimate (manual 8.2), and for a West-3 flood "
                   f"claim intimated on {long_date(intimated)} Circular LS/CL/2026/44 lets a Claims Executive approve "
                   f"up to {format_inr(c44_bands.executive)} and a Claims Manager up to "
                   f"{format_inr(c44_bands.manager)} (read from the printed page; the scan's text layer misreads the "
                   "executive limit)")
        else:
            why = (f"authority is decided by the payable amount, not the estimate (manual 8.2), and SOP section 5 lets "
                   f"a Claims Executive approve up to {format_inr(bands.executive)} and a Claims Manager up to "
                   f"{format_inr(bands.manager)}")
        if by_c44:
            extra = extra + c44_cited
        facts["basis_authority"] = "circular_44" if by_c44 else ("total_loss" if total_loss else "sop_5")
        answer = (f"{role[0].upper()}{role[1:]} holds the authority on claim {no}. Its payable amount is "
                  f"{format_inr(amount)}, and {why}. No one can approve a claim through this assistant.")
        citations = [sop5.citation, m82.citation] + [c.citation for c in extra] + list(result.citations)
        return WorkerResult("answered", answer, role.replace("a ", "", 1).replace("the ", "", 1), 
                            list(dict.fromkeys(citations)), result.db_tables, requires_document=True,
                            reason="authority", facts=facts)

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
        illustrative = (status == "surveyed" and plan.topic == "claim_payout"
                        and plan.scope.conditional_calculation and ctx.payout_authority is not None)
        if illustrative and (claim.get("cause") != "collision" or claim.get("payable_amount") is not None):
            return unsupported("I need a verified assessment before quoting a figure.", "not_assessed")
        if illustrative:
            facts["conditional_calculation"] = True
        if status not in ASSESSED_STATUSES and not illustrative:
            return WorkerResult("unsupported", f"Claim {no} hasn't reached the assessed stage yet (its status is "
                                f"'{status or 'unknown'}'), so LaneSure hasn't agreed an amount. I won't estimate one "
                                "before the parts and labour are agreed.", None, reason="not_assessed", facts=facts)
        start, loss, registered = (parse_day(policy.get("start_date")), parse_day(claim.get("loss_date")),
                                   parse_day(policy.get("registration_date")))
        if not (start and loss and registered):
            return not_found("missing", "A date needed for this calculation is missing from the records.")
        try:
            c8 = ctx.clause("policy_wording", "clause C8", policy_start=start)
            sched_a = schedule_a_for(ctx, start)
            sched_b = ctx.clause("policy_wording", "Schedule B", policy_start=start)
        except EvidenceUnavailable as err:
            return not_found(err)
        if len({c8.source_id, sched_b.source_id}) != 1 or (sched_a.family == "policy_wording"
                                                            and sched_a.source_id != c8.source_id):
            return not_found("conflict")
        mismatch = check_version_label(c8, policy)
        if mismatch:
            return mismatch
        engine_cc, idv = policy.get("engine_cc"), policy.get("idv")
        if not isinstance(engine_cc, int) or not isinstance(idv, int) or idv <= 0:
            return not_found("missing", f"The policy record for claim {no} is missing its IDV or engine capacity, "
                                        "which the calculation needs, so I won't give a figure.")
        codes = _addon_codes(policy)
        unknown = sorted(set(codes) - SLICE_ADDONS)
        if unknown or len(codes) != len(set(codes)):
            return unsupported(f"I can't calculate claim {no} automatically: the policy lists an add-on I don't "
                               "recognise. The claims desk will confirm the amount.", "unsupported:addons")
        items = ctx.reader.claim_items(no) or []
        cited: list[EvidenceChunk] = []
        cover = self._cover(ctx, claim, start, c8, codes, items, cited)
        if cover is not None:
            return cover
        blocked = self._time_bound(ctx, claim, policy, c8, start, loss, items, facts)
        if blocked is not None:
            return blocked
        try:
            compulsory = parse_schedule_b(sched_b.text).for_engine(engine_cc)
            voluntary = int(policy.get("voluntary_deductible") or 0)
            c7 = ctx.clause("policy_wording", "clause C7", policy_start=start)
            if c7.source_id != c8.source_id:
                return not_found("conflict")
            rule = parse_c7(c7.text)
            for item in items:
                is_consumable(item)  # raises on an inconsistent consumable line before anything is summed
            gross = sum(int(i.get("part_cost") or 0) + int(i.get("labour_cost") or 0) for i in items)
            over = exceeds_total_loss_share(gross, idv, rule)
            estimate = claim.get("estimate_amount")
            if isinstance(estimate, int) and exceeds_total_loss_share(estimate, idv, rule) != over:
                return not_found("conflict", f"For claim {no}, the assessed parts, consumables and labour and the "
                                             "garage estimate fall on different sides of the constructive total loss "
                                             f"test in clause C7, so I won't pick one. {REVIEW}")
            if illustrative and (over or estimate != gross):
                return not_found("conflict", "I need verified repair lines matching the estimate for an illustration.")
            if over:
                return self._total_loss(no, status, claim, c7, sched_b, idv, gross, compulsory, voluntary, rule, facts)
            return self._repair(ctx, no, status, claim, policy, c8, sched_a, sched_b, start, loss, registered, codes,
                                items, compulsory, voluntary, cited, facts)
        except EvidenceUnavailable as err:
            return not_found(err)
        except ScheduleParseError:
            return not_found("unreadable", "I couldn't read a rate, limit or threshold in the wording reliably, so I "
                                           "won't give a figure.")
        except (UnsupportedClaim, TypeError, ValueError) as exc:
            return unsupported(f"I can't calculate claim {no} automatically yet: {exc}. The claims desk will confirm "
                               "the amount.", "unsupported:items")

    def _cover(self, ctx: WorkerContext, claim: dict, start: date, c8: EvidenceChunk, codes: list[str],
               items: list[dict], cited: list[EvidenceChunk]) -> WorkerResult | None:
        """Is the loss covered at all (C1), and does E4 take engine water damage out (unless Engine Protect)?"""
        no, cause = claim["claim_no"], (claim.get("cause") or "").lower()
        peril = C1_PERILS.get(cause)
        if peril is None:
            return unsupported(f"I can't calculate claim {no} automatically: its recorded cause isn't one I can match "
                               "to the cover in clause C1 of the wording. The claims desk will confirm the amount.",
                               "unsupported:cause")
        try:
            c1 = ctx.clause("policy_wording", "clause C1", policy_start=start)
        except EvidenceUnavailable as err:
            return not_found(err)
        if c1.source_id != c8.source_id or peril not in " ".join(c1.text.split()):
            return not_found("conflict", f"I can't confirm from clause C1 that the cause recorded on claim {no} is "
                                         f"covered, so I won't give a figure. {REVIEW}")
        engine_lines = [i for i in items if (i.get("category") or "").lower() == "engine"]
        if cause == "collision":
            return None
        cited.append(c1)
        if cause == "flood_body":
            if engine_lines:
                return not_found("conflict", f"Claim {no} is recorded as flood damage to the body but lists engine "
                                             f"parts, so I won't pick which applies. {REVIEW}")
            return None
        # flood_engine: E4 excludes water damage to the engine when the car was driven or cranked in water,
        # unless Engine Protect is in force; P1 removes E4 for the engine and P2 keeps depreciation and deductibles.
        try:
            e4 = ctx.clause("policy_wording", "clause E4", policy_start=start)
        except EvidenceUnavailable as err:
            return not_found(err)
        if "EP" not in codes:
            return not_found("missing", f"Claim {no} is for water damage to the engine. Under {wording_label(e4)}, "
                                        f"{e4.locator}, that is excluded when the car was driven or cranked in water, "
                                        "unless Engine Protect is in force, and this policy has no Engine Protect. "
                                        "Whether the engine was driven or cranked in water isn't in the records I can "
                                        f"rely on, so I won't give a figure. {REVIEW}")
        try:
            p1 = ctx.clause("addon_wording", "clause P1", policy_start=start)
            p2 = ctx.clause("addon_wording", "clause P2", policy_start=start)
        except EvidenceUnavailable as err:
            return not_found(err)
        if "removes exception E4" not in " ".join(p1.text.split()):
            return not_found("unreadable", "I couldn't confirm the Engine Protect wording, so I won't give a figure.")
        cited.extend([e4, p1, p2])
        return None

    @staticmethod
    def _phrase(no: str, status: str, amount: str, detail: str, approver: str | None = None) -> str:
        if status == "surveyed":
            return (f"If all listed items are agreed and approved unchanged, claim {no} would work out to {amount} "
                    f"{detail} This is an illustration only. Assessment and approval are still pending.")
        if status == "assessed":  # manual 1.2 and Annexure D: an assessed amount is not a promise of payment
            who = f" by {approver}" if approver else ""
            return (f"The assessed amount on claim {no} is {amount}, subject to approval{who}, {detail} It isn't "
                    "approved yet, so this is not a promise of payment.")
        if status == "approved":
            return f"LaneSure's payable amount on claim {no} is {amount} {detail} It is approved and payment is pending."
        return f"LaneSure's payable amount on claim {no} is {amount} {detail} LaneSure's records show it as settled."

    @staticmethod
    def _stored_note(claim: dict, payable: int, facts: dict) -> str:
        stored = claim.get("payable_amount")  # compared only, never used as an input
        if isinstance(stored, int) and abs(stored - payable) > 1:
            facts["stored_payable_differs"] = True
            return (f" Note: LaneSure's record shows {format_inr(stored)} for this claim, which differs from the "
                    "wording calculation; the claims desk should review it.")
        return ""

    def _total_loss(self, no, status, claim, c7, sched_b, idv, gross, compulsory, voluntary, rule, facts) -> WorkerResult:
        payable = constructive_total_loss_payout(idv, compulsory, voluntary)
        share = f"{(rule.share * 100).normalize():f}%"
        facts.update({"wording": c7.version, "basis": "constructive_total_loss", "payable": payable})
        detail = (f"under {wording_label(c7)} ({c7.locator}): the parts, consumables and labour before depreciation, "
                  f"{format_inr(gross)}, exceed {share} of the IDV of {format_inr(idv)}, so it is settled as a "
                  f"constructive total loss: the IDV less the compulsory deductible {format_inr(compulsory)} and the "
                  f"voluntary deductible {format_inr(voluntary)}, with the salvage passing to LaneSure.")
        answer = self._phrase(no, status, format_inr(payable), detail, approver="the Head of Claims")
        answer += self._stored_note(claim, payable, facts)
        return WorkerResult("answered", answer, payable, [c7.citation, sched_b.citation], ["claims", "claim_items",
                            "policies"], requires_document=True, reason="computed:total_loss", facts=facts)

    def _repair(self, ctx, no, status, claim, policy, c8, sched_a, sched_b, start, loss, registered, codes, items,
                compulsory, voluntary, cited, facts) -> WorkerResult:
        dep = parse_schedule_a(sched_a.text)
        age = completed_months(registered, loss)
        tables = ["claims", "claim_items", "policies"]
        nil_dep = False
        notes: list[str] = []
        if "ZD" in codes:
            n_clauses = [ctx.clause("addon_wording", f"clause {c}", policy_start=start) for c in ("N1", "N2", "N3", "N4", "N5")]
            # N4: "not more than 5 years old on the policy start date". "Years old" is undefined in the wording, so it
            # takes its ordinary meaning, completed years (a car of 5 years 11 months is 5 years old); B5's completed
            # months define vehicle age for depreciation only. A car 6 or more completed years old fails closed.
            if completed_months(registered, start) // 12 > 5:
                return not_found("conflict", f"The policy on claim {no} lists Nil Depreciation, but the car was more "
                                             "than 5 years old on the policy start date, which add-on clause N4 doesn't "
                                             f"allow. I won't pick which record is right. {REVIEW}")
            rank = self._nil_dep_rank(ctx, claim)
            if rank is None or (rank[0] <= 2) != (rank[1] <= 2):
                return not_found("conflict", f"I can't tell where claim {no} falls in the order of intimation on its "
                                             "policy (two claims share a date), and Nil Depreciation covers only the "
                                             f"first two (add-on clause N3), so I won't guess. {REVIEW}")
            nil_dep = rank[1] <= 2
            place = f"claim {rank[0]}" if rank[0] == rank[1] else f"one of claims {rank[0]} to {rank[1]}"
            facts["nil_dep_place"] = list(rank)
            cited.extend(n_clauses if nil_dep else [n_clauses[2]])
            notes.append(f"Nil Depreciation applies as this is {place} on the policy in its policy year (N3); tyres, "
                         "tubes and batteries are still depreciated (N2), and both deductibles still apply (N5)."
                         if nil_dep else
                         f"Nil Depreciation does not apply: this is {place} on the policy in its policy year, and "
                         "N3 covers only the first two, so Schedule A applies in full.")
        consumable_rule, cap = "unsupported", None
        if any(is_consumable(i) for i in items):
            if "CON" in codes:
                c4a = ctx.clause("policy_wording", "clause C4A", policy_start=start)
                if c4a.source_id != c8.source_id:
                    return not_found("conflict")
                cap = parse_c4a_cap(c4a.text)
                cited.extend([c4a, ctx.clause("addon_wording", "clause K1", policy_start=start),
                              ctx.clause("addon_wording", "clause K2", policy_start=start)])
                consumable_rule = "covered"
            else:
                c4 = ctx.clause("policy_wording", "clause C4", policy_start=start)
                if c4.source_id != c8.source_id:
                    return not_found("conflict")
                cited.append(c4)
                consumable_rule = "excluded"
        result = compute_repair_payout(items, depreciation=dep, vehicle_age_months=age,
                                       compulsory_deductible=compulsory, voluntary_deductible=voluntary,
                                       nil_depreciation=nil_dep, consumables=consumable_rule, consumables_cap=cap)
        if result.half_rupee_tie:
            return not_found("conflict", "This works out to exactly half a rupee, and clause C8 says 'nearest rupee' "
                                         f"without saying which way a half goes, so I won't pick one. {REVIEW}")
        if consumable_rule == "covered":
            limit = "in full" if cap is None else f"up to {format_inr(cap)} per claim"
            notes.append(f"Consumables of {format_inr(result.consumables_claimed)} are paid {limit} under the "
                         f"Consumables add-on (C4A, K1, K2): {format_inr(result.consumables_paid)}.")
        elif consumable_rule == "excluded":
            notes.append(f"Consumables of {format_inr(result.consumables_claimed)} are not paid: the policy has no "
                         "Consumables add-on (C4).")
        if any(c.locator == "clause P1" for c in cited):
            notes.append("Engine Protect covers the water damage to the engine (P1), with depreciation and deductibles "
                         "applied as in the wording (P2).")
        facts.update({"wording": c8.version, "vehicle_age_months": age, "payable": result.payable, "basis": "repair",
                      "nil_depreciation": nil_dep, "consumables_paid": result.consumables_paid,
                      "parts_after_depreciation": str(result.parts_after_depreciation), "labour": result.labour})
        plus = f", plus consumables {format_inr(result.consumables_paid)}" if consumable_rule == "covered" else ""
        detail = (f"under {wording_label(c8)} ({c8.locator}): parts after depreciation "
                  f"{format_inr(result.parts_after_depreciation)}, plus labour {format_inr(result.labour)}{plus}, less the "
                  f"compulsory deductible {format_inr(compulsory)} and the voluntary deductible {format_inr(voluntary)}.")
        answer = self._phrase(no, status, format_inr(result.payable), detail)
        if facts.get("no_current_survey"):
            answer += " The status says surveyed, but no survey is dated on or before the reporting date."
        if notes:
            answer += " " + " ".join(notes)
        answer += self._stored_note(claim, result.payable, facts)
        citations = [c8.citation, sched_a.citation, sched_b.citation] + [c.citation for c in cited]
        return WorkerResult("answered", answer, result.payable, list(dict.fromkeys(citations)),
                            list(dict.fromkeys(tables)), requires_document=True, reason="computed", facts=facts)

    @staticmethod
    def _nil_dep_rank(ctx: WorkerContext, claim: dict) -> tuple[int, int] | None:
        """Add-on N3: this claim's possible places (earliest, latest) among the policy's own-damage intimations in the
        policy year, oldest first, whatever their status, not counting rejected claims. A same-day intimation widens
        the range; the caller fails closed when the range straddles the second claim. None when a date is missing."""
        rows = ctx.reader.policy_claim_order(claim["policy_no"]) or []
        mine = parse_day(claim.get("intimation_date"))
        if mine is None:
            return None
        before = same_day = 0
        for row in rows:
            if row["claim_no"] == claim["claim_no"] or (row.get("status") or "").lower() == "rejected":
                continue
            day = parse_day(row.get("intimation_date"))
            if day is None:
                return None
            if day < mine:
                before += 1
            elif day == mine:
                same_day += 1
        return before + 1, before + 1 + same_day

    def _time_bound(self, ctx: WorkerContext, claim: dict, policy: dict, c8: EvidenceChunk, start, loss,
                    items: list[dict], facts: dict) -> WorkerResult | None:
        """Could a circular or bulletin change this amount? Scoped gate first; the store-wide check runs when there
        is no gate, or alongside it when the store itself indexes exceptions. Anything unresolved fails closed."""
        no = claim["claim_no"]
        authority = ctx.payout_authority
        if authority is not None:
            ctx.check_deadline()
            survey_days = [parse_day(s.get("survey_date")) for s in ctx.reader.surveys(no) or []]
            if facts.get("conditional_calculation") and not any(survey_days):
                facts["no_current_survey"] = True
            payment_days = (parse_day(p.get("paid_on")) for p in ctx.reader.payments(no) or [])
            gate = authority.check(ClaimFacts(
                conditional_calculation=facts.get("conditional_calculation", False),
                cause=claim.get("cause") or "", loss_city=claim.get("loss_city"),
                status=(claim.get("status") or "").lower(), addons=policy.get("addons") or "",
                wording_version=c8.version, policy_start=start, policy_end=parse_day(policy.get("end_date")),
                loss_date=loss, intimation_date=parse_day(claim.get("intimation_date")),
                survey_dates=tuple(d for d in survey_days if d), payment_dates=tuple(d for d in payment_days if d),
                items=tuple(items), as_of=ctx.as_of, fraud_flag=ctx.reader.fraud_flag_for_gate(no),
            ))
            facts["gate"] = gate.code
            if not gate.clear:
                return self._gate_refusal(no, gate, ctx.caller.is_manager)
            facts["procedural_circulars"] = list(gate.procedural)
            facts["procedural_unreviewed_scans"] = list(gate.unreviewed_procedural)
        if authority is None or ctx.evidence.exceptions_indexed:
            check = check_time_bound_exceptions(ctx.evidence, event_date=loss, topics=PAYOUT_TOPICS, role=ctx.caller.role)
            if check.status != "none":
                return not_found("unreadable" if check.status == "unverified" else "conflict",
                                 "A time-bound circular or bulletin may change this amount and I couldn't verify it, "
                                 f"so I won't give a figure. {REVIEW}")
        return None

    @staticmethod
    def _gate_refusal(no: str, gate: GateResult, is_manager: bool) -> WorkerResult:
        if gate.code == "under_manager_review":
            # SOP 7 and manual 10.3: only a manager hears about the flag; everyone else gets the review wording.
            text = (f"Claim {no} carries a fraud flag and may be with the SIU. SIU findings are restricted and I don't "
                    "open them, so I won't give a figure. It needs a manager's review." if is_manager else
                    f"Claim {no} is under review by a manager, so I won't give a figure yet.")
            result = not_found("unreadable", text)
            result.reason = "evidence:unverified:under_manager_review"
            return result
        if gate.status == "outside_slice":
            why = GATE_OUTSIDE.get(gate.code, "this kind of claim isn't covered yet")
            return unsupported(f"I can't calculate claim {no} automatically yet: {why}. The claims desk will confirm "
                               "the amount.", f"unsupported:{gate.code}")
        if gate.status == "not_assessed":
            return WorkerResult("unsupported", f"Claim {no} hasn't reached the assessed stage yet, so LaneSure hasn't "
                                "agreed an amount.", None, reason="not_assessed")
        if gate.status == "conflict":
            why = GATE_CONFLICT.get(gate.code, "LaneSure's records for this claim don't fit together")
            result = not_found("conflict", f"I won't give a figure for claim {no}: {why}. {REVIEW}")
        else:
            why = GATE_UNVERIFIED.get(gate.code, "a circular, bulletin or register that could change this amount "
                                                 "couldn't be verified")
            result = not_found("unreadable", f"I won't give a figure for claim {no}: {why}. {REVIEW}")
        result.reason = f"evidence:{gate.status}:{gate.code}"
        return result

    # ------------------------------------------------------------------------------------------ rates
    def _rate(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        if plan.topic == "depreciation_rate" and plan.scope.material is None:
            return clarify("Which kind of part do you mean: plastic, rubber, fibreglass, glass, metal, or tyres and "
                           "batteries?", "material_missing")
        if plan.topic == "compulsory_deductible" and plan.scope.subject == "electric_vehicle":
            return not_found("missing", "Schedule B of every LaneSure wording sets the compulsory deductible by engine "
                                        "capacity in cc (up to 1,500 cc, or above). A fully electric car has no engine "
                                        "capacity in cc, and the wording doesn't say which band applies, so I won't "
                                        "guess. It needs a ruling from the claims desk.")
        resolved = resolve_policy_start(ctx, plan)
        if isinstance(resolved, WorkerResult):
            if resolved.reason == "policy_missing" and plan.topic == "depreciation_rate" \
                    and plan.scope.material != "metal":
                return self._rate_if_every_wording_agrees(ctx, plan, resolved)
            return resolved
        start, policy, claim = resolved
        locator = "Schedule A" if plan.topic == "depreciation_rate" else "Schedule B"
        try:
            chunk = (schedule_a_for(ctx, start) if locator == "Schedule A"
                     else ctx.clause("policy_wording", locator, policy_start=start))
        except EvidenceUnavailable as err:
            return not_found(err)
        mismatch = check_version_label(chunk, policy) if chunk.family == "policy_wording" else None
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
                where = (f"Rate Card Addendum {chunk.version}, which replaces Schedule A for policies starting on or "
                         f"after {long_date(chunk.valid_from)}" if chunk.family == "rate_addendum"
                         else f"{wording_label(chunk)}, {chunk.locator}")
                answer = (f"Depreciation on {material} parts is {value} under {where}"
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

    def _rate_if_every_wording_agrees(self, ctx: WorkerContext, plan: RoutePlan, fallback: WorkerResult) -> WorkerResult:
        """No policy, version or date given: answer only when every wording that governs a live policy today gives
        the same rate for this material (so the choice can't change the answer); otherwise ask which policy."""
        material = plan.scope.material
        starts = sorted({c.valid_from for c in ctx.evidence.by_family("policy_wording")
                         if c.locator == "Schedule A" and c.valid_from is not None and c.valid_from <= ctx.as_of})
        try:
            chunks = [ctx.clause("policy_wording", "Schedule A", policy_start=d) for d in starts]
            rates = {parse_schedule_a(c.text).rate_for(material, None) for c in chunks}
        except (EvidenceUnavailable, ScheduleParseError, UnsupportedClaim):
            return fallback
        if len(chunks) < 2 or len(rates) != 1:
            return fallback
        value = format_pct(rates.pop())
        versions = ", ".join(c.version.lstrip("v") for c in chunks)
        answer = (f"Depreciation on a replaced {material} part is {value} under Schedule A of every wording version in "
                  f"force (versions {versions}), so it doesn't depend on which one governs the policy. Labour is never "
                  "depreciated.")
        return WorkerResult("answered", answer, value, [c.citation for c in chunks], requires_document=True,
                            reason="rate_all_wordings")


def schedule_a_for(ctx: WorkerContext, start: date) -> EvidenceChunk:
    """Schedule A for a policy start date: an approved rate card addendum in force for that start date replaces the
    wording's schedule (RC-2027-01 from 1 January 2027); otherwise the governing wording's own Schedule A. An
    addendum that is effective but can't be trusted fails closed rather than falling back."""
    try:
        return ctx.clause("rate_addendum", "Revised Schedule A", policy_start=start)
    except EvidenceUnavailable as err:
        if err.reason not in ("missing", "not_effective"):
            raise
    return ctx.clause("policy_wording", "Schedule A", policy_start=start)
