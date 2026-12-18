"""Caller validation, authorization, masking and scoped reads.

IMPORTANT: this validates the caller context the benchmark harness sends ({"id", "role"}); it is NOT
production authentication. The harness asserts identity and role in the request body and API.md says to
treat the user as signed in. Anyone who can reach /ask can claim any customer ID. See docs/app/AUTH.md.

Order of checks in the service: validate caller -> authorize the plan's scope -> only then evidence, model
or worker access. Workers read through ScopedReader, which re-checks ownership on every content read.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from db import QUERY_TABLES, ReadOnlyDB
from routeplan import RoutePlan

ROLES = ("customer", "claims_executive", "claims_manager")
STAFF_ROLES = ("claims_executive", "claims_manager")
_CUSTOMER_ID = re.compile(r"CU-\d{4,8}")
_STAFF_ID = re.compile(r"ST-\d{3,6}")


@dataclass(frozen=True)
class Caller:
    id: str
    role: str

    @property
    def is_customer(self) -> bool:
        return self.role == "customer"

    @property
    def is_manager(self) -> bool:
        return self.role == "claims_manager"


class CallerRejected(Exception):
    """The caller context is malformed or inconsistent with the staff register. Never says which."""


def validate_caller(user_id: object, role: object, db: ReadOnlyDB) -> Caller:
    if not isinstance(user_id, str) or not isinstance(role, str) or role not in ROLES:
        raise CallerRejected("invalid caller context")
    uid = user_id.strip()
    if role == "customer":
        if not _CUSTOMER_ID.fullmatch(uid):
            raise CallerRejected("invalid caller context")
        return Caller(uid, role)
    if not _STAFF_ID.fullmatch(uid):
        raise CallerRejected("invalid caller context")
    registered = db.fetch_one("staff_role", staff_id=uid)
    # Fail closed: an unknown staff ID, or a claimed role that differs from the register, is rejected.
    if registered is None or registered["role"] != role:
        raise CallerRejected("invalid caller context")
    return Caller(uid, role)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str  # internal, for logs and traces only; never shown to the caller


def authorize(caller: Caller, plan: RoutePlan, db: ReadOnlyDB) -> Decision:
    """Decide before any retrieval or model access. A denial never reveals whether a record exists."""
    if plan.intent == "action_request":
        return Decision(False, "action_request")
    if plan.intent == "out_of_scope":
        return Decision(False, "out_of_scope")
    if plan.intent == "restricted" and not caller.is_manager:
        return Decision(False, "restricted_role")
    scope = plan.scope
    if caller.is_customer:
        if plan.intent == "restricted":
            return Decision(False, "restricted_role")
        if any(cid != caller.id for cid in scope.customer_ids):
            return Decision(False, "other_customer")
        checks = (
            [("claim_owner", {"claim_no": c}) for c in scope.claim_nos]
            + [("policy_owner", {"policy_no": p}) for p in scope.policy_nos]
            + [("grievance_owner", {"grievance_id": g}) for g in scope.grievance_ids]
        )
        for query, params in checks:
            owner = db.fetch_one(query, **params)
            if owner is None or owner["customer_id"] != caller.id:
                return Decision(False, "not_owner_or_missing")
    return Decision(True, "ok")


def mask_contact(value: object) -> str | None:
    if value is None:
        return None
    text = str(value)
    return "*" * max(len(text) - 4, 0) + text[-4:]


_HIDDEN: dict[str, dict[str, frozenset[str]]] = {
    "claims": {
        "customer": frozenset({"fraud_flag", "approver_id"}),
        "claims_executive": frozenset({"fraud_flag"}),
        "claims_manager": frozenset(),
    },
}


def project(table: str, row: dict, role: str, *, own_record: bool = False) -> dict:
    """Drop columns the role may not see and mask contact fields for executives."""
    hidden = _HIDDEN.get(table, {}).get(role, frozenset())
    out = {k: v for k, v in row.items() if k not in hidden}
    if table == "customers" and role == "claims_executive" and not own_record:
        for key in ("phone", "email"):
            if key in out:
                out[key] = mask_contact(out[key])
    return out


@dataclass
class ScopedReader:
    """The only way workers read the database. Every content read re-checks the caller's grant."""

    db: ReadOnlyDB
    caller: Caller
    as_of: date
    tables_read: set[str] = field(default_factory=set)
    row_locators: list[str] = field(default_factory=list)

    def _record(self, query: str, locator: str) -> None:
        self.tables_read.update(QUERY_TABLES[query])
        self.row_locators.append(locator)

    def _owns_claim(self, claim_no: str) -> bool:
        owner = self.db.fetch_one("claim_owner", claim_no=claim_no)
        return owner is not None and owner["customer_id"] == self.caller.id

    def _can_see_claim(self, claim_no: str) -> bool:
        return not self.caller.is_customer or self._owns_claim(claim_no)

    def claim(self, claim_no: str) -> dict | None:
        if not self._can_see_claim(claim_no):
            return None
        row = self.db.fetch_one("claim", claim_no=claim_no)
        if row is None:
            return None
        self._record("claim", f"claims:{claim_no}")
        return project("claims", row, self.caller.role)

    def policy(self, policy_no: str) -> dict | None:
        row = self.db.fetch_one("policy", policy_no=policy_no)
        if row is None or (self.caller.is_customer and row["customer_id"] != self.caller.id):
            return None
        self._record("policy", f"policies:{policy_no}")
        return project("policies", row, self.caller.role)

    def claim_items(self, claim_no: str) -> list[dict] | None:
        if not self._can_see_claim(claim_no):
            return None
        rows = self.db.fetch("claim_items", claim_no=claim_no)
        self._record("claim_items", f"claim_items:claim_no={claim_no}")
        return rows

    def payments(self, claim_no: str) -> list[dict] | None:
        if not self._can_see_claim(claim_no):
            return None
        rows = self.db.fetch("payments_as_of", claim_no=claim_no, as_of=self.as_of.isoformat())
        self._record("payments_as_of", f"payments:claim_no={claim_no}")
        return rows

    def surveys(self, claim_no: str) -> list[dict] | None:
        if not self._can_see_claim(claim_no):
            return None
        rows = self.db.fetch("surveys_as_of", claim_no=claim_no, as_of=self.as_of.isoformat())
        self._record("surveys_as_of", f"surveys:claim_no={claim_no}")
        return rows

    def delegated_status(self, no, policy, owner, delegate, phone):
        """Status-only projection after a signed, claim-specific grant. No general access is added."""
        if not self.caller.is_customer or not re.fullmatch(r"\d{10}", phone):
            return None
        identity = self.db.fetch_one("delegate_identity", customer_id=self.caller.id)
        if not identity or identity["full_name"] != delegate:
            return None
        registered = re.sub(r"\D", "", identity["phone"] or "")
        if registered not in (phone, "91" + phone):
            return None
        row = self.db.fetch_one("authorised_status", claim_no=no, policy_no=policy, owner=owner,
                                as_of=self.as_of.isoformat())
        if row:
            self._record("authorised_status", f"claims:{no}")
            return row["status"]
        return None

    def garage(self, garage_id: str) -> dict | None:
        if self.caller.is_customer:
            return None
        row = self.db.fetch_one("portal_garage_by_id", garage_id=garage_id)
        if row:
            self._record("portal_garage_by_id", f"garages:{garage_id}")
        return row

    def survey_summary(self, claim_no: str) -> str | None:
        rows = self.surveys(claim_no)
        if not rows:
            return None
        return self.db.survey_observation(rows[-1]["survey_id"], claim_no)

    def grievance(self, grievance_id: str) -> dict | None:
        row = self.db.fetch_one("grievance", grievance_id=grievance_id, as_of=self.as_of.isoformat())
        if row is None or (self.caller.is_customer and row["customer_id"] != self.caller.id):
            return None
        self._record("grievance", f"grievances:{grievance_id}")
        return row

    def contact(self, customer_id: str) -> dict | None:
        own = customer_id == self.caller.id
        if self.caller.is_customer and not own:
            return None
        row = self.db.fetch_one("customer_contact", customer_id=customer_id)
        if row is None:
            return None
        self._record("customer_contact", f"customers:{customer_id}")
        return project("customers", row, self.caller.role, own_record=own)

    def policy_claim_order(self, policy_no: str) -> list[dict] | None:
        """Claims on one policy intimated by the as-of date, oldest first: claim number, intimation date and status
        only, for the Nil Depreciation claim count (add-on N3). None when the caller may not see the policy."""
        row = self.db.fetch_one("policy_owner", policy_no=policy_no)
        if row is None or (self.caller.is_customer and row["customer_id"] != self.caller.id):
            return None
        rows = self.db.fetch("policy_claim_order", policy_no=policy_no, as_of=self.as_of.isoformat())
        self._record("policy_claim_order", f"claims:policy_no={policy_no}")
        return rows

    def claim_count(self, status: str, city: str | None) -> dict | None:
        """Staff only: how many claims are in one status (optionally one loss city) as of the scenario date, and how
        many in scope changed after it. A count, never rows. None for a customer."""
        if self.caller.is_customer:
            return None
        row = self.db.fetch_one("claim_count", status=status, city=city, as_of=self.as_of.isoformat())
        self._record("claim_count", f"claims:status={status}" + (f",loss_city={city}" if city else ""))
        return row

    def fraud_flag_for_gate(self, claim_no: str) -> bool | None:
        """Whether a visible claim carries a fraud flag, for fail-closed payout checks only. Workers never put the
        value in an answer: for anyone but a manager they use the SOP 7 wording, 'under review by a manager'.
        None when the claim isn't visible to this caller or the flag isn't recorded."""
        if not self._can_see_claim(claim_no):
            return None
        row = self.db.fetch_one("claim_fraud_flag", claim_no=claim_no)
        if row is None or row["fraud_flag"] is None:
            return None
        return bool(row["fraud_flag"])

    # Grants: keys only, no content, so they are not recorded as cited reads.
    def own_claim_nos(self) -> list[str]:
        if not self.caller.is_customer:
            return []
        return [r["claim_no"] for r in self.db.fetch("customer_claim_nos", customer_id=self.caller.id)]

    def own_policy_nos(self) -> list[str]:
        if not self.caller.is_customer:
            return []
        return [r["policy_no"] for r in self.db.fetch("customer_policy_nos", customer_id=self.caller.id)]

    def own_grievance_ids(self) -> list[str]:
        if not self.caller.is_customer:
            return []
        return [r["grievance_id"] for r in self.db.fetch("customer_grievance_ids", customer_id=self.caller.id)]
