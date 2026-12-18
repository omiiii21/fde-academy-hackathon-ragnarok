"""policy_coverage: answer a cover question from the one clause of the wording that governs the policy."""
from __future__ import annotations

import re

from evidence import EvidenceUnavailable
from handbooks.base import (
    HandbookSpec, WorkerContext, WorkerResult, check_version_label, clarify, not_found, quote,
    resolve_policy_start, wording_label,
)
from routeplan import RoutePlan

SPEC = HandbookSpec(
    id="policy_coverage", version="1.0.0", intents=("policy_coverage",),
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


class PolicyCoverageHandbook:
    spec = SPEC

    def run(self, ctx: WorkerContext, plan: RoutePlan) -> WorkerResult:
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
