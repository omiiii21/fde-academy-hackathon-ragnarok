"""Read-only SQLite access and role-based data masking for LaneSure claims."""
import os
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "data"))
DB_PATH = DATA_DIR / "database" / "lanesure_claims.db"

FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|replace|vacuum|reindex)\b",
    re.I,
)


def get_conn() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"database not found: {DB_PATH}")
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def mask_last4(value: str | None) -> str | None:
    if not value:
        return value
    s = str(value).strip()
    if len(s) <= 4:
        return s
    return "*" * (len(s) - 4) + s[-4:]


def sanitize_row(row: dict, role: str) -> dict:
    """Apply role-based PII masking and field filtering."""
    out = dict(row)
    if role == "claims_manager":
        return out
    if "fraud_flag" in out:
        out.pop("fraud_flag", None)
    if role == "claims_executive":
        for key in list(out.keys()):
            low = key.lower()
            if "phone" in low or "mobile" in low or "email" in low:
                out[key] = mask_last4(out[key])
    return out


def customer_owns_claim(customer_id: str, claim_no: str) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT p.customer_id
            FROM claims c
            JOIN policies p ON c.policy_no = p.policy_no
            WHERE UPPER(c.claim_no) = UPPER(?)
            """,
            (claim_no.strip(),),
        ).fetchone()
    return bool(row and row["customer_id"].upper() == customer_id.strip().upper())


def customer_owns_policy(customer_id: str, policy_no: str) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT customer_id FROM policies WHERE UPPER(policy_no) = UPPER(?)",
            (policy_no.strip(),),
        ).fetchone()
    return bool(row and row["customer_id"].upper() == customer_id.strip().upper())


def get_customer_overview(customer_id: str, role: str) -> dict:
    with get_conn() as conn:
        cust = conn.execute(
            "SELECT * FROM customers WHERE UPPER(customer_id) = UPPER(?)",
            (customer_id.strip(),),
        ).fetchone()
        policies = conn.execute(
            "SELECT * FROM policies WHERE UPPER(customer_id) = UPPER(?) ORDER BY start_date DESC",
            (customer_id.strip(),),
        ).fetchall()
        claims = conn.execute(
            """
            SELECT c.*
            FROM claims c
            JOIN policies p ON c.policy_no = p.policy_no
            WHERE UPPER(p.customer_id) = UPPER(?)
            ORDER BY c.intimation_date DESC
            """,
            (customer_id.strip(),),
        ).fetchall()
    return {
        "customer": sanitize_row(dict(cust), role) if cust else None,
        "policies": [sanitize_row(dict(r), role) for r in policies],
        "claims": [sanitize_row(dict(r), role) for r in claims],
    }


def get_claim_bundle(claim_no: str, role: str, user_id: str, authorized_override: bool = False) -> dict:
    """Fetch complete claim context (claim, policy, customer, items, surveys, payments, garage, grievances)."""
    if role == "customer" and not authorized_override and not customer_owns_claim(user_id, claim_no):
        return {"error": "access_denied", "message": "Claim does not belong to this customer."}

    with get_conn() as conn:
        claim = conn.execute(
            "SELECT * FROM claims WHERE UPPER(claim_no) = UPPER(?)",
            (claim_no.strip(),),
        ).fetchone()
        if not claim:
            return {"error": "not_found", "message": f"Claim {claim_no} not found."}
        claim_d = dict(claim)
        policy = conn.execute(
            "SELECT * FROM policies WHERE policy_no = ?",
            (claim_d["policy_no"],),
        ).fetchone()
        policy_d = dict(policy) if policy else {}
        customer = (
            conn.execute(
                "SELECT * FROM customers WHERE customer_id = ?",
                (policy_d["customer_id"],),
            ).fetchone()
            if policy_d
            else None
        )
        items = conn.execute(
            "SELECT * FROM claim_items WHERE claim_no = ? ORDER BY item_id",
            (claim_d["claim_no"],),
        ).fetchall()
        surveys = conn.execute(
            "SELECT * FROM surveys WHERE claim_no = ? ORDER BY survey_date",
            (claim_d["claim_no"],),
        ).fetchall()
        payments = conn.execute(
            "SELECT * FROM payments WHERE claim_no = ? ORDER BY paid_on",
            (claim_d["claim_no"],),
        ).fetchall()
        garage = (
            conn.execute(
                "SELECT * FROM garages WHERE garage_id = ?",
                (claim_d["garage_id"],),
            ).fetchone()
            if claim_d.get("garage_id")
            else None
        )
        grievances = conn.execute(
            "SELECT * FROM grievances WHERE claim_no = ? ORDER BY raised_on",
            (claim_d["claim_no"],),
        ).fetchall()
        prior_claims = (
            conn.execute(
                """
                SELECT claim_no, loss_date, intimation_date, status, payable_amount, cause
                FROM claims
                WHERE policy_no = ?
                ORDER BY loss_date, intimation_date, claim_no
                """,
                (claim_d["policy_no"],),
            ).fetchall()
            if policy_d
            else []
        )

    return {
        "claim": sanitize_row(claim_d, role),
        "policy": sanitize_row(policy_d, role),
        "customer": sanitize_row(dict(customer), role) if customer else None,
        "claim_items": [dict(r) for r in items],
        "surveys": [dict(r) for r in surveys],
        "payments": [dict(r) for r in payments],
        "garage": dict(garage) if garage else None,
        "grievances": [dict(r) for r in grievances],
        "policy_claims_history": [sanitize_row(dict(r), role) for r in prior_claims],
    }


def get_policy_bundle(policy_no: str, role: str, user_id: str) -> dict:
    if role == "customer" and not customer_owns_policy(user_id, policy_no):
        return {"error": "access_denied", "message": "Policy does not belong to this customer."}
    with get_conn() as conn:
        policy = conn.execute(
            "SELECT * FROM policies WHERE UPPER(policy_no) = UPPER(?)",
            (policy_no.strip(),),
        ).fetchone()
        if not policy:
            return {"error": "not_found", "message": f"Policy {policy_no} not found."}
        policy_d = dict(policy)
        customer = conn.execute(
            "SELECT * FROM customers WHERE customer_id = ?",
            (policy_d["customer_id"],),
        ).fetchone()
        claims = conn.execute(
            "SELECT * FROM claims WHERE policy_no = ? ORDER BY loss_date",
            (policy_d["policy_no"],),
        ).fetchall()
    return {
        "policy": sanitize_row(policy_d, role),
        "customer": sanitize_row(dict(customer), role) if customer else None,
        "claims": [sanitize_row(dict(r), role) for r in claims],
    }


def get_garage_info(garage_id: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM garages WHERE UPPER(garage_id) = UPPER(?)",
            (garage_id.strip(),),
        ).fetchone()
    return dict(row) if row else None


def run_readonly_sql(sql: str, role: str, user_id: str) -> dict:
    """Execute a safe read-only SELECT query with role-based PII masking."""
    if role == "customer":
        return {"error": "forbidden", "message": "Customers may only query their own policies and claims via lookup tools."}
    clean = sql.strip().rstrip(";")
    if not re.match(r"^(select|with)\b", clean, re.I) or FORBIDDEN_SQL.search(clean):
        return {"error": "forbidden", "message": "Only read-only SELECT queries are permitted."}
    try:
        with get_conn() as conn:
            rows = conn.execute(clean).fetchmany(100)
    except sqlite3.Error as exc:
        return {"error": "sql_error", "message": str(exc)}
    return {
        "row_count": len(rows),
        "rows": [sanitize_row(dict(r), role) for r in rows],
    }
