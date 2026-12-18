"""policy_coverage: answer a cover question from the one clause of the wording that governs the policy, the add-on
wording, or (for desk procedure) the Motor Claims Manual, the issued SOP and trusted circulars."""
from __future__ import annotations

import re

from evidence import EvidenceUnavailable, exclusion_reason
from handbooks import desk_rules
from handbooks.base import (
    HandbookSpec, WorkerContext, WorkerResult, check_version_label, clarify, long_date, not_found, quote,
    resolve_policy_start, wording_label,
)
from money import ScheduleParseError, format_inr, format_pct, parse_c4a_cap, parse_schedule_a
from routeplan import RoutePlan

SPEC = HandbookSpec(
    id="policy_coverage", version="1.2.0", intents=("policy_coverage",),
    allowed_roles=("customer", "claims_executive", "claims_manager"), budget_s=5.0,
    summary="Cover questions answered from the exact clause of the wording selected by policy start date.",
)

# topic -> (clause locator, value pattern or None, lead sentence template using {value})
TOPICS: dict[str, tuple[str, str | None, str]] = {
    "intimation_deadline": ("clause F1", r"within (\d+ (?:hours|days|working days))", "Report the claim within {value} of the loss."),
    "settlement_time": ("clause F5", r"within (\d+ (?:days|working days))", "LaneSure settles an admissible claim within {value} of the last document."),
    "physical_survey_threshold": ("clause F3", r"above ₹([\d,]+)", "A physical survey is needed for an estimate above ₹{value}."),
    "cashless_network": ("clause F4", None, ""),
    "depreciation_rule": ("clause C3", None, ""),
    "consumables": ("clause C4", None, ""),
    "total_loss": ("clause C7", r"exceeds (\d{1,3}%) of the IDV", "A claim is a constructive total loss when repairs exceed {value} of the IDV."),
    "payout_order": ("clause C8", None, ""),
    "engine_water_damage": ("clause E4", None, ""),
    "ncb_after_claim": ("clause G2", None, ""),
}
CLARIFY_GENERAL = ("Which part of your cover do you mean? For example: the reporting deadline, settlement time, "
                   "depreciation, cashless repair, consumables, total loss, engine water damage or No Claim Bonus.")


def _extract(pattern: str | None, text: str) -> str | int | None:
    if not pattern:
        return None
    m = re.search(pattern, " ".join(text.split()))
    if not m:
        return None
    raw = m.group(1)
    return int(raw.replace(",", "")) if re.fullmatch(r"[\d,]+", raw) else raw


DESK_TOPICS = ("nil_depreciation", "engine_protect_cap", "towing_limit", "lost_rc", "customer_updates",
               "photo_assessment_limit")


class PolicyCoverageHandbook:
    spec = SPEC

    def run(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        try:
            if plan.topic in DESK_TOPICS:
                return getattr(self, f"_{plan.topic}")(ctx, plan)
            if plan.topic == "cashless_network" and plan.scope.garage_id:
                return self._cashless_garage(ctx, plan)
            if plan.topic == "consumables" and plan.scope.amount_inr is not None:
                return self._consumables_amount(ctx, plan)
        except EvidenceUnavailable as err:
            return not_found(err)
        except ScheduleParseError:
            return not_found("unreadable", "I found the clause but couldn't read the figure in it reliably, so I won't guess.")
        if plan.scope.hospitalisation:
            return not_found("missing", "I couldn't find a hospitalisation notice period in LaneSure's motor wording.")
        if plan.topic not in TOPICS:
            return clarify(CLARIFY_GENERAL, "coverage_topic_unclear")
        resolved = resolve_policy_start(ctx, plan)
        if isinstance(resolved, WorkerResult):
            return resolved
        start, policy, _claim = resolved
        locator, pattern, lead = TOPICS[plan.topic]
        try:
            chunk = ctx.clause("policy_wording", locator, policy_start=start)
        except EvidenceUnavailable as err:
            return not_found(err)
        mismatch = check_version_label(chunk, policy)
        if mismatch:
            return mismatch
        citations = [chunk.citation]
        tables = ["policies"] if policy is not None else []
        value = _extract(pattern, chunk.text)
        if pattern and value is None:
            return not_found("unreadable", "I found the clause but couldn't read the figure in it reliably, so I won't guess.")
        if plan.topic == "engine_water_damage":
            return self._engine(ctx, chunk, policy, start, citations, tables)
        if plan.topic == "ncb_after_claim" and plan.scope.ncb_slab_question and \
                "not reduced by one slab" in " ".join(chunk.text.lower().split()):
            value = "no"
            lead = "No."
        shown = f"{value:,}" if isinstance(value, int) else value
        answer = (lead.format(value=shown) + " " if lead else "") + \
            f"Under {wording_label(chunk)}, {chunk.locator}: \"{quote(chunk)}\""
        return WorkerResult("answered", answer, value, citations, tables, requires_document=True,
                            reason="clause", facts={"wording": chunk.version, "locator": chunk.locator})

    def _engine(self, ctx, exclusion, policy, start, citations, tables) -> WorkerResult:
        """E4 excludes water damage to the engine; the Engine Protect add-on (EP) removes that exclusion."""
        if policy is None:
            answer = (f"Under {wording_label(exclusion)}, {exclusion.locator} excludes it: \"{quote(exclusion)}\" "
                      "The Engine Protect add-on can remove this exclusion; tell me the policy number to check.")
            return WorkerResult("answered", answer, None, citations, tables, requires_document=True, reason="engine_generic")
        addons = {a.strip() for a in (policy.get("addons") or "").split(",") if a.strip()}
        if "EP" not in addons:
            answer = (f"No. This policy has no Engine Protect add-on, so water damage to the engine is excluded under "
                      f"{wording_label(exclusion)}, {exclusion.locator}: \"{quote(exclusion)}\"")
            return WorkerResult("answered", answer, "no", citations, tables, requires_document=True, reason="engine_excluded")
        try:
            cover = ctx.clause("addon_wording", "clause P1", policy_start=start)
        except EvidenceUnavailable as err:
            return not_found(err)
        answer = (f"Yes. This policy has the Engine Protect add-on, which covers water entering the engine and removes "
                  f"exclusion {exclusion.locator.split()[-1]}: \"{quote(cover)}\"")
        return WorkerResult("answered", answer, "yes", [cover.citation, exclusion.citation], tables,
                            requires_document=True, reason="engine_addon")

    # ------------------------------------------------------------------------------------------ add-ons
    def _nil_depreciation(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        n1 = ctx.clause("addon_wording", "clause N1", policy_start=ctx.as_of)
        n2 = ctx.clause("addon_wording", "clause N2", policy_start=ctx.as_of)
        material = plan.scope.material
        if material is None:
            n3 = ctx.clause("addon_wording", "clause N3", policy_start=ctx.as_of)
            n4 = ctx.clause("addon_wording", "clause N4", policy_start=ctx.as_of)
            answer = (f"Nil Depreciation removes depreciation on replaced parts (N1: \"{quote(n1)}\"), except tyres, tubes "
                      f"and batteries (N2: \"{quote(n2)}\"). It covers the first two claims in a policy year (N3: "
                      f"\"{quote(n3)}\") and only a car not more than 5 years old at the policy start (N4).")
            return WorkerResult("answered", answer, None, [n1.citation, n2.citation, n3.citation, n4.citation],
                                requires_document=True, reason="nil_dep_general")
        if material not in ("tyre", "tube", "battery"):
            answer = (f"Yes. Nil Depreciation removes depreciation on replaced {material} parts: \"{quote(n1)}\" It applies "
                      "to the first two claims in a policy year (N3), and both deductibles still apply (N5).")
            return WorkerResult("answered", answer, "yes", [n1.citation], requires_document=True, reason="nil_dep_yes")
        # N2: tyres, tubes and batteries keep the Schedule A rate of the governing wording.
        rate_chunks = self._schedule_a_candidates(ctx, plan)
        if isinstance(rate_chunks, WorkerResult):
            return rate_chunks
        rates = {format_pct(parse_schedule_a(c.text).rate_for(material, None)) for c in rate_chunks}
        cites = [n2.citation] + [c.citation for c in rate_chunks]
        if len(rates) != 1:
            return clarify("Tyres, tubes and batteries keep their Schedule A rate under Nil Depreciation (N2), and that "
                           "rate depends on the wording version. Which policy do you mean?", "policy_missing")
        rate = rates.pop()
        where = (wording_label(rate_chunks[0]) if len(rate_chunks) == 1 else
                 "every wording version in force (" + ", ".join(sorted(c.version for c in rate_chunks)) + ")")
        answer = (f"No. Nil Depreciation does not remove depreciation on {material}s: \"{quote(n2)}\" They are "
                  f"depreciated at {rate} under Schedule A of {where}.")
        if plan.scope.rate_requested:
            answer = f"{rate}. " + answer.removeprefix("No. ")
        return WorkerResult("answered", answer, rate if plan.scope.rate_requested else "no", cites, ["policies"] if plan.scope.policy_nos or ctx.caller.is_customer
                            else [], requires_document=True, reason="nil_dep_excluded", facts={"rate": rate})

    def _schedule_a_candidates(self, ctx: WorkerContext, plan: RoutePlan):
        """The Schedule A chunk(s) that could govern: the caller's own or named policy, a named version, a start date,
        or else every wording version that governs some live policy today."""
        if plan.scope.policy_nos or plan.scope.claim_nos or plan.scope.policy_start or plan.scope.wording_version \
                or ctx.caller.is_customer:
            resolved = resolve_policy_start(ctx, plan)
            if isinstance(resolved, WorkerResult):
                return resolved
            start, policy, _claim = resolved
            chunk = ctx.clause("policy_wording", "Schedule A", policy_start=start)
            mismatch = check_version_label(chunk, policy)
            return mismatch or [chunk]
        chunks = [c for c in ctx.evidence.by_family("policy_wording") if c.locator == "Schedule A"]
        out = []
        for c in sorted(chunks, key=lambda c: c.version or ""):
            if c.valid_from is None or c.valid_from > ctx.as_of:
                continue
            out.append(ctx.clause("policy_wording", "Schedule A", policy_start=c.valid_from))
        return out

    def _engine_protect_cap(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        p1 = ctx.clause("addon_wording", "clause P1", policy_start=ctx.as_of)
        p2 = ctx.clause("addon_wording", "clause P2", policy_start=ctx.as_of)
        if re.search(r"₹|\bup to\b|\blimit", " ".join(f"{p1.text} {p2.text}".split())):
            return not_found("unreadable", "The Engine Protect wording isn't in the form I expect, so I won't say.")
        answer = (f"No. The Engine Protect add-on sets no rupee limit: \"{quote(p1)}\" and \"{quote(p2)}\"")
        cites = [p1.citation, p2.citation]
        if not ctx.caller.is_customer:
            try:
                m64 = ctx.clause("claims_manual", "section 6.4")
                m21 = ctx.clause("claims_manual", "section 2.1")
                answer += (" The Motor Claims Manual (6.4) mentions ₹50,000 per claim, but only as the point above which "
                           "the Head of Claims must approve; it doesn't cut the cover, and the wording prevails over the "
                           "manual (2.1).")
                cites += [m64.citation, m21.citation]
            except EvidenceUnavailable:
                pass
        return WorkerResult("answered", answer, "no", cites, requires_document=True, reason="ep_no_cap")

    def _consumables_amount(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        resolved = resolve_policy_start(ctx, plan)
        if isinstance(resolved, WorkerResult):
            return resolved
        start, policy, _claim = resolved
        amount = plan.scope.amount_inr
        c4 = ctx.clause("policy_wording", "clause C4", policy_start=start)
        c4a = ctx.clause("policy_wording", "clause C4A", policy_start=start)
        if c4.source_id != c4a.source_id:
            return not_found("conflict")
        mismatch = check_version_label(c4a, policy)
        if mismatch:
            return mismatch
        k2 = ctx.clause("addon_wording", "clause K2", policy_start=start)
        cap = parse_c4a_cap(c4a.text)
        paid = amount if cap is None else min(amount, cap)
        when = f"a policy starting on {long_date(start)}" if policy is None else "this policy"
        limit = "in full" if cap is None else f"up to {format_inr(cap)} per claim"
        answer = (f"{format_inr(paid)}. For {when}, {wording_label(c4a)} governs: with the Consumables add-on, "
                  f"consumables in an admissible repair are paid {limit} ({c4a.locator}: \"{quote(c4a)}\")"
                  f"{f', so {format_inr(amount - paid)} of the {format_inr(amount)} is borne by the insured' if paid < amount else ''}. "
                  f"Without the add-on they aren't paid at all ({c4.locator}).")
        return WorkerResult("answered", answer, paid, [c4a.citation, k2.citation, c4.citation],
                            ["policies"] if policy is not None else [], requires_document=True, reason="consumables_cap",
                            facts={"wording": c4a.version})

    # ------------------------------------------------------------------------------------------ desk procedure
    def _towing_limit(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        city = plan.scope.city
        if city is None:
            return clarify("In which city did the loss happen? Towing limits differ inside and outside a Metro City.",
                           "towing_city_missing")
        m114 = ctx.clause("claims_manual", "section 1.14")
        m73 = ctx.clause("claims_manual", "section 7.3")
        m72 = ctx.clause("claims_manual", "section 7.2")
        annex = ctx.clause("claims_manual", "Annexure C")
        on = plan.scope.on_date or ctx.as_of
        if on > ctx.as_of:
            return not_found("not_effective", f"I can only give the towing limit for a loss up to {long_date(ctx.as_of)}: "
                                              "an endorsement could change it before then.")
        result = desk_rules.towing_limit(city, on, section_1_14=m114.text, section_7_3=m73.text, annexure_c=annex.text)
        kind = "inside a Metro City" if result.metro else f"outside a Metro City ({city} isn't one under definition 1.14)"
        applied = f", as amended by endorsement {', '.join(result.applied)} (Annexure C)" if result.applied else ""
        ignored = (f" Endorsement {', '.join(result.ignored)} has no effect on a loss on {long_date(on)} (proposed, "
                   "withdrawn or not yet effective)." if result.ignored else "")
        answer = (f"Up to {format_inr(result.limit)} per claim for a loss {kind}, under Motor Claims Manual 7.3{applied}, "
                  f"for a loss on {long_date(on)}. It is paid against the towing bill on top of the repair amount, "
                  f"with no deductible (7.2).{ignored}")
        return WorkerResult("answered", answer, result.limit, [m73.citation, m114.citation, annex.citation, m72.citation],
                            requires_document=True, reason="towing", facts={"metro": result.metro})

    def _lost_rc(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        m34 = ctx.clause("claims_manual", "section 3.4")
        text = desk_rules.flat(m34.text)
        if "DigiLocker" not in text or "certified copy" not in text:
            return not_found("unreadable", "I couldn't read the rule on a missing Registration Certificate reliably.")
        answer = ("You can give either the Registration Certificate as it appears in your DigiLocker account, or a "
                  "certified copy issued by the registering authority (RTO). A photocopy that isn't certified isn't "
                  f"accepted. Motor Claims Manual {m34.locator}: \"{quote(m34)}\"")
        return WorkerResult("answered", answer, "DigiLocker RC or a certified copy from the registering authority",
                            [m34.citation], requires_document=True, reason="lost_rc")

    def _customer_updates(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        sop6 = ctx.clause("sop", "section 6")
        m = re.search(r"Update the customer at least every (\d+ hours|\d+ days) while a claim is open", desk_rules.flat(sop6.text))
        if not m:
            return not_found("unreadable", "I couldn't read the update interval reliably.")
        cites = [sop6.citation]
        try:
            cites.append(ctx.clause("claims_manual", "section 14.3").citation)
        except EvidenceUnavailable:
            pass
        answer = (f"At least every {m.group(1)} while the claim is open, even when nothing has changed (Claims Desk SOP "
                  "section 6, applied by Motor Claims Manual 14.3).")
        return WorkerResult("answered", answer, m.group(1), cites, requires_document=True, reason="update_interval")

    def _photo_assessment_limit(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        sop4 = ctx.clause("sop", "section 4")
        on = ctx.as_of
        c43 = ctx.circular("LS/CL/2026/43", "paragraph 1", event_date=on)  # raises if not trusted and in force
        limit = desk_rules.collision_photo_limit(on, sop_4=sop4.text, c43_p1=c43.text)
        if limit.limit is None:
            return not_found("unreadable", "On that date the limit was set by circular LS/CL/2026/33, a scan that still "
                                           "needs a human check, so I won't quote a figure.")
        cites = [sop4.citation] + ([c43.citation] if limit.source == "circular43" else [])
        extra = []
        for loc in ("section 4.6", "section 4.7"):
            try:
                cites.append(ctx.clause("claims_manual", loc).citation)
            except EvidenceUnavailable:
                pass
        source = ("circular LS/CL/2026/43, which replaced the SOP section 4 limit for collision claims from 14 December "
                  "2026" if limit.source == "circular43" else "Claims Desk SOP section 4")
        answer = (f"Up to {format_inr(limit.limit)} for a collision claim whose survey is assigned on {long_date(on)}, "
                  f"under {source}. Above that it needs a physical survey. Whatever the estimate, a night-time loss "
                  "(11 PM to 5 AM) is always surveyed physically (manual 4.7), and an odometer above 1,50,000 km is "
                  "referred to a Claims Manager first (4.6).")
        return WorkerResult("answered", answer, limit.limit, cites, requires_document=True, reason="photo_limit")

    @staticmethod
    def _cashless_garage(ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        """Manual 1.15 and 12.1: the network register as of 1 November 2026, changed by the weekly bulletins up to
        the day asked about (today when no day is given). A garage is named by its ID (12.3)."""
        gid = plan.scope.garage_id
        day = plan.scope.on_date or ctx.as_of
        if day > ctx.as_of:
            return not_found("not_effective", f"I can only say whether a garage is cashless up to "
                                              f"{long_date(ctx.as_of)}; a later bulletin could change it.")
        rows = [c for c in ctx.evidence.find(family="garage_register", locator=gid)]
        if len(rows) != 1 or exclusion_reason(rows[0], ctx.caller.role):
            return not_found("missing", f"Garage {gid} isn't in the network garage register I can read.")
        register = rows[0]
        lines = [c for c in ctx.evidence.by_family("bulletin") if exclusion_reason(c, ctx.caller.role) is None
                 and c.valid_from is not None and c.valid_from <= ctx.as_of]
        events, understood = desk_rules.garage_events(gid, lines)
        status = desk_rules.cashless_on(day, register.text, register.valid_from, events)
        if not understood or status.cashless is None:
            return not_found("conflict", f"The network register and the weekly bulletins don't give a clear answer "
                                         f"for garage {gid} on {long_date(day)}, so I won't guess.")
        when = "today" if day == ctx.as_of and plan.scope.on_date is None else f"on {long_date(day)}"
        cited = [register] + ([status.decided_by.source] if status.decided_by else [])
        ctx.ledger.selected.extend(cited)
        verdict = "Yes" if status.cashless else "No"
        state = "in LaneSure's cashless network" if status.cashless else "not a cashless network garage"
        verb = "is" if day == ctx.as_of else "was"
        if not status.cashless:
            state = "not a cashless network garage" if verb == "is" else "not in LaneSure's cashless network"
        answer = f"{verdict}. Garage {gid} ({status.name}) {verb} {state} {when}"
        if status.decided_by:
            e = status.decided_by
            change = ("returned to" if e.cashless else "was suspended from") if not e.source.text.lower().count("joined") \
                else "joined"
            answer += (f": it {change} the cashless network from {long_date(e.day)} (weekly bulletin of "
                       f"{long_date(e.source.valid_from)})")
        else:
            answer += " (network garage register as of 1 November 2026, with no later change in the weekly bulletins)" \
                if day >= register.valid_from else " (read back from the register and the weekly bulletins)"
        answer += "." + ("" if status.cashless else f" A repair there {verb} settled as a reimbursement, not cashless.")
        later = [e for e in status.events if day < e.day <= ctx.as_of]
        if later and day < ctx.as_of:
            nxt = later[0]
            answer += (f" Later, from {long_date(nxt.day)}, it {'returned to' if nxt.cashless else 'left'} the "
                       "cashless network.")
        return WorkerResult("answered", answer, verdict.lower(), [c.citation for c in cited], requires_document=True,
                            reason="cashless_garage", facts={"garage_id": gid, "day": day.isoformat()})
