"""Read-only access to the LaneSure claims database through named, parameterized queries.

Three independent locks keep it read-only: the file opens with mode=ro, PRAGMA query_only is on, and an
SQLite authorizer denies every action except reads. Callers can only run queries named in QUERIES, with
bound parameters, so no SQL is ever built from user text.

Free-text columns (surveys.remarks, grievances.text) are never selected: they may hold instructions aimed
at an assistant, and no handbook needs them.
"""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

QUERIES: dict[str, str] = {
    # Caller validation and ownership (grants). These return keys only, never content.
    "staff_role": "SELECT role FROM staff WHERE staff_id = :staff_id",
    "claim_owner": (
        "SELECT p.customer_id FROM claims c JOIN policies p ON p.policy_no = c.policy_no "
        "WHERE c.claim_no = :claim_no"
    ),
    "policy_owner": "SELECT customer_id FROM policies WHERE policy_no = :policy_no",
    "grievance_owner": "SELECT customer_id FROM grievances WHERE grievance_id = :grievance_id",
    "customer_claim_nos": (
        "SELECT c.claim_no FROM claims c JOIN policies p ON p.policy_no = c.policy_no "
        "WHERE p.customer_id = :customer_id ORDER BY c.claim_no"
    ),
    "customer_policy_nos": "SELECT policy_no FROM policies WHERE customer_id = :customer_id ORDER BY policy_no",
    "customer_grievance_ids": (
        "SELECT grievance_id FROM grievances WHERE customer_id = :customer_id ORDER BY grievance_id"
    ),
    # Content reads. Workers reach these only through auth.ScopedReader.
    "claim": (
        "SELECT claim_no, policy_no, loss_date, intimation_date, cause, loss_city, garage_id, mode, status, "
        "estimate_amount, payable_amount, approver_id, rejection_reason, fraud_flag, last_updated "
        "FROM claims WHERE claim_no = :claim_no"
    ),
    "policy": (
        "SELECT policy_no, customer_id, start_date, end_date, wording_version, make, model, engine_cc, "
        "registration_date, idv, voluntary_deductible, addons FROM policies WHERE policy_no = :policy_no"
    ),
    "claim_items": (
        "SELECT item_id, part_name, material, category, action, part_cost, labour_cost "
        "FROM claim_items WHERE claim_no = :claim_no ORDER BY item_id"
    ),
    # As-of filters: events dated after the scenario date are excluded, not deleted (data review, PR #1).
    "payments_as_of": (
        "SELECT payment_id, paid_on, amount, paid_to FROM payments "
        "WHERE claim_no = :claim_no AND paid_on <= :as_of ORDER BY paid_on, payment_id"
    ),
    "surveys_as_of": (
        "SELECT survey_id, survey_type, survey_date FROM surveys "
        "WHERE claim_no = :claim_no AND survey_date <= :as_of ORDER BY survey_date, survey_id"
    ),
    "grievance": (
        "SELECT grievance_id, customer_id, claim_no, raised_on, channel, status FROM grievances "
        "WHERE grievance_id = :grievance_id AND raised_on <= :as_of"
    ),
    "customer_contact": "SELECT customer_id, phone, email FROM customers WHERE customer_id = :customer_id",
    # Fail-closed gate input only: never projected into an answer (auth.ScopedReader.fraud_flag_for_gate).
    "claim_fraud_flag": "SELECT fraud_flag FROM claims WHERE claim_no = :claim_no",
}

# Tables each query reads, for citation checks ("database: <tables>").
QUERY_TABLES: dict[str, tuple[str, ...]] = {
    "claim": ("claims",),
    "policy": ("policies",),
    "claim_items": ("claim_items",),
    "payments_as_of": ("payments",),
    "surveys_as_of": ("surveys",),
    "grievance": ("grievances",),
    "customer_contact": ("customers",),
}

_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}


def _authorizer(action, arg1, arg2, dbname, source):  # noqa: ARG001 - signature fixed by sqlite3
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


class UnknownQuery(KeyError):
    pass


class ReadOnlyDB:
    def __init__(self, path: str | Path):
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA query_only = ON")
        self._conn.set_authorizer(_authorizer)
        self._lock = threading.Lock()

    def fetch(self, name: str, **params: object) -> list[dict]:
        sql = QUERIES.get(name)
        if sql is None:
            raise UnknownQuery(name)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def fetch_one(self, name: str, **params: object) -> dict | None:
        rows = self.fetch(name, **params)
        return rows[0] if rows else None

    @property
    def raw_connection_for_tests(self) -> sqlite3.Connection:
        """Exposed only so tests can prove writes fail on the very connection the service uses."""
        return self._conn

    def close(self) -> None:
        with self._lock:
            self._conn.close()
