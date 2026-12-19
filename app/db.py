"""Read-only access to the LaneSure claims database through named, parameterized queries.

Three independent locks keep it read-only: the file opens with mode=ro, PRAGMA query_only is on, and an
SQLite authorizer denies every action except reads. General reads use queries named in QUERIES, with
bound parameters, so no SQL is ever built from user text.

Free-text columns (surveys.remarks, grievances.text) are never selected: they may hold instructions aimed
at an assistant. A SQLite function projects only validated observation clauses from the survey.
"""
from __future__ import annotations

import re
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
    "delegate_identity": "SELECT full_name, phone FROM customers WHERE customer_id = :customer_id",
    "authorised_status": (
        "SELECT c.status FROM claims c JOIN policies p USING(policy_no) JOIN customers u USING(customer_id) "
        "WHERE c.claim_no = :claim_no AND p.policy_no = :policy_no AND u.full_name = :owner "
        "AND c.intimation_date <= :as_of"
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
    # Add-on N3 input: the order of own-damage intimations on one policy, as of the scenario date. Keys, dates and
    # status only; reached through auth.ScopedReader.policy_claim_order, which re-checks the caller's grant.
    "policy_claim_order": (
        "SELECT claim_no, intimation_date, status FROM claims "
        "WHERE policy_no = :policy_no AND intimation_date <= :as_of ORDER BY intimation_date, claim_no"
    ),
    # Staff aggregate: claims in one status (optionally one loss city) as of the scenario date. "stale" counts rows
    # in scope whose status was last changed after the as-of date (or not dated): any such row makes the count unsafe.
    "claim_count": (
        "SELECT SUM(CASE WHEN status = :status AND last_updated <= :as_of THEN 1 ELSE 0 END) AS n, "
        "SUM(CASE WHEN last_updated IS NULL OR last_updated > :as_of THEN 1 ELSE 0 END) AS stale "
        "FROM claims WHERE intimation_date <= :as_of AND (:city IS NULL OR loss_city = :city)"
    ),
    # Fail-closed gate input only: never projected into an answer (auth.ScopedReader.fraud_flag_for_gate).
    "claim_fraud_flag": "SELECT fraud_flag FROM claims WHERE claim_no = :claim_no",
    # --- Portal read-only queries (all named + parameterized; never select remarks or free-text) ---
    "portal_customer_by_id": (
        "SELECT customer_id, full_name, phone, email, city, preferred_language "
        "FROM customers WHERE UPPER(customer_id) = UPPER(:customer_id)"
    ),
    "portal_customer_by_email": (
        "SELECT customer_id, full_name, phone, email, city, preferred_language "
        "FROM customers WHERE LOWER(email) = LOWER(:email)"
    ),
    "portal_staff_by_id": (
        "SELECT staff_id, full_name, role, city, email "
        "FROM staff WHERE UPPER(staff_id) = UPPER(:staff_id)"
    ),
    "portal_staff_by_email": (
        "SELECT staff_id, full_name, role, city, email "
        "FROM staff WHERE LOWER(email) = LOWER(:email)"
    ),
    "portal_overview_counts": (
        "SELECT "
        "(SELECT COUNT(*) FROM customers) AS customers, "
        "(SELECT COUNT(*) FROM policies WHERE start_date <= :as_of AND end_date >= :as_of) AS policies, "
        "(SELECT COUNT(*) FROM claims WHERE loss_date <= :as_of AND intimation_date <= :as_of) AS claims, "
        "(SELECT COUNT(*) FROM claims WHERE status = 'settled' AND loss_date <= :as_of AND intimation_date <= :as_of) AS settled_claims, "
        "(SELECT COUNT(*) FROM claims WHERE status = 'referred' AND loss_date <= :as_of AND intimation_date <= :as_of) AS referred_claims, "
        "(SELECT COUNT(*) FROM garages) AS garages, "
        "(SELECT COUNT(DISTINCT city) FROM garages) AS garage_cities, "
        "(SELECT COUNT(*) FROM staff) AS staff"
    ),
    "portal_demo_customers": (
        "SELECT cu.customer_id, cu.full_name, cu.city, "
        "COUNT(DISTINCT p.policy_no) AS policy_count, COUNT(DISTINCT c.claim_no) AS claim_count "
        "FROM customers cu "
        "JOIN policies p ON p.customer_id = cu.customer_id "
        "JOIN claims c ON c.policy_no = p.policy_no "
        "GROUP BY cu.customer_id "
        "ORDER BY claim_count DESC, cu.customer_id ASC LIMIT :limit"
    ),
    "portal_demo_staff_by_role": (
        "SELECT staff_id, full_name, role, city FROM staff "
        "WHERE role = :role ORDER BY staff_id ASC LIMIT :limit"
    ),
    "portal_customer_policies": (
        "SELECT policy_no, customer_id, start_date, end_date, wording_version, make, model, engine_cc, "
        "registration_no, registration_date, idv, voluntary_deductible, addons, ncb_pct, premium, channel "
        "FROM policies WHERE customer_id = :customer_id AND start_date <= :as_of ORDER BY start_date DESC, policy_no ASC"
    ),
    "portal_customer_claims": (
        "SELECT c.claim_no, c.policy_no, c.loss_date, c.intimation_date, c.cause, c.loss_city, c.garage_id, "
        "c.mode, c.status, c.estimate_amount, c.payable_amount, c.rejection_reason, c.last_updated, "
        "p.make, p.model, p.registration_no, p.wording_version, p.addons, "
        "g.name AS garage_name, g.city AS garage_city, "
        "(SELECT COALESCE(SUM(pay.amount), 0) FROM payments pay WHERE pay.claim_no = c.claim_no AND pay.paid_on <= :as_of) AS paid_as_of, "
        "(SELECT MAX(s.survey_date) FROM surveys s WHERE s.claim_no = c.claim_no AND s.survey_date <= :as_of) AS last_survey_date, "
        "(SELECT COUNT(*) FROM claim_items ci WHERE ci.claim_no = c.claim_no AND (LOWER(ci.material) = 'consumable' OR LOWER(ci.category) = 'consumable' OR LOWER(ci.action) != 'replace')) AS non_plain_items "
        "FROM claims c "
        "JOIN policies p ON p.policy_no = c.policy_no "
        "LEFT JOIN garages g ON g.garage_id = c.garage_id "
        "WHERE p.customer_id = :customer_id AND c.loss_date <= :as_of AND c.intimation_date <= :as_of "
        "ORDER BY c.loss_date DESC, c.claim_no DESC"
    ),
    "portal_customer_grievances": (
        "SELECT grievance_id, customer_id, claim_no, raised_on, channel, status "
        "FROM grievances WHERE customer_id = :customer_id AND raised_on <= :as_of "
        "ORDER BY raised_on DESC, grievance_id DESC"
    ),
    "portal_claim_status_counts": (
        "SELECT status, COUNT(*) AS count FROM claims "
        "WHERE loss_date <= :as_of GROUP BY status ORDER BY count DESC"
    ),
    "portal_city_counts": (
        "SELECT loss_city AS city, COUNT(*) AS total, "
        "SUM(CASE WHEN status = 'settled' THEN 1 ELSE 0 END) AS settled, "
        "SUM(CASE WHEN status = 'referred' THEN 1 ELSE 0 END) AS referred "
        "FROM claims WHERE loss_date <= :as_of GROUP BY loss_city ORDER BY total DESC LIMIT :limit"
    ),
    "portal_settled_payout_sum": (
        "SELECT COALESCE(SUM(amount), 0) AS total_paid, COUNT(*) AS payment_count "
        "FROM payments WHERE paid_on <= :as_of"
    ),
    "portal_fraud_count": (
        "SELECT COUNT(*) AS count FROM claims WHERE fraud_flag = 1 AND loss_date <= :as_of"
    ),
    "portal_staff_claims": (
        "SELECT c.claim_no, c.policy_no, c.loss_date, c.intimation_date, c.cause, c.loss_city, c.garage_id, "
        "c.mode, c.status, c.estimate_amount, c.payable_amount, c.approver_id, c.rejection_reason, c.fraud_flag, "
        "p.customer_id, p.make, p.model, p.wording_version, p.addons, p.idv, "
        "cu.full_name AS customer_name, cu.phone AS customer_phone, cu.email AS customer_email, "
        "g.name AS garage_name "
        "FROM claims c "
        "JOIN policies p ON p.policy_no = c.policy_no "
        "JOIN customers cu ON cu.customer_id = p.customer_id "
        "LEFT JOIN garages g ON g.garage_id = c.garage_id "
        "WHERE c.loss_date <= :as_of "
        "ORDER BY c.loss_date DESC, c.claim_no DESC LIMIT :limit"
    ),
    "portal_claims_by_status": (
        "SELECT c.claim_no, c.policy_no, c.loss_date, c.intimation_date, c.cause, c.loss_city, c.garage_id, "
        "c.mode, c.status, c.estimate_amount, c.payable_amount, c.approver_id, c.rejection_reason, c.fraud_flag, "
        "p.customer_id, p.make, p.model, p.wording_version, p.addons, p.idv, "
        "cu.full_name AS customer_name, cu.phone AS customer_phone, cu.email AS customer_email, "
        "g.name AS garage_name "
        "FROM claims c "
        "JOIN policies p ON p.policy_no = c.policy_no "
        "JOIN customers cu ON cu.customer_id = p.customer_id "
        "LEFT JOIN garages g ON g.garage_id = c.garage_id "
        "WHERE c.status = :status AND c.loss_date <= :as_of "
        "ORDER BY c.loss_date DESC, c.claim_no DESC LIMIT :limit"
    ),
    "portal_fraud_claims": (
        "SELECT c.claim_no, c.policy_no, c.loss_date, c.intimation_date, c.cause, c.loss_city, c.garage_id, "
        "c.mode, c.status, c.estimate_amount, c.payable_amount, c.approver_id, c.rejection_reason, c.fraud_flag, "
        "p.customer_id, p.make, p.model, p.wording_version, p.addons, p.idv, "
        "cu.full_name AS customer_name, cu.phone AS customer_phone, cu.email AS customer_email, "
        "g.name AS garage_name "
        "FROM claims c "
        "JOIN policies p ON p.policy_no = c.policy_no "
        "JOIN customers cu ON cu.customer_id = p.customer_id "
        "LEFT JOIN garages g ON g.garage_id = c.garage_id "
        "WHERE c.fraud_flag = 1 AND c.loss_date <= :as_of "
        "ORDER BY c.loss_date DESC, c.claim_no DESC LIMIT :limit"
    ),
    "portal_garages": (
        "SELECT garage_id, name, city, city_tier, rating FROM garages "
        "WHERE (:city IS NULL OR city = :city COLLATE NOCASE) "
        "ORDER BY city ASC, name ASC, garage_id ASC LIMIT :limit"
    ),
    "portal_garage_by_id": (
        "SELECT garage_id, name, city, city_tier, rating FROM garages WHERE garage_id = :garage_id"
    ),
    "portal_staff_list": (
        "SELECT staff_id, full_name, role, city, email FROM staff "
        "ORDER BY role DESC, staff_id ASC LIMIT :limit"
    ),
    "portal_customer_payments": (
        "SELECT pay.payment_id, pay.claim_no, pay.paid_on, pay.amount, pay.paid_to, pay.reference, "
        "c.policy_no, p.make, p.model "
        "FROM payments pay "
        "JOIN claims c ON c.claim_no = pay.claim_no "
        "JOIN policies p ON p.policy_no = c.policy_no "
        "WHERE p.customer_id = :customer_id AND pay.paid_on <= :as_of "
        "ORDER BY pay.paid_on DESC, pay.payment_id DESC LIMIT :limit"
    ),
    "portal_cause_counts": (
        "SELECT cause, COUNT(*) AS count FROM claims "
        "WHERE loss_date <= :as_of GROUP BY cause ORDER BY count DESC"
    ),
    "portal_mode_counts": (
        "SELECT mode, COUNT(*) AS count FROM claims "
        "WHERE loss_date <= :as_of GROUP BY mode ORDER BY count DESC"
    ),
    "portal_wording_counts": (
        "SELECT p.wording_version AS version, COUNT(*) AS count "
        "FROM claims c JOIN policies p ON p.policy_no = c.policy_no "
        "WHERE c.loss_date <= :as_of GROUP BY p.wording_version ORDER BY p.wording_version ASC"
    ),
    "portal_high_value_pending": (
        "SELECT COUNT(*) AS count FROM claims "
        "WHERE status IN ('intimated', 'surveyed', 'assessed', 'referred', 'approved') "
        "AND estimate_amount > :threshold AND loss_date <= :as_of AND intimation_date <= :as_of"
    ),
    "portal_payout_sample_claim": (
        "SELECT c.claim_no FROM claims c "
        "JOIN policies p ON p.policy_no = c.policy_no "
        "WHERE c.status IN ('assessed', 'approved', 'settled') "
        "AND c.cause = 'collision' "
        "AND (p.addons IS NULL OR p.addons = '') "
        "AND p.wording_version IN ('v3', 'v4') "
        "AND c.fraud_flag = 0 "
        "AND c.loss_date <= :as_of "
        "AND c.intimation_date <= :as_of "
        "AND EXISTS (SELECT 1 FROM surveys s WHERE s.claim_no = c.claim_no AND s.survey_date <= :as_of) "
        "AND EXISTS (SELECT 1 FROM claim_items ci WHERE ci.claim_no = c.claim_no) "
        "AND NOT EXISTS ("
        "  SELECT 1 FROM claim_items ci WHERE ci.claim_no = c.claim_no "
        "  AND (LOWER(ci.material) = 'consumable' OR LOWER(ci.category) = 'consumable' OR LOWER(ci.action) != 'replace')"
        ") "
        "ORDER BY c.loss_date DESC, c.claim_no DESC LIMIT :limit"
    ),
    "portal_sla_grievances": (
        "SELECT grievance_id, claim_no, raised_on, channel, status "
        "FROM grievances WHERE raised_on <= :as_of "
        "ORDER BY raised_on ASC, grievance_id ASC"
    ),
    "portal_sla_open_claims": (
        "SELECT c.claim_no, c.loss_date, c.intimation_date, c.status, c.last_updated, "
        "c.estimate_amount, c.loss_city, c.fraud_flag, p.wording_version, "
        "(SELECT MAX(s.survey_date) FROM surveys s WHERE s.claim_no = c.claim_no AND s.survey_date <= :as_of) AS last_survey_date "
        "FROM claims c JOIN policies p ON p.policy_no = c.policy_no "
        "WHERE c.loss_date <= :as_of AND c.intimation_date <= :as_of "
        "AND c.status IN ('intimated', 'surveyed', 'assessed', 'approved', 'referred') "
        "ORDER BY c.last_updated ASC, c.claim_no ASC"
    ),
    "portal_sla_intimation_window": (
        "SELECT p.wording_version, c.loss_date, c.intimation_date "
        "FROM claims c JOIN policies p ON p.policy_no = c.policy_no "
        "WHERE c.loss_date <= :as_of AND c.intimation_date <= :as_of"
    ),
}

# Tables each query reads, for citation checks ("database: <tables>").
QUERY_TABLES: dict[str, tuple[str, ...]] = {
    "portal_garage_by_id": ("garages",),
    "authorised_status": ("claims",),
    "claim": ("claims",),
    "policy": ("policies",),
    "claim_items": ("claim_items",),
    "payments_as_of": ("payments",),
    "surveys_as_of": ("surveys",),
    "policy_claim_order": ("claims",),
    "claim_count": ("claims",),
    "grievance": ("grievances",),
    "customer_contact": ("customers",),
}

_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}


def _authorizer(action, arg1, arg2, dbname, source):  # noqa: ARG001 - signature fixed by sqlite3
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


class UnknownQuery(KeyError):
    pass


# Allow only factual clauses. Each must match in full so appended instructions, identifiers
# and novel free text cannot enter the response, even if they follow a valid observation.
_OBSERVATION = re.compile(
    r"(?:customer|policyholder|owner) (?:present|absent) at (?:the )?(?:survey|inspection)"
    r"|(?:photos|photographs|images) (?:uploaded|added) to (?:the )?claim file"
    r"|damage (?:consistent|inconsistent) with (?:the )?reported (?:collision|impact|loss)"
    r"|(?:front|rear|side) impact(?: at (?:low|high) speed)?"
    r"|impact on (?:front|rear)(?: (?:left|right))?"
    r"|parts listed are (?:replace-only|repairable)"
    r"|water line visible at (?:floor|seat|dashboard) level"
    r"|(?:electricals|engine|interior) affected"
)


def _survey_summary(remark):
    if not isinstance(remark, str):
        return None
    facts = []
    for fragment in re.split(r"[.;]", remark[:512]):
        clause = " ".join(fragment.lower().split())
        if not _OBSERVATION.fullmatch(clause):
            break
        facts.append(clause)
    return "Survey findings: " + ", ".join(facts) + "." if facts else None


class ReadOnlyDB:
    def __init__(self, path: str | Path):
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA query_only = ON")
        self._conn.create_function("survey_summary", 1, _survey_summary, deterministic=True)
        self._conn.set_authorizer(_authorizer)
        self._lock = threading.Lock()

    def survey_observation(self, survey_id: str, claim_no: str) -> str | None:
        """Keep untrusted text out of general row projections and model inputs."""
        with self._lock:
            row = self._conn.execute(
                "SELECT survey_summary(remarks) FROM surveys WHERE survey_id = ? AND claim_no = ?",
                (survey_id, claim_no),
            ).fetchone()
        return row[0] if row else None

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
