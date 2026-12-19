"""Separate writable SQLite store for LaneSure Portal self-service accounts, vehicles, and claim intakes.

Strictly isolated from the immutable benchmark database (`data/database/lanesure_claims.db`) and `POST /ask`:
- Lives outside `data/` (defaults to `<repo>/.local/portal_state.db`, overridable via `PORTAL_STATE_DB`).
- Stores real password-authenticated portal customer accounts (salted scrypt hashes), optional linked starter
  portfolios (so new accounts can query real seeded policies & claims via RAG immediately), self-registered
  vehicles, and customer-submitted claim intake cases.
- Never modifies `data/` and never bypasses role scoping or executive PII masking.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_STATE_PATH = Path(__file__).resolve().parent.parent / ".local" / "portal_state.db"
ALLOWED_ADDONS = frozenset({"ZD", "CON", "EP"})
ALLOWED_CAUSES = frozenset({"collision", "flood_body", "flood_engine"})
ALLOWED_MODES = frozenset({"cashless", "reimbursement"})


def hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return salt.hex(), digest.hex()


def verify_password(password: str, salt_hex: str, expected_hash_hex: str) -> bool:
    try:
        _, actual = hash_password(password, salt_hex)
    except Exception:
        return False
    return hmac.compare_digest(actual, expected_hash_hex)


def wording_for_start_date(start_iso: str) -> str:
    """Authoritative wording version by policy commencement date (Clause A2 / Circular LS/CL/2026/02)."""
    if start_iso >= "2026-12-15":
        return "v5"
    if start_iso >= "2026-10-01":
        return "v4"
    return "v3"


def estimate_annual_premium(idv: int, engine_cc: int, addons: list[str]) -> int:
    """Indicative self-service schedule estimate (clearly labeled Self-Registered in UI)."""
    base_rate = 0.024 if engine_cc <= 1500 else 0.029
    addon_rate = 0.003 * len(addons)
    return max(3500, int(round(idv * (base_rate + addon_rate) / 100.0) * 100))


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class DuplicateEmailError(ValueError):
    pass


class PortalStore:
    """Thread-safe writable store for portal accounts, self-registered vehicles, and claim intakes."""

    def __init__(self, db_path: str | Path = DEFAULT_STATE_PATH):
        self._path_str = str(db_path)
        if self._path_str != ":memory:":
            Path(self._path_str).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._path_str, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._init_schema()

    @classmethod
    def from_env(cls) -> "PortalStore":
        raw = (os.environ.get("PORTAL_STATE_DB") or "").strip()
        return cls(raw if raw else DEFAULT_STATE_PATH)

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA foreign_keys = ON;

                CREATE TABLE IF NOT EXISTS portal_accounts (
                    account_id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    full_name TEXT NOT NULL,
                    phone TEXT NOT NULL DEFAULT '',
                    city TEXT NOT NULL DEFAULT 'Pune',
                    preferred_language TEXT NOT NULL DEFAULT 'English',
                    password_salt TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    linked_customer_id TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS portal_vehicles (
                    policy_no TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    wording_version TEXT NOT NULL,
                    make TEXT NOT NULL,
                    model TEXT NOT NULL,
                    engine_cc INTEGER NOT NULL,
                    registration_no TEXT NOT NULL,
                    registration_date TEXT NOT NULL,
                    idv INTEGER NOT NULL,
                    voluntary_deductible INTEGER NOT NULL DEFAULT 0,
                    addons TEXT NOT NULL DEFAULT '',
                    ncb_pct INTEGER NOT NULL DEFAULT 0,
                    premium INTEGER NOT NULL DEFAULT 0,
                    channel TEXT NOT NULL DEFAULT 'portal_self_service',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_portal_vehicles_acct ON portal_vehicles(account_id);

                CREATE TABLE IF NOT EXISTS portal_claims (
                    claim_no TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    customer_name TEXT NOT NULL,
                    customer_phone TEXT NOT NULL DEFAULT '',
                    customer_email TEXT NOT NULL,
                    policy_no TEXT NOT NULL,
                    vehicle TEXT NOT NULL,
                    registration_no TEXT NOT NULL DEFAULT '',
                    wording_version TEXT NOT NULL,
                    addons TEXT NOT NULL DEFAULT '',
                    idv INTEGER NOT NULL DEFAULT 0,
                    loss_date TEXT NOT NULL,
                    intimation_date TEXT NOT NULL,
                    cause TEXT NOT NULL,
                    loss_city TEXT NOT NULL,
                    garage_id TEXT NOT NULL DEFAULT '',
                    garage_name TEXT NOT NULL DEFAULT '',
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'intimated',
                    estimate_amount INTEGER NOT NULL,
                    incident_summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_portal_claims_acct ON portal_claims(account_id);

                CREATE TABLE IF NOT EXISTS portal_telemetry_traces (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    ts_utc TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    role TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    execution_path TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_portal_traces_req ON portal_telemetry_traces(request_id);

                CREATE TABLE IF NOT EXISTS portal_telemetry_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_utc TEXT NOT NULL,
                    level TEXT NOT NULL,
                    logger TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    message TEXT NOT NULL,
                    fields_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_portal_logs_req ON portal_telemetry_logs(request_id);
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- Accounts ------------------------------------------------------------------------------------------

    def _new_id(self, prefix: str, table: str, col: str) -> str:
        for _ in range(16):
            cand = f"{prefix}-{secrets.token_hex(3).upper()}"
            row = self._conn.execute(f"SELECT 1 FROM {table} WHERE {col} = ?", (cand,)).fetchone()
            if row is None:
                return cand
        raise RuntimeError(f"Could not allocate unique ID for {table}")

    def create_account(
        self,
        *,
        full_name: str,
        email: str,
        password: str,
        phone: str = "",
        city: str = "Pune",
        preferred_language: str = "English",
        linked_customer_id: str | None = None,
    ) -> dict[str, Any]:
        norm_email = email.strip().lower()
        salt, pw_hash = hash_password(password)
        now = _utc_now_iso()
        with self._lock:
            existing = self._conn.execute(
                "SELECT 1 FROM portal_accounts WHERE LOWER(email) = ?", (norm_email,)
            ).fetchone()
            if existing is not None:
                raise DuplicateEmailError("An account with this email already exists.")
            account_id = self._new_id("PA", "portal_accounts", "account_id")
            self._conn.execute(
                """
                INSERT INTO portal_accounts (
                    account_id, email, full_name, phone, city, preferred_language,
                    password_salt, password_hash, linked_customer_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    account_id,
                    norm_email,
                    full_name.strip(),
                    phone.strip(),
                    city.strip() or "Pune",
                    preferred_language.strip() or "English",
                    salt,
                    pw_hash,
                    linked_customer_id,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM portal_accounts WHERE account_id = ?", (account_id,)
            ).fetchone()
        return self._project_account(dict(row))

    def authenticate(self, identifier: str, password: str) -> dict[str, Any] | None:
        raw = identifier.strip()
        if not raw or not password:
            return None
        with self._lock:
            if "@" in raw:
                row = self._conn.execute(
                    "SELECT * FROM portal_accounts WHERE LOWER(email) = ?", (raw.lower(),)
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM portal_accounts WHERE UPPER(account_id) = ?", (raw.upper(),)
                ).fetchone()
        if row is None:
            return None
        if not verify_password(password, row["password_salt"], row["password_hash"]):
            return None
        return self._project_account(dict(row))

    def account_exists_by_identifier(self, identifier: str) -> bool:
        raw = identifier.strip()
        if not raw:
            return False
        with self._lock:
            if "@" in raw:
                row = self._conn.execute(
                    "SELECT 1 FROM portal_accounts WHERE LOWER(email) = ?", (raw.lower(),)
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT 1 FROM portal_accounts WHERE UPPER(account_id) = ?", (raw.upper(),)
                ).fetchone()
        return row is not None

    def get_account_by_id(self, account_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM portal_accounts WHERE UPPER(account_id) = ?", (account_id.strip().upper(),)
            ).fetchone()
        return self._project_account(dict(row)) if row else None

    @staticmethod
    def _project_account(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row["account_id"],
            "role": "customer",
            "full_name": row["full_name"],
            "city": row["city"],
            "email": row["email"],
            "phone": row["phone"],
            "preferred_language": row["preferred_language"],
            "linked_customer_id": row["linked_customer_id"],
            "account_type": "portal_registered",
            "created_at": row["created_at"],
        }

    # --- Vehicles / Self-Registered Policies ---------------------------------------------------------------

    def add_vehicle(
        self,
        *,
        account_id: str,
        make: str,
        model: str,
        engine_cc: int,
        registration_no: str,
        registration_date: str,
        idv: int,
        voluntary_deductible: int = 0,
        addons: list[str] | None = None,
        as_of: date,
    ) -> dict[str, Any]:
        clean_addons = sorted({a.strip().upper() for a in (addons or []) if a.strip().upper() in ALLOWED_ADDONS})
        start_d = as_of
        end_d = start_d + timedelta(days=364)
        start_iso = start_d.isoformat()
        end_iso = end_d.isoformat()
        wording = wording_for_start_date(start_iso)
        premium = estimate_annual_premium(idv, engine_cc, clean_addons)
        now = _utc_now_iso()

        with self._lock:
            policy_no = self._new_id("LS-SELF", "portal_vehicles", "policy_no")
            self._conn.execute(
                """
                INSERT INTO portal_vehicles (
                    policy_no, account_id, start_date, end_date, wording_version,
                    make, model, engine_cc, registration_no, registration_date,
                    idv, voluntary_deductible, addons, ncb_pct, premium, channel, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    policy_no,
                    account_id,
                    start_iso,
                    end_iso,
                    wording,
                    make.strip(),
                    model.strip(),
                    int(engine_cc),
                    registration_no.strip().upper(),
                    registration_date.strip(),
                    int(idv),
                    int(voluntary_deductible),
                    ",".join(clean_addons),
                    0,
                    premium,
                    "portal_self_service",
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM portal_vehicles WHERE policy_no = ?", (policy_no,)
            ).fetchone()
        return self._format_vehicle(dict(row), as_of)

    def list_vehicles(self, account_id: str, as_of: date) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM portal_vehicles WHERE account_id = ? ORDER BY created_at DESC",
                (account_id,),
            ).fetchall()
        return [self._format_vehicle(dict(r), as_of) for r in rows]

    def chat_record(self, ref: str, account_id: str, role: str) -> dict[str, Any] | None:
        """Owner-only vehicles. Staff may read the same intake status fields as in their queue."""
        with self._lock:
            if ref.startswith("IN-"):
                row = self._conn.execute(
                    "SELECT status, intimation_date, policy_no, estimate_amount FROM portal_claims "
                    "WHERE claim_no = ? AND (account_id = ? OR ? IN ('claims_executive', 'claims_manager'))",
                    (ref, account_id, role),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT start_date, end_date, wording_version, idv, addons, premium, voluntary_deductible "
                    "FROM portal_vehicles WHERE policy_no = ? AND account_id = ?",
                    (ref, account_id),
                ).fetchone()
        if row is None:
            return None
        record = dict(row)
        if "addons" in record:
            record["addons"] = [v.strip() for v in (record["addons"] or "").split(",") if v.strip()]
        return record

    def get_vehicle(self, policy_no: str, as_of: date) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM portal_vehicles WHERE UPPER(policy_no) = ?", (policy_no.strip().upper(),)
            ).fetchone()
        return self._format_vehicle(dict(row), as_of) if row else None

    @staticmethod
    def _format_vehicle(row: dict[str, Any], as_of: date) -> dict[str, Any]:
        days_left = None
        try:
            days_left = (date.fromisoformat(row["end_date"]) - as_of).days
        except ValueError:
            days_left = None
        return {
            "policy_no": row["policy_no"],
            "account_id": row["account_id"],
            "start_date": row["start_date"],
            "end_date": row["end_date"],
            "days_remaining": days_left,
            "wording_version": row["wording_version"],
            "make": row["make"],
            "model": row["model"],
            "engine_cc": row["engine_cc"],
            "registration_no": row["registration_no"],
            "registration_date": row["registration_date"],
            "idv": row["idv"],
            "voluntary_deductible": row["voluntary_deductible"],
            "addons": [a.strip() for a in (row.get("addons") or "").split(",") if a.strip()],
            "ncb_pct": row["ncb_pct"],
            "premium": row["premium"],
            "channel": row["channel"],
            "source": "portal_self_service",
        }

    # --- Claim Intakes -------------------------------------------------------------------------------------

    def create_claim_intake(
        self,
        *,
        account_id: str,
        customer_name: str,
        customer_phone: str,
        customer_email: str,
        policy_no: str,
        vehicle: str,
        registration_no: str,
        wording_version: str,
        addons: list[str],
        idv: int,
        loss_date: str,
        intimation_date: str,
        cause: str,
        loss_city: str,
        garage_id: str,
        garage_name: str,
        mode: str,
        estimate_amount: int,
        incident_summary: str = "",
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        with self._lock:
            claim_no = self._new_id("IN-26", "portal_claims", "claim_no")
            self._conn.execute(
                """
                INSERT INTO portal_claims (
                    claim_no, account_id, customer_name, customer_phone, customer_email,
                    policy_no, vehicle, registration_no, wording_version, addons, idv,
                    loss_date, intimation_date, cause, loss_city, garage_id, garage_name,
                    mode, status, estimate_amount, incident_summary, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'intimated', ?, ?, ?)
                """,
                (
                    claim_no,
                    account_id,
                    customer_name.strip(),
                    customer_phone.strip(),
                    customer_email.strip().lower(),
                    policy_no.strip().upper(),
                    vehicle.strip(),
                    registration_no.strip().upper(),
                    wording_version.strip(),
                    ",".join(addons),
                    int(idv),
                    loss_date.strip(),
                    intimation_date.strip(),
                    cause.strip(),
                    loss_city.strip(),
                    garage_id.strip(),
                    garage_name.strip(),
                    mode.strip(),
                    int(estimate_amount),
                    incident_summary.strip()[:500],
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM portal_claims WHERE claim_no = ?", (claim_no,)
            ).fetchone()
        return dict(row)

    def list_claims_for_account(self, account_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM portal_claims WHERE account_id = ? ORDER BY created_at DESC",
                (account_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_all_claims(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM portal_claims ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_claim(self, claim_no: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM portal_claims WHERE UPPER(claim_no) = ?",
                (claim_no.strip().upper(),),
            ).fetchone()
        return dict(row) if row else None

    # --- Bounded PII-Free Telemetry Persistence ------------------------------------------------------------

    _TELEMETRY_MAX_ROWS = 5000
    _TELEMETRY_KEEP_ROWS = 4000

    def _prune_table_locked(self, table: str) -> None:
        cnt_row = self._conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
        if cnt_row and int(cnt_row["n"]) > self._TELEMETRY_MAX_ROWS:
            self._conn.execute(
                f"DELETE FROM {table} WHERE id NOT IN "
                f"(SELECT id FROM {table} ORDER BY id DESC LIMIT ?)",
                (self._TELEMETRY_KEEP_ROWS,),
            )

    def save_trace(self, obs_dict: dict[str, Any]) -> None:
        payload = json.dumps(obs_dict, sort_keys=True)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO portal_telemetry_traces (
                    request_id, ts_utc, channel, role, outcome, execution_path, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(obs_dict.get("request_id") or ""),
                    str(obs_dict.get("ts_utc") or ""),
                    str(obs_dict.get("channel") or "api"),
                    str(obs_dict.get("role") or "unknown"),
                    str(obs_dict.get("outcome") or "answered"),
                    str(obs_dict.get("execution_path") or "deterministic"),
                    payload,
                ),
            )
            self._prune_table_locked("portal_telemetry_traces")
            self._conn.commit()

    def get_trace(self, request_id: str) -> dict[str, Any] | None:
        target = request_id.strip()
        if not target:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM portal_telemetry_traces WHERE request_id = ? ORDER BY id DESC LIMIT 1",
                (target,),
            ).fetchone()
        if row is None:
            return None
        try:
            parsed = json.loads(row["payload_json"])
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None

    def load_recent_traces(self, limit: int = 1000) -> list[dict[str, Any]]:
        capped = max(1, min(int(limit or 1000), self._TELEMETRY_MAX_ROWS))
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload_json FROM portal_telemetry_traces ORDER BY id DESC LIMIT ?",
                (capped,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in reversed(rows):
            try:
                parsed = json.loads(r["payload_json"])
                if isinstance(parsed, dict):
                    out.append(parsed)
            except Exception:
                continue
        return out

    def save_log(self, entry_dict: dict[str, Any]) -> None:
        fields_json = json.dumps(entry_dict.get("fields") or {}, sort_keys=True)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO portal_telemetry_logs (
                    ts_utc, level, logger, request_id, message, fields_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(entry_dict.get("ts_utc") or ""),
                    str(entry_dict.get("level") or "INFO"),
                    str(entry_dict.get("logger") or "claimsdesk"),
                    str(entry_dict.get("request_id") or ""),
                    str(entry_dict.get("message") or ""),
                    fields_json,
                ),
            )
            self._prune_table_locked("portal_telemetry_logs")
            self._conn.commit()

    def load_recent_logs(self, limit: int = 1000) -> list[dict[str, Any]]:
        capped = max(1, min(int(limit or 1000), self._TELEMETRY_MAX_ROWS))
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts_utc, level, logger, request_id, message, fields_json "
                "FROM portal_telemetry_logs ORDER BY id DESC LIMIT ?",
                (capped,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in reversed(rows):
            try:
                fields = json.loads(r["fields_json"]) if r["fields_json"] else {}
            except Exception:
                fields = {}
            out.append({
                "ts_utc": r["ts_utc"],
                "level": r["level"],
                "logger": r["logger"],
                "request_id": r["request_id"],
                "message": r["message"],
                "fields": fields if isinstance(fields, dict) else {},
            })
        return out
