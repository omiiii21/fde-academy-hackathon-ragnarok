"""RoutePlan: the one typed shape every planner returns (rules, or a model through the inference adapter).

A planner emits intent, topic and scope only. It never answers, never decides access, never picks evidence
and never does arithmetic: the handbooks (workers) own all of that. Version bumps follow docs/app/ROUTEPLAN.md.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACT_VERSION = "1"

Intent = Literal[
    "policy_coverage", "claim_status", "payout", "rate_lookup", "grievance",
    "restricted", "action_request", "out_of_scope", "unknown",
]

TOPICS_BY_INTENT: dict[str, tuple[str, ...]] = {
    "policy_coverage": (
        "intimation_deadline", "settlement_time", "physical_survey_threshold", "cashless_network",
        "depreciation_rule", "consumables", "total_loss", "payout_order", "engine_water_damage",
        "ncb_after_claim", "nil_depreciation", "engine_protect_cap", "towing_limit", "lost_rc", "customer_updates",
        "photo_assessment_limit", "general",
    ),
    "claim_status": ("claim_status", "payment_status", "payment_date", "survey_status", "contact_details",
                     "intimation_timeliness", "survey_requirement", "claim_file_document", "claim_count"),
    "payout": ("claim_payout", "approval_authority"),
    "rate_lookup": ("depreciation_rate", "compulsory_deductible"),
    "grievance": ("grievance_status", "grievance_acknowledgement", "grievance_resolution", "grievance_escalation",
                  "legal_advice"),
    "restricted": ("fraud_flag", "siu_report"),
    "action_request": ("none",),
    "out_of_scope": ("none",),
    "unknown": ("none",),
}
ALL_TOPICS: tuple[str, ...] = tuple(sorted({t for ts in TOPICS_BY_INTENT.values() for t in ts}))

Topic = Literal[
    "intimation_deadline", "settlement_time", "physical_survey_threshold", "cashless_network",
    "depreciation_rule", "consumables", "total_loss", "payout_order", "engine_water_damage",
    "ncb_after_claim", "nil_depreciation", "engine_protect_cap", "towing_limit", "lost_rc", "customer_updates",
    "photo_assessment_limit", "general", "claim_status", "payment_status", "payment_date", "survey_status",
    "contact_details", "intimation_timeliness", "survey_requirement", "claim_file_document", "claim_count",
    "claim_payout", "approval_authority", "depreciation_rate", "compulsory_deductible", "grievance_status",
    "grievance_acknowledgement", "grievance_resolution", "grievance_escalation", "legal_advice", "fraud_flag",
    "siu_report", "none",
]
Document = Literal["fax", "chat", "field_note", "authorisation_letter", "survey_remarks", "recording", "labour_rate_card"]
Subject = Literal["electric_vehicle", "aadhaar"]
Material = Literal["plastic", "rubber", "nylon", "fibreglass", "glass", "metal", "tyre", "tube", "battery"]
MissingField = Literal["claim_no", "policy_no", "grievance_id", "material", "topic"]
PlannerName = Literal["rules", "glm", "minimax", "fake"]

ID_PATTERNS: dict[str, re.Pattern[str]] = {
    "claim_nos": re.compile(r"\bCL-\d{2}-\d{7}\b"),
    "policy_nos": re.compile(r"\bLS-PC-\d{2}-\d{6}\b"),
    "customer_ids": re.compile(r"\bCU-\d{4,8}\b"),
    "grievance_ids": re.compile(r"\bGR-\d{5}\b"),
}


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    claim_nos: tuple[str, ...] = ()
    policy_nos: tuple[str, ...] = ()
    customer_ids: tuple[str, ...] = ()
    grievance_ids: tuple[str, ...] = ()
    wording_version: Literal["v3", "v4", "v5"] | None = None
    material: Material | None = None
    # Extracted locally from the caller's own words, never by a model. Facts about a hypothetical, not identifiers.
    policy_start: date | None = None          # "a policy that started on 16 December 2026", "starts today"
    amount_inr: int | None = None             # "consumables worth Rs 6,800"
    city: str | None = None                   # "inside Mumbai city", "near Pune"
    status: Literal["referred", "settled", "approved", "assessed", "surveyed", "intimated", "rejected"] | None = None
    document: Document | None = None          # a claim-file item named in the question
    subject: Subject | None = None
    written_authority: bool = False
    referral: bool = False
    rejection_question: bool = False
    operation: Literal["painting", "denting", "bumper refit", "windshield fitting", "wheel alignment",
                       "engine overhaul labour"] | None = None
    conditional_calculation: bool = False
    rate_requested: bool = False
    court_filing: bool = False
    ncb_slab_question: bool = False
    hospitalisation: bool = False
    today: bool = False                       # "current", "today", "now": the handbook reads it as the as-of date
    on_date: date | None = None               # "on 20 August 2026": the day the question is about
    garage_id: str | None = Field(default=None, pattern=r"^G-\d{3}$")  # "garage G-185"

    @model_validator(mode="after")
    def _ids_well_formed(self) -> "Scope":
        for field, pattern in ID_PATTERNS.items():
            for value in getattr(self, field):
                if not pattern.fullmatch(value):
                    raise ValueError(f"malformed {field} entry")
        return self

    def all_ids(self) -> set[str]:
        return {*self.claim_nos, *self.policy_nos, *self.customer_ids, *self.grievance_ids}


class RoutePlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["1"]
    intent: Intent
    topic: Topic
    scope: Scope = Scope()
    missing_fields: tuple[MissingField, ...] = ()
    planner: PlannerName
    confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _topic_fits_intent(self) -> "RoutePlan":
        if self.topic not in TOPICS_BY_INTENT[self.intent]:
            raise ValueError("topic does not belong to intent")
        return self


class PlanInvalid(ValueError):
    """A plan that fails validation. The service falls back; it never guesses."""


def check_ids_grounded(plan: RoutePlan, question: str, known_refs: set[str]) -> None:
    """Every ID in the plan must appear verbatim in the question or in the caller's own conversation memory."""
    for ref in plan.scope.all_ids():
        if ref not in question and ref not in known_refs:
            raise PlanInvalid("plan contains an ID the caller did not supply")
