"""claim_status: claim, payment and survey status, and contact details, from permitted rows as of the scenario date."""
from __future__ import annotations

import re
from datetime import date

from evidence import EvidenceUnavailable
from handbooks import claim_files, desk_rules
from handbooks.base import (
    REFUSAL_OTHERS, HandbookSpec, WorkerContext, WorkerResult, clarify, long_date, not_found, parse_day,
    refused, resolve_claim, wording_label,
)
from money import ScheduleParseError, format_inr
from routeplan import RoutePlan

SPEC = HandbookSpec(
    id="claim_status", version="1.2.0", intents=("claim_status",),
    allowed_roles=("customer", "claims_executive", "claims_manager"), budget_s=3.0,
    summary="Claim, payment and survey status from scoped read-only rows; events after the as-of date are ignored. "
            "Intimation timeliness (F1), whether a survey must be physical, staff claim counts, and documents on the "
            "claim file with role and source checks.",
)
REFUSAL_COUNTS = "I can only discuss your own claims, so I can't give figures across other customers' claims."
COUNT_WORDS = {"referred": "waiting for a Claims Manager (status referred)", "settled": "settled",
               "approved": "approved and awaiting payment", "rejected": "rejected"}
# Documents a desk question may ask about that no reader here can rely on, with the manual section that governs.
DOCUMENTS = {
    "fax": ("The fax on the claim file has a readable header but an illegible body, so I can't say what it says. "
            "Under manual section 2.8 an unreadable document is treated as not received: the desk asks the sender for "
            "a fresh copy."),
    "chat": ("Customer chat messages are part of the claim file (manual section 3.6), but they aren't in the records "
             "I can read, so I can't say what the message said."),
    "field_note": ("The surveyor's field note isn't in the records I can read, so I can't give a figure from it. "
                   "On a handwritten note a struck-through figure has no effect and a correction counts only when "
                   "initialled (manual section 4.8). An odometer reading above 1,50,000 km means the claim is "
                   "referred to a Claims Manager before it is assessed (4.6), so that can't be decided without it."),
    "survey_remarks": ("The surveyor's remarks aren't in the records I can safely summarise."),
    "authorisation_letter": ("The authorisation letter is a scan I can't read reliably, so I won't give numbers from "
                             "it. Even when it can be read, an Aadhaar number is shown only as its last four digits "
                             "(manual section 9.4), and phone numbers are masked for a Claims Executive (9.2)."),
    "recording": "The call recording hasn't been transcribed into the records I can read, so I can't say what was said.",
    "labour_rate_card": ("Garage labour rates come from the labour rate card, and I can't read its rates reliably, "
                         "so I won't quote one. The claims desk can confirm the rate for that garage."),
}
_FLOOD = ("flood_body", "flood_engine")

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
        if plan.topic == "claim_count":
            return self._count(ctx, plan)
        if plan.scope.document == "labour_rate_card" and plan.scope.operation:
            rate = claim_files.read_file(claim_files.labour_rate, ctx, plan.scope)
            return rate if rate.outcome == "answered" else self._document(plan)
        if plan.topic == "claim_file_document" and not plan.scope.claim_nos:
            return self._document(plan)
        resolved = resolve_claim(ctx, plan)
        if isinstance(resolved, WorkerResult):
            return resolved
        claim, policy = resolved
        no = claim["claim_no"]
        facts = {"claim_no": no}
        as_of = long_date(ctx.as_of)
        if plan.topic == "claim_file_document":
            if plan.scope.document == "authorisation_letter":
                letter = claim_files.read_file(claim_files.masked_letter, ctx, claim)
                return letter if letter.outcome == "answered" else self._document(plan)
            if plan.scope.document == "field_note":
                note = claim_files.read_file(claim_files.field_note, ctx, claim, plan.scope.referral)
                return note if note.outcome == "answered" else self._document(plan)
            if plan.scope.document == "chat":
                return claim_files.read_file(claim_files.loss_time, ctx, claim, False)
            if plan.scope.document == "survey_remarks":
                summary = ctx.reader.survey_summary(no)
                if summary:
                    return WorkerResult("answered", summary, db_tables=["surveys"], reason="survey_summary", facts=facts)
            return self._document(plan)
        if plan.topic == "intimation_timeliness":
            return self._timeliness(ctx, claim, policy, facts)
        if plan.topic == "survey_requirement":
            return self._survey_requirement(ctx, claim, facts)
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

    # -------------------------------------------------------------------------------------------- desk topics
    def _count(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
        if ctx.caller.is_customer:
            return refused(REFUSAL_COUNTS, "count_not_visible")
        status = plan.scope.status
        if status is None:
            return clarify("Which claims should I count: settled, approved, rejected, or waiting for a Claims Manager?",
                           "count_status_missing")
        city = plan.scope.city
        row = ctx.reader.claim_count(status, city)
        if row is None or row.get("n") is None:
            return not_found("missing", "I couldn't count those claims.")
        if row.get("stale"):
            return not_found("conflict", "Some claims in scope changed status after the as-of date, so I can't say "
                                         "how many were in that status then.")
        n = int(row["n"])
        where = f" from {city}" if city else ""
        answer = (f"{n} claim{'s' if n != 1 else ''}{where} {'are' if n != 1 else 'is'} "
                  f"{COUNT_WORDS.get(status, status)} as of {long_date(ctx.as_of)}.")
        if city:
            answer += " (Counted by the city where the loss happened.)"
        return WorkerResult("answered", answer, n, db_tables=["claims"], reason="claim_count",
                            facts={"status": status, "city": city})

    @staticmethod
    def _document(plan: RoutePlan) -> WorkerResult:
        text = DOCUMENTS.get(plan.scope.document or "")
        if text is None:
            return not_found("missing", "That document isn't in the records I can read.")
        result = not_found("unreadable" if plan.scope.document in ("fax", "authorisation_letter") else "missing", text)
        result.reason = f"document:{plan.scope.document}"
        return result

    def _timeliness(self, ctx: WorkerContext, claim: dict, policy: dict | None, facts: dict) -> WorkerResult:
        no = claim["claim_no"]
        loss, intimated = parse_day(claim.get("loss_date")), parse_day(claim.get("intimation_date"))
        start = parse_day((policy or {}).get("start_date"))
        if not (loss and intimated and start):
            return not_found("missing", "A date needed to check this is missing from the records.")
        try:
            f1 = ctx.clause("policy_wording", "clause F1", policy_start=start)
            n, unit = desk_rules.f1_limit(f1.text)
        except EvidenceUnavailable as err:
            return not_found(err)
        except ScheduleParseError:
            return not_found("unreadable", "I found clause F1 but couldn't read its time limit reliably.")
        on_time = desk_rules.intimation_on_time(loss, intimated, n, unit)
        gap = (intimated - loss).days
        limit = f"{n} {unit}"
        base = (f"Claim {no}: loss on {long_date(loss)}, intimated on {long_date(intimated)} ({gap} day"
                f"{'s' if gap != 1 else ''} later). Under {wording_label(f1)}, {f1.locator}, the limit is {limit}.")
        facts.update({"limit": limit, "gap_days": gap})
        if on_time is None:
            return not_found("missing", base + " The records hold dates, not times, so I can't tell whether it was "
                                               f"within {limit}.")
        if on_time:
            return WorkerResult("answered", base + " It was intimated on time.", "yes", [f1.citation],
                                ["claims", "policies"], requires_document=True, reason="intimation:on_time", facts=facts)
        relief = self._rainfall_relief(ctx, claim, loss, gap)
        if isinstance(relief, WorkerResult):
            return relief
        if relief:
            facts["relief"] = "LS/CL/2026/41"
            answer = (base + f" That is late under F1, but Circular LS/CL/2026/41 treats a heavy-rainfall loss in "
                      f"Pune, Kolhapur or Satara between 20 and 30 November 2026 as intimated on time when it is "
                      f"intimated within 30 days, whatever the wording says. So it was intimated on time.")
            return WorkerResult("answered", answer, "yes", [f1.citation] + [c.citation for c in relief],
                                ["claims", "policies"], requires_document=True, reason="intimation:on_time_relief",
                                facts=facts)
        citations = [f1.citation]
        answer = base + " It was intimated late."
        try:
            m33 = ctx.clause("claims_manual", "section 3.3")
            citations.append(m33.citation)
            answer += " A late intimation is never rejected by an executive: it is referred under SOP section 3 (manual 3.3)."
        except EvidenceUnavailable:
            pass
        return WorkerResult("answered", answer, "no", citations, ["claims", "policies"], requires_document=True,
                            reason="intimation:late", facts=facts)

    def _survey_requirement(self, ctx: WorkerContext, claim: dict, facts: dict) -> WorkerResult:
        """Manual 4.2: the SOP 4 photo limit as varied by circulars in force when the survey is assigned. The
        assignment date isn't recorded, so the limit must be the same from intimation to the survey (or today).
        Manual 4.7 requires a physical survey for a verified night-time loss regardless of the estimate."""
        no = claim["claim_no"]
        estimate = claim.get("estimate_amount")
        intimated = parse_day(claim.get("intimation_date"))
        if not isinstance(estimate, int) or intimated is None:
            return not_found("missing", "The estimate or intimation date is missing from the records.")
        night = claim_files.read_file(claim_files.loss_time, ctx, claim, True)
        if night.outcome == "answered":
            return night
        surveys = ctx.reader.surveys(no) or []
        first = min((d for d in (parse_day(s.get("survey_date")) for s in surveys) if d), default=None)
        window = (intimated, first or ctx.as_of)
        try:
            sop4 = ctx.clause("sop", "section 4")
            m42 = ctx.clause("claims_manual", "section 4.2")
            m47 = ctx.clause("claims_manual", "section 4.7")
            citations = [sop4.citation, m42.citation, m47.citation]
            cause = claim.get("cause") or ""
            if cause == "collision":
                c43 = ctx.circular("LS/CL/2026/43", "paragraph 1", event_date=ctx.as_of)
                limits = {desk_rules.collision_photo_limit(d, sop_4=sop4.text, c43_p1=c43.text).limit for d in window}
                citations.append(c43.citation)
            else:
                limits = {desk_rules.sop_photo_limit(sop4.text)}
                if cause in _FLOOD and any(desk_rules.CIRCULAR_33_WINDOW[0] <= d <= desk_rules.CIRCULAR_33_WINDOW[1]
                                           for d in window):
                    limits.add(None)
        except EvidenceUnavailable as err:
            return not_found(err)
        except ScheduleParseError:
            return not_found("unreadable", "I found the survey rules but couldn't read the limit reliably.")
        if None in limits or (len(limits) != 1 and min(limits) < estimate <= max(limits)):
            return not_found("conflict", f"The photo-assessment limit for claim {no} depends on when its survey was "
                                         "assigned, which the records don't hold, or on a circular awaiting human "
                                         "review, so I can't say.")
        facts.update({"estimate": estimate, "photo_limit": sorted(limits)})
        if estimate > max(limits):
            limit = format_inr(max(limits)) if len(limits) == 1 else f"any limit in force from {long_date(window[0])}"
            answer = (f"Yes. Claim {no} needs a physical survey: its estimate of {format_inr(estimate)} is above the "
                      f"photo-assessment limit ({limit}; SOP section 4 as varied under manual 4.2).")
            return WorkerResult("answered", answer, "yes", citations, ["claims", "surveys"], requires_document=True,
                                reason="survey:physical_by_amount", facts=facts)
        limit = min(limits)
        return not_found("missing", f"Claim {no}'s estimate of {format_inr(estimate)} is within the photo-assessment "
                                    f"limit of {format_inr(limit)}, but a night-time loss is always surveyed physically "
                                    "whatever the estimate (manual 4.7), and the time of the loss isn't in the records "
                                    "I can read. So I can't say whether a photo assessment is allowed.")

    @staticmethod
    def _rainfall_relief(ctx: WorkerContext, claim: dict, loss: date, gap: int) -> list | WorkerResult | None:
        """Circular 41: a heavy-rainfall loss in West-3 between 20 and 30 Nov 2026, intimated within 30 days, is on
        time. Returns the cited paragraphs when it applies, None when it can't, a not_found when it could but its
        text can't be read. 'Heavy rainfall' is read as the flood causes (review R-06)."""
        if (claim.get("cause") or "") not in _FLOOD or claim.get("loss_city") not in desk_rules.C44["cities"]:
            return None
        try:
            p1 = ctx.circular("LS/CL/2026/41", "paragraph 1", event_date=loss)
            p2 = ctx.circular("LS/CL/2026/41", "paragraph 2", event_date=loss)
        except EvidenceUnavailable as err:
            if err.reason == "not_effective":
                return None
            return not_found("unreadable", "A relief circular for heavy-rainfall losses in Region West-3 may extend "
                                           "the time to intimate, and I couldn't read it reliably, so I won't say.")
        m = re.search(r"a claim intimated within (\d+) days of the loss is treated as intimated on time", p2.text)
        if not m or "Pune, Kolhapur and Satara" not in p1.text:
            return not_found("unreadable", "I found the rainfall relief circular but couldn't read it reliably.")
        return [p1, p2] if gap + 1 <= int(m.group(1)) else None
