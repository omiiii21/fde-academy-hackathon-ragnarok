"""RoutePlan: the one typed shape every planner returns (rules, or a model through the inference adapter).

A planner emits intent, topic and scope only. It never answers, never decides access, never picks evidence
and never does arithmetic: the handbooks (workers) own all of that. Version bumps follow docs/app/ROUTEPLAN.md.
"""
from __future__ import annotations

import re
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
        "ncb_after_claim", "general",
    ),
    "claim_status": ("claim_status", "payment_status", "payment_date", "survey_status", "contact_details"),
    "payout": ("claim_payout",),
    "rate_lookup": ("depreciation_rate", "compulsory_deductible"),
    "grievance": ("grievance_status", "grievance_acknowledgement", "grievance_resolution", "grievance_escalation"),
    "restricted": ("fraud_flag", "siu_report"),
    "action_request": ("none",),
    "out_of_scope": ("none",),
    "unknown": ("none",),
}
ALL_TOPICS: tuple[str, ...] = tuple(sorted({t for ts in TOPICS_BY_INTENT.values() for t in ts}))

Topic = Literal[
    "intimation_deadline", "settlement_time", "physical_survey_threshold", "cashless_network",
    "depreciation_rule", "consumables", "total_loss", "payout_order", "engine_water_damage",
    "ncb_after_claim", "general", "claim_status", "payment_status", "payment_date", "survey_status", "contact_details",
    "claim_payout", "depreciation_rate", "compulsory_deductible", "grievance_status",
    "grievance_acknowledgement", "grievance_resolution", "grievance_escalation", "fraud_flag",
    "siu_report", "none",
]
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
