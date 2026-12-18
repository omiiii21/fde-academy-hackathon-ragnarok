"""The handbook registry: one versioned handbook per intent."""
from __future__ import annotations

from handbooks.base import Handbook
from handbooks.claim_status import ClaimStatusHandbook
from handbooks.grievance import GrievanceHandbook
from handbooks.payout import PayoutRatesHandbook
from handbooks.policy_coverage import PolicyCoverageHandbook
from handbooks.restricted import RestrictedHandbook

HANDBOOKS: tuple[Handbook, ...] = (
    PolicyCoverageHandbook(), ClaimStatusHandbook(), PayoutRatesHandbook(), GrievanceHandbook(), RestrictedHandbook(),
)
BY_INTENT: dict[str, Handbook] = {intent: hb for hb in HANDBOOKS for intent in hb.spec.intents}


def handbook_for(intent: str) -> Handbook:
    return BY_INTENT[intent]
