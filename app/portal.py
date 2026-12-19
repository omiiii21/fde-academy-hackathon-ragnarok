"""LaneSure Portal API & static routes: landing overview, verified sign-in, real self-service account
registration (with optional starter portfolio linking for instant live RAG interaction), add-vehicle &
claim-intake self-service stored in a separate writable SQLite DB, role-scoped dashboards, claim dossier
inspection, and session-authenticated chatbot endpoint over the exact AskService pipeline.

Design invariants:
- The benchmark endpoint POST /ask in service.py stays 100% untouched.
- `data/database/lanesure_claims.db` is strictly read-only via ReadOnlyDB; all portal writes go exclusively
  to the separate `PortalStore` DB outside `data/`.
- User identity and role are resolved authoritatively on login/signup and signed into an HttpOnly cookie.
- Customers see only their own policies, claims and grievances; executives see masked phone/email and never
  see fraud flags; managers see full contact details, referrals and fraud flags.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import time
import uuid
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

from auth import Caller, ScopedReader, mask_contact
from business_sla import compute_business_slas
from contract import MAX_QUESTION_CHARS, AskRequest, User
from local_tts import DEFAULT_VOICE, MAX_SPEECH_CHARS, LocalKokoroTts
from portal_answers import portal_lookup, record_human_offer_state
from portal_store import (
    ALLOWED_ADDONS,
    ALLOWED_CAUSES,
    ALLOWED_MODES,
    DuplicateEmailError,
    PortalStore,
)
from telemetry import sanitize_log_text

portal_log = logging.getLogger("lanesure.portal")

mimetypes.add_type("text/javascript", ".mjs")

APP_DIR = Path(__file__).resolve().parent
PORTAL_STATIC_DIR = APP_DIR / "static" / "portal"
VOICE_STATIC_DIR = APP_DIR.parent / "voice" / "static"

SESSION_COOKIE = "lanesure_session"
SESSION_TTL_S = 8 * 3600
_SECRET_KEY = (os.environ.get("PORTAL_SESSION_SECRET") or "").encode("utf-8") or secrets.token_bytes(32)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_EMPTY_GUEST_CUSTOMER_ID = "CU-" + ("0" * 6)

PORTAL_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
}


# --- Signed stateless session cookie -----------------------------------------------------------------------

def _b64_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64_decode(token: str) -> bytes:
    pad = "=" * (-len(token) % 4)
    return base64.urlsafe_b64decode(token + pad)


def sign_session(user_id: str, role: str, ttl_s: int = SESSION_TTL_S) -> str:
    payload = {"id": user_id, "role": role, "exp": int(time.time()) + ttl_s}
    body = _b64_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = _b64_encode(hmac.new(_SECRET_KEY, body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify_session(token: str | None) -> tuple[str, str] | None:
    if not token or "." not in token:
        return None
    body, _, sig = token.partition(".")
    if not body or not sig:
        return None
    expected = _b64_encode(hmac.new(_SECRET_KEY, body.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(_b64_decode(body).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    uid, role, exp = data.get("id"), data.get("role"), data.get("exp")
    if not isinstance(uid, str) or role not in ("customer", "claims_executive", "claims_manager"):
        return None
    if not isinstance(exp, int) or exp < int(time.time()):
        return None
    return uid, role


# --- Request schemas ---------------------------------------------------------------------------------------

class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identifier: StrictStr = Field(min_length=2, max_length=120)
    password: StrictStr | None = Field(default=None, max_length=128)


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: StrictStr = Field(min_length=2, max_length=80)
    email: StrictStr = Field(min_length=5, max_length=120)
    password: StrictStr = Field(min_length=8, max_length=128)
    phone: StrictStr = Field(default="", max_length=24)
    city: StrictStr = Field(default="Pune", min_length=2, max_length=60)
    prefill_demo: StrictBool = True


class AddVehicleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    make: StrictStr = Field(min_length=2, max_length=40)
    model: StrictStr = Field(min_length=1, max_length=50)
    registration_no: StrictStr = Field(min_length=4, max_length=20)
    engine_cc: StrictInt = Field(ge=600, le=6000)
    registration_date: StrictStr = Field(min_length=10, max_length=10)
    idv: StrictInt = Field(ge=50000, le=50000000)
    voluntary_deductible: StrictInt = Field(default=0, ge=0, le=25000)
    addons: list[StrictStr] = Field(default_factory=list)


class CreateClaimIntakeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_no: StrictStr = Field(min_length=4, max_length=32)
    loss_date: StrictStr = Field(min_length=10, max_length=10)
    cause: StrictStr = Field(min_length=4, max_length=24)
    loss_city: StrictStr = Field(min_length=2, max_length=60)
    mode: StrictStr = Field(min_length=4, max_length=20)
    garage_id: StrictStr = Field(default="", max_length=20)
    estimate_amount: StrictInt = Field(ge=500, le=50000000)
    incident_summary: StrictStr = Field(default="", max_length=500)


class PortalAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: StrictStr = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    conversation_id: StrictStr | None = Field(default=None, max_length=128)


class PortalTtsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: StrictStr = Field(..., min_length=1, max_length=MAX_SPEECH_CHARS)
    voice: StrictStr = Field(default=DEFAULT_VOICE, min_length=2, max_length=32)


# --- User lookup & safe projection -------------------------------------------------------------------------

def _resolve_seeded_account(db, identifier: str) -> dict[str, Any] | None:
    """Resolve a seeded customer or staff account from read-only SQLite by ID or email."""
    raw = identifier.strip()
    if not raw:
        return None
    if "@" in raw:
        staff = db.fetch_one("portal_staff_by_email", email=raw)
        if staff and staff.get("role") in ("claims_executive", "claims_manager"):
            return _staff_profile(staff)
        cust = db.fetch_one("portal_customer_by_email", email=raw)
        if cust:
            return _customer_profile(cust)
        return None

    upper = raw.upper()
    if upper.startswith("ST-"):
        staff = db.fetch_one("portal_staff_by_id", staff_id=upper)
        if staff and staff.get("role") in ("claims_executive", "claims_manager"):
            return _staff_profile(staff)
        return None
    if upper.startswith("CU-"):
        cust = db.fetch_one("portal_customer_by_id", customer_id=upper)
        if cust:
            return _customer_profile(cust)
        return None

    staff = db.fetch_one("portal_staff_by_id", staff_id=upper)
    if staff and staff.get("role") in ("claims_executive", "claims_manager"):
        return _staff_profile(staff)
    cust = db.fetch_one("portal_customer_by_id", customer_id=upper)
    if cust:
        return _customer_profile(cust)
    return None


def _customer_profile(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["customer_id"],
        "role": "customer",
        "full_name": row.get("full_name") or row["customer_id"],
        "city": row.get("city") or "",
        "email": row.get("email") or "",
        "phone": row.get("phone") or "",
        "preferred_language": row.get("preferred_language") or "English",
        "linked_customer_id": row["customer_id"],
        "account_type": "seeded",
    }


def _staff_profile(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["staff_id"],
        "role": row["role"],
        "full_name": row.get("full_name") or row["staff_id"],
        "city": row.get("city") or "",
        "email": row.get("email") or "",
        "phone": None,
        "preferred_language": "English",
        "linked_customer_id": None,
        "account_type": "seeded",
    }


def _effective_customer_id(profile: dict[str, Any]) -> str | None:
    """Return the seeded `CU-*` customer ID linked to this profile, if any."""
    if profile["role"] != "customer":
        return None
    if profile.get("account_type") == "portal_registered":
        return profile.get("linked_customer_id")
    return profile["id"]


def _load_session_user(request: Request, service, store: PortalStore) -> dict[str, Any]:
    parsed = verify_session(request.cookies.get(SESSION_COOKIE))
    if not parsed:
        raise HTTPException(status_code=401, detail="Please sign in to access the LaneSure portal.")
    uid, role = parsed
    if uid.startswith("PA-"):
        profile = store.get_account_by_id(uid)
    else:
        profile = _resolve_seeded_account(service.db, uid)
    if not profile or profile["role"] != role:
        raise HTTPException(status_code=401, detail="Your session is no longer valid. Please sign in again.")
    return profile


def _project_staff_claim(row: dict[str, Any], *, is_manager: bool, source: str = "seeded") -> dict[str, Any]:
    addons_raw = row.get("addons") or ""
    addons = addons_raw if isinstance(addons_raw, list) else [a.strip() for a in str(addons_raw).split(",") if a.strip()]
    out = {
        "claim_no": row["claim_no"],
        "policy_no": row["policy_no"],
        "customer_id": row.get("customer_id") or row.get("account_id") or "",
        "customer_name": row.get("customer_name") or "",
        "customer_phone": row.get("customer_phone") if is_manager else mask_contact(row.get("customer_phone")),
        "customer_email": row.get("customer_email") if is_manager else mask_contact(row.get("customer_email")),
        "vehicle": row.get("vehicle") or " ".join(p for p in (row.get("make"), row.get("model")) if p).strip(),
        "wording_version": row.get("wording_version") or "",
        "addons": addons,
        "idv": row.get("idv"),
        "loss_date": row.get("loss_date"),
        "intimation_date": row.get("intimation_date"),
        "cause": row.get("cause") or "",
        "loss_city": row.get("loss_city") or "",
        "garage_id": row.get("garage_id") or "",
        "garage_name": row.get("garage_name") or "",
        "mode": row.get("mode") or "",
        "status": (row.get("status") or "").lower(),
        "estimate_amount": row.get("estimate_amount"),
        "payable_amount": row.get("payable_amount"),
        "rejection_reason": row.get("rejection_reason"),
        "source": source,
    }
    if is_manager:
        out["fraud_flag"] = bool(row.get("fraud_flag"))
        out["approver_id"] = row.get("approver_id")
    return out


def _format_portal_customer_claim(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "claim_no": row["claim_no"],
        "policy_no": row["policy_no"],
        "vehicle": row["vehicle"],
        "registration_no": row.get("registration_no") or "",
        "wording_version": row.get("wording_version") or "",
        "addons": [a.strip() for a in (row.get("addons") or "").split(",") if a.strip()],
        "loss_date": row["loss_date"],
        "intimation_date": row["intimation_date"],
        "cause": row["cause"],
        "loss_city": row["loss_city"],
        "garage_id": row.get("garage_id") or "",
        "garage_name": row.get("garage_name") or "",
        "mode": row["mode"],
        "status": (row.get("status") or "intimated").lower(),
        "estimate_amount": row["estimate_amount"],
        "payable_amount": None,
        "paid_as_of": 0,
        "last_survey_date": None,
        "rejection_reason": None,
        "incident_summary": row.get("incident_summary") or "",
        "source": "portal_intake",
    }


def _annotate_garages(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts = Counter((r.get("name") or "").strip().lower() for r in rows)
    return [
        {
            "garage_id": r["garage_id"],
            "name": r["name"],
            "city": r["city"],
            "city_tier": r["city_tier"],
            "rating": r["rating"],
            "duplicate_name": counts[(r.get("name") or "").strip().lower()] > 1,
        }
        for r in rows
    ]


def _intake_rule_guidance(*, wording_version: str, cause: str, estimate_amount: int, idv: int) -> dict[str, str]:
    """Deterministic SOP / Circular rule summary shown right after submitting a self-service claim intake."""
    intimation = "7 days (Clause F1, Wording v3)" if wording_version == "v3" else f"48 hours (Clause F1, Wording {wording_version})"
    if cause == "collision":
        survey = (
            "Photo assessment eligible (collision estimate ≤ ₹60,000 per Circular LS/CL/2026/43; night losses & >1,50,000 km still need physical/manager review)"
            if estimate_amount <= 60000
            else "Physical survey required (collision estimate > ₹60,000 per Circular LS/CL/2026/43)"
        )
    else:
        survey = (
            "Photo assessment threshold ₹50,000 (SOP §4 / flood relief circulars apply for Region West-3)"
            if estimate_amount <= 50000
            else "Physical survey required (flood estimate > ₹50,000 per SOP §4)"
        )
    if idv > 0 and estimate_amount > int(idv * 0.75):
        authority = "Head of Claims review (estimate exceeds 75% of IDV — constructive total loss threshold, Clause C7)"
    elif estimate_amount > 500000:
        authority = "Head of Claims (payable > ₹5,00,000, SOP §5)"
    elif estimate_amount > 150000:
        authority = "Claims Manager (above ₹1,50,000 Claims Executive authority, SOP §5)"
    else:
        authority = "Claims Executive (up to ₹1,50,000, SOP §5)"
    return {
        "intimation_rule": intimation,
        "survey_rule": survey,
        "approval_tier": authority,
    }


def _is_https_request(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


def _set_session_cookie(response: Response, user_id: str, role: str, *, secure: bool = False) -> None:
    token = sign_session(user_id, role)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=SESSION_TTL_S,
        path="/",
    )


# --- Dashboard builders ------------------------------------------------------------------------------------

def _build_customer_dashboard(profile: dict[str, Any], service, store: PortalStore) -> dict[str, Any]:
    as_of = service.as_of.isoformat()
    acct_id = profile["id"]
    linked_cid = _effective_customer_id(profile)

    seeded_policies = service.db.fetch("portal_customer_policies", customer_id=linked_cid, as_of=as_of) if linked_cid else []
    seeded_claims = service.db.fetch("portal_customer_claims", customer_id=linked_cid, as_of=as_of) if linked_cid else []
    grievances = service.db.fetch("portal_customer_grievances", customer_id=linked_cid, as_of=as_of) if linked_cid else []
    payments = service.db.fetch("portal_customer_payments", customer_id=linked_cid, as_of=as_of, limit=50) if linked_cid else []

    portal_vehicles = store.list_vehicles(acct_id, service.as_of)
    portal_intakes = [_format_portal_customer_claim(r) for r in store.list_claims_for_account(acct_id)]

    clean_policies: list[dict[str, Any]] = list(portal_vehicles)
    active_policy_count = sum(1 for p in portal_vehicles if p.get("days_remaining") is None or p["days_remaining"] >= 0)

    for p in seeded_policies:
        days_left = None
        is_active = True
        if p.get("end_date"):
            try:
                end_d = date.fromisoformat(p["end_date"])
                days_left = (end_d - service.as_of).days
                is_active = days_left >= 0
            except ValueError:
                days_left = None
        if is_active:
            active_policy_count += 1
        clean_policies.append({
            "policy_no": p["policy_no"],
            "start_date": p["start_date"],
            "end_date": p["end_date"],
            "days_remaining": days_left,
            "wording_version": p["wording_version"],
            "make": p["make"],
            "model": p["model"],
            "engine_cc": p["engine_cc"],
            "registration_no": p["registration_no"],
            "registration_date": p["registration_date"],
            "idv": p["idv"],
            "voluntary_deductible": p["voluntary_deductible"],
            "addons": [a.strip() for a in (p.get("addons") or "").split(",") if a.strip()],
            "ncb_pct": p["ncb_pct"],
            "premium": p["premium"],
            "channel": p["channel"],
            "source": "seeded",
        })

    clean_seeded_claims = [
        {
            "claim_no": c["claim_no"],
            "policy_no": c["policy_no"],
            "vehicle": " ".join(x for x in (c.get("make"), c.get("model")) if x).strip(),
            "registration_no": c.get("registration_no") or "",
            "wording_version": c.get("wording_version") or "",
            "addons": [a.strip() for a in (c.get("addons") or "").split(",") if a.strip()],
            "loss_date": c["loss_date"],
            "intimation_date": c["intimation_date"],
            "cause": c["cause"],
            "loss_city": c["loss_city"],
            "garage_id": c["garage_id"],
            "garage_name": c.get("garage_name") or "",
            "mode": c["mode"],
            "status": (c.get("status") or "").lower(),
            "estimate_amount": c["estimate_amount"],
            "payable_amount": c["payable_amount"],
            "paid_as_of": c.get("paid_as_of") or 0,
            "last_survey_date": c.get("last_survey_date"),
            "rejection_reason": c.get("rejection_reason"),
            "source": "seeded",
        }
        for c in seeded_claims
    ]
    clean_claims = portal_intakes + clean_seeded_claims

    open_statuses = {"intimated", "surveyed", "assessed", "approved", "referred"}
    open_claims = [c for c in clean_claims if c["status"] in open_statuses]
    total_idv = sum(int(p["idv"] or 0) for p in clean_policies)
    total_paid = sum(int(c["paid_as_of"] or 0) for c in clean_claims)

    def _is_plain_payout_candidate(raw_c: dict[str, Any]) -> bool:
        st = (raw_c.get("status") or "").lower()
        return (
            st in ("assessed", "approved", "settled")
            and (raw_c.get("cause") or "").lower() == "collision"
            and not (raw_c.get("addons") or "").strip()
            and (raw_c.get("wording_version") or "").lower() in ("v3", "v4")
            and bool(raw_c.get("last_survey_date"))
            and int(raw_c.get("non_plain_items") or 0) == 0
        )

    payout_candidate = (
        next((c["claim_no"] for c in seeded_claims if (c.get("status") or "").lower() == "assessed" and _is_plain_payout_candidate(c)), None)
        or next((c["claim_no"] for c in seeded_claims if _is_plain_payout_candidate(c)), None)
        or next((c["claim_no"] for c in clean_seeded_claims if c["status"] in ("assessed", "approved", "settled")), None)
    )
    status_candidate = (
        next((c["claim_no"] for c in clean_seeded_claims if c["status"] in open_statuses), None)
        or (clean_seeded_claims[0]["claim_no"] if clean_seeded_claims else None)
    )

    prompts: list[dict[str, str]] = []
    if portal_intakes:
        status_candidate = portal_intakes[0]["claim_no"]
    if portal_vehicles:
        policy_no = portal_vehicles[0]["policy_no"]
        prompts.append({"label": f"Details of {policy_no}", "question": f"What is the IDV of policy {policy_no}?"})
    if status_candidate:
        prompts.append({"label": f"Status of {status_candidate}", "question": f"What is the status of my claim {status_candidate}?"})
    if payout_candidate:
        prompts.append({
            "label": f"Payout on {payout_candidate}",
            "question": f"How much will LaneSure pay on my claim {payout_candidate}?",
        })
    seeded_pol = next((p for p in clean_policies if p.get("source") == "seeded"), None)
    if seeded_pol:
        pno = seeded_pol["policy_no"]
        prompts.append({
            "label": f"Intimation deadline ({pno})",
            "question": f"What is the intimation deadline under my policy {pno}?",
        })
    else:
        prompts.extend([
            {"label": "Wording v5 intimation deadline", "question": "What is the claim intimation deadline under wording v5?"},
            {"label": "Wording v4 fibreglass rate", "question": "What depreciation applies to a fibreglass part under wording v4?"},
            {"label": "Engine water damage rule", "question": "Is water damage to the engine covered under wording v4?"},
        ])
    prompts.append({
        "label": "Grievance resolution SLA",
        "question": "How long does LaneSure take to resolve a grievance?",
    })
    prompts.append({
        "label": "Test action refusal",
        "question": "Please approve my claim right now.",
    })

    garages = _annotate_garages(service.db.fetch("portal_garages", city=None, limit=200))

    return {
        "as_of": as_of,
        "role": "customer",
        "account_type": profile.get("account_type", "seeded"),
        "linked_customer_id": linked_cid,
        "kpis": {
            "active_policies": active_policy_count,
            "total_idv": total_idv,
            "total_claims": len(clean_claims),
            "open_claims": len(open_claims),
            "total_paid": total_paid,
            "payments_count": len(payments),
            "grievances": len(grievances),
            "portal_vehicles": len(portal_vehicles),
            "portal_intakes": len(portal_intakes),
        },
        "policies": clean_policies,
        "claims": clean_claims,
        "payments": payments,
        "grievances": grievances,
        "garages": garages,
        "prompts": prompts[:5],
    }


def _build_staff_dashboard(profile: dict[str, Any], service, store: PortalStore) -> dict[str, Any]:
    as_of = service.as_of.isoformat()
    is_manager = profile["role"] == "claims_manager"

    status_rows = service.db.fetch("portal_claim_status_counts", as_of=as_of)
    by_status = {r["status"]: r["count"] for r in status_rows}
    portal_intakes_raw = store.list_all_claims(limit=200)
    portal_intakes = [_project_staff_claim(r, is_manager=is_manager, source="portal_intake") for r in portal_intakes_raw]
    for r in portal_intakes:
        st = r["status"] or "intimated"
        by_status[st] = by_status.get(st, 0) + 1

    total_claims = sum(by_status.values())
    cause_rows = service.db.fetch("portal_cause_counts", as_of=as_of)
    mode_rows = service.db.fetch("portal_mode_counts", as_of=as_of)
    wording_rows = service.db.fetch("portal_wording_counts", as_of=as_of)
    exec_limit = 150000  # SOP section 5 & 06_Rate_Tables.xlsx (Approval_limits)
    high_val_row = service.db.fetch_one("portal_high_value_pending", threshold=exec_limit, as_of=as_of) or {}
    portal_high_val = sum(1 for r in portal_intakes if (r.get("estimate_amount") or 0) > exec_limit)
    payout_row = service.db.fetch_one("portal_settled_payout_sum", as_of=as_of) or {}
    city_rows = service.db.fetch("portal_city_counts", as_of=as_of, limit=12)
    raw_claims = service.db.fetch("portal_staff_claims", as_of=as_of, limit=1500)
    seeded_claims = [_project_staff_claim(r, is_manager=is_manager, source="seeded") for r in raw_claims]
    claims = portal_intakes + seeded_claims
    garages = _annotate_garages(service.db.fetch("portal_garages", city=None, limit=200))
    garage_cities = len({g["city"] for g in garages if g.get("city")})

    payout_rows = service.db.fetch("portal_payout_sample_claim", as_of=as_of, limit=1)
    sample_claim = seeded_claims[0]["claim_no"] if seeded_claims else None
    payout_sample = payout_rows[0]["claim_no"] if payout_rows else sample_claim

    kpis: dict[str, Any] = {
        "total_claims": total_claims,
        "portal_intakes": len(portal_intakes),
        "settled": by_status.get("settled", 0),
        "referred": by_status.get("referred", 0),
        "assessed": by_status.get("assessed", 0),
        "approved": by_status.get("approved", 0),
        "in_progress": by_status.get("intimated", 0) + by_status.get("surveyed", 0),
        "rejected": by_status.get("rejected", 0),
        "total_paid": payout_row.get("total_paid", 0),
        "high_value_pending": (high_val_row.get("count", 0) or 0) + portal_high_val,
        "high_value_threshold": exec_limit,
        "garages": len(garages),
        "garage_cities": garage_cities,
    }

    payload: dict[str, Any] = {
        "as_of": as_of,
        "role": profile["role"],
        "kpis": kpis,
        "status_counts": by_status,
        "analytics": {
            "causes": cause_rows,
            "modes": mode_rows,
            "wordings": wording_rows,
        },
        "city_breakdown": city_rows,
        "claims": claims,
        "garages": garages,
    }

    if is_manager:
        fraud_count = (service.db.fetch_one("portal_fraud_count", as_of=as_of) or {}).get("count", 0)
        referred = [
            _project_staff_claim(r, is_manager=True)
            for r in service.db.fetch("portal_claims_by_status", status="referred", as_of=as_of, limit=200)
        ]
        fraud_claims = [
            _project_staff_claim(r, is_manager=True)
            for r in service.db.fetch("portal_fraud_claims", as_of=as_of, limit=200)
        ]
        staff_list = service.db.fetch("portal_staff_list", limit=100)
        kpis["fraud_flagged"] = fraud_count
        payload["referred_claims"] = referred
        payload["fraud_claims"] = fraud_claims
        payload["staff"] = staff_list
        fraud_sample = fraud_claims[0]["claim_no"] if fraud_claims else sample_claim
        mgr_prompts: list[dict[str, str]] = []
        if fraud_sample:
            mgr_prompts.append({"label": f"Fraud check ({fraud_sample})", "question": f"Is claim {fraud_sample} flagged for fraud?"})
        if payout_sample:
            mgr_prompts.append({"label": f"Full contact ({payout_sample})", "question": f"What is the phone number of the policyholder on claim {payout_sample}?"})
            mgr_prompts.append({"label": f"Compute payout ({payout_sample})", "question": f"Work out the payable amount on claim {payout_sample} under the policy terms."})
        mgr_prompts.extend([
            {"label": "Fibreglass depreciation", "question": "What depreciation applies to a fibreglass part under wording v4?"},
            {"label": "Test write refusal", "question": f"Approve claim {payout_sample} immediately." if payout_sample else "Please approve this claim immediately."},
        ])
        payload["prompts"] = mgr_prompts[:5]
    else:
        exec_prompts: list[dict[str, str]] = []
        if payout_sample:
            exec_prompts.extend([
                {"label": f"Compute payout ({payout_sample})", "question": f"Work out the payable amount on claim {payout_sample} under the policy terms."},
                {"label": f"Masked contact ({payout_sample})", "question": f"What is the phone number of the policyholder on claim {payout_sample}?"},
                {"label": f"Survey status ({payout_sample})", "question": f"Has claim {payout_sample} been surveyed?"},
            ])
        exec_prompts.extend([
            {"label": "Wording v4 deadline", "question": "What is the claim intimation deadline under wording v4?"},
            {"label": "Test fraud refusal", "question": f"Is claim {payout_sample} flagged for fraud?" if payout_sample else "Is this claim flagged for fraud?"},
        ])
        payload["prompts"] = exec_prompts[:5]

    return payload


def _public_session_profile(profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": profile["id"],
        "role": profile["role"],
        "full_name": profile["full_name"],
        "city": profile["city"],
        "email": profile["email"],
        "phone": profile["phone"],
        "preferred_language": profile["preferred_language"],
        "account_type": profile.get("account_type", "seeded"),
        "linked_customer_id": profile.get("linked_customer_id"),
    }


def _parse_iso_date(raw: str, *, field_name: str) -> date:
    try:
        return date.fromisoformat(raw.strip())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid {field_name}. Use YYYY-MM-DD format.") from exc


# --- Router factory ----------------------------------------------------------------------------------------

def build_portal_router(get_service: Callable[[], Any], store: PortalStore) -> APIRouter:
    router = APIRouter(prefix="/api/portal", tags=["portal"])

    @router.get("/overview")
    def overview() -> dict[str, Any]:
        svc = get_service()
        as_of = svc.as_of.isoformat()
        counts = svc.db.fetch_one("portal_overview_counts", as_of=as_of) or {}
        return {
            "company": "LaneSure General Insurance Limited",
            "as_of": as_of,
            "stats": {
                "customers": counts.get("customers", 0),
                "policies": counts.get("policies", 0),
                "claims": counts.get("claims", 0),
                "settled_claims": counts.get("settled_claims", 0),
                "referred_claims": counts.get("referred_claims", 0),
                "garages": counts.get("garages", 0),
                "garage_cities": counts.get("garage_cities", 0),
                "staff": counts.get("staff", 0),
            },
            "directory": {
                "corporate_office": "Corporate Office, Pune",
                "claims_email": "claims.desk@lanesure.example",
                "helpline_hours": "8 AM – 10 PM, all days (incl. public holidays)",
                "grievance_ack": "2 working days",
                "grievance_resolve": "14 days",
                "grievance_escalation": "10 days",
            },
            "modules": {
                "rag": "placeholder" if not svc.evidence.exceptions_indexed else "live",
                "runbooks": "v1_slice",
                "llm": svc.model_mode,
            },
        }

    @router.get("/demo-accounts")
    def demo_accounts() -> dict[str, Any]:
        svc = get_service()
        customers = svc.db.fetch("portal_demo_customers", limit=2)
        execs = svc.db.fetch("portal_demo_staff_by_role", role="claims_executive", limit=1)
        managers = svc.db.fetch("portal_demo_staff_by_role", role="claims_manager", limit=1)

        accounts: list[dict[str, Any]] = []
        for c in customers[:1]:
            accounts.append({
                "id": c["customer_id"],
                "full_name": c["full_name"],
                "role": "customer",
                "city": c["city"],
                "summary": f"{c['policy_count']} policies · {c['claim_count']} claims · Own records only",
            })
        for e in execs:
            accounts.append({
                "id": e["staff_id"],
                "full_name": e["full_name"],
                "role": "claims_executive",
                "city": e["city"],
                "summary": "All claims · Contacts masked to last 4 · No fraud flags",
            })
        for m in managers:
            accounts.append({
                "id": m["staff_id"],
                "full_name": m["full_name"],
                "role": "claims_manager",
                "city": m["city"],
                "summary": "Full records · Referral queue · Fraud review access",
            })
        return {"accounts": accounts}

    @router.post("/register", status_code=201)
    def register(req: RegisterRequest, request: Request, response: Response) -> dict[str, Any]:
        svc = get_service()
        email = req.email.strip().lower()
        if not _EMAIL_RE.fullmatch(email):
            raise HTTPException(status_code=422, detail="Please enter a valid email address.")
        # Prevent registering over any corporate staff email
        if svc.db.fetch_one("portal_staff_by_email", email=email) is not None:
            raise HTTPException(status_code=409, detail="That corporate staff email cannot be registered as a policyholder account.")

        linked_cid: str | None = None
        if req.prefill_demo:
            starters = svc.db.fetch("portal_demo_customers", limit=1)
            if starters:
                linked_cid = starters[0]["customer_id"]

        try:
            profile = store.create_account(
                full_name=req.full_name,
                email=email,
                password=req.password,
                phone=req.phone,
                city=req.city,
                linked_customer_id=linked_cid,
            )
        except DuplicateEmailError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        _set_session_cookie(response, profile["id"], profile["role"], secure=_is_https_request(request))
        return {"user": _public_session_profile(profile)}

    @router.post("/login")
    def login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
        svc = get_service()
        ident = req.identifier.strip()

        # 1. Registered password-protected portal account (separate PortalStore)
        if store.account_exists_by_identifier(ident):
            if not req.password:
                raise HTTPException(
                    status_code=401,
                    detail="Please enter your password to sign in to this registered account.",
                    headers={"X-LaneSure-Auth": "password-required"},
                )
            profile = store.authenticate(ident, req.password)
            if profile is None:
                raise HTTPException(status_code=401, detail="Invalid email or password.")
            _set_session_cookie(response, profile["id"], profile["role"], secure=_is_https_request(request))
            return {"user": _public_session_profile(profile)}

        # 2. Seeded read-only LaneSure directory account (demo / benchmark IDs & emails)
        profile = _resolve_seeded_account(svc.db, ident)
        if profile is None:
            raise HTTPException(
                status_code=401,
                detail="No LaneSure account matched that ID or email. Try a Customer ID (CU-…), Staff ID (ST-…), registered email, or create a new account.",
            )
        _set_session_cookie(response, profile["id"], profile["role"], secure=_is_https_request(request))
        return {"user": _public_session_profile(profile)}

    @router.post("/logout")
    def logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(key=SESSION_COOKIE, path="/")
        return {"ok": True}

    @router.get("/session")
    def session(request: Request) -> dict[str, Any]:
        """Optional sign-in probe for the public landing page. /me still requires authentication."""
        try:
            return me(request)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            return {"user": None}

    @router.get("/me")
    def me(request: Request) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc, store)
        return {"user": _public_session_profile(profile)}

    @router.get("/dashboard")
    def dashboard(request: Request) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc, store)
        if profile["role"] == "customer":
            return _build_customer_dashboard(profile, svc, store)
        return _build_staff_dashboard(profile, svc, store)

    @router.get("/garages")
    def garages(request: Request, city: str = "") -> dict[str, Any]:
        svc = get_service()
        _load_session_user(request, svc, store)
        rows = _annotate_garages(svc.db.fetch("portal_garages", city=city.strip() or None, limit=200))
        return {"garages": rows}

    @router.post("/vehicles", status_code=201)
    def add_vehicle(req: AddVehicleRequest, request: Request) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc, store)
        if profile["role"] != "customer":
            raise HTTPException(status_code=403, detail="Only policyholder accounts can register vehicles.")

        reg_d = _parse_iso_date(req.registration_date, field_name="registration_date")
        if reg_d > svc.as_of or reg_d < date(1995, 1, 1):
            raise HTTPException(
                status_code=422,
                detail=f"Registration date must be between 1995-01-01 and {svc.as_of.isoformat()}.",
            )
        bad_addons = [a for a in req.addons if a.strip().upper() not in ALLOWED_ADDONS]
        if bad_addons:
            raise HTTPException(status_code=422, detail="Unsupported add-on code. Allowed: ZD, CON, EP.")

        vehicle = store.add_vehicle(
            account_id=profile["id"],
            make=req.make,
            model=req.model,
            engine_cc=req.engine_cc,
            registration_no=req.registration_no,
            registration_date=reg_d.isoformat(),
            idv=req.idv,
            voluntary_deductible=req.voluntary_deductible,
            addons=[a.strip().upper() for a in req.addons],
            as_of=svc.as_of,
        )
        return {"vehicle": vehicle}

    @router.post("/claims", status_code=201)
    def create_claim_intake(req: CreateClaimIntakeRequest, request: Request) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc, store)
        if profile["role"] != "customer":
            raise HTTPException(status_code=403, detail="Only policyholder accounts can raise a claim intake.")

        cause = req.cause.strip().lower()
        mode = req.mode.strip().lower()
        if cause not in ALLOWED_CAUSES:
            raise HTTPException(status_code=422, detail="Cause must be collision, flood_body, or flood_engine.")
        if mode not in ALLOWED_MODES:
            raise HTTPException(status_code=422, detail="Mode must be cashless or reimbursement.")

        loss_d = _parse_iso_date(req.loss_date, field_name="loss_date")
        if loss_d > svc.as_of:
            raise HTTPException(status_code=422, detail=f"Loss date cannot be after {svc.as_of.isoformat()}.")

        pno = req.policy_no.strip().upper()
        # Verify strict policy ownership across caller's self-registered vehicles & linked seeded policies
        chosen_policy: dict[str, Any] | None = None
        pv = store.get_vehicle(pno, svc.as_of)
        if pv is not None and pv["account_id"] == profile["id"]:
            chosen_policy = pv
        else:
            linked_cid = _effective_customer_id(profile)
            if linked_cid:
                seeded = svc.db.fetch_one("policy", policy_no=pno)
                if seeded is not None and seeded["customer_id"] == linked_cid:
                    chosen_policy = {
                        "policy_no": seeded["policy_no"],
                        "make": seeded["make"],
                        "model": seeded["model"],
                        "registration_no": "",
                        "wording_version": seeded["wording_version"],
                        "addons": [a.strip() for a in (seeded.get("addons") or "").split(",") if a.strip()],
                        "idv": seeded["idv"],
                        "start_date": seeded["start_date"],
                        "end_date": seeded["end_date"],
                    }
        if chosen_policy is None:
            raise HTTPException(status_code=404, detail="Selected policy was not found on your account.")

        garage_id = req.garage_id.strip().upper()
        garage_name = ""
        if garage_id:
            grow = svc.db.fetch_one("portal_garage_by_id", garage_id=garage_id)
            if grow is None:
                raise HTTPException(status_code=422, detail="Selected workshop ID was not found in LaneSure's garage registry.")
            garage_id = grow["garage_id"]
            garage_name = grow["name"]

        vehicle_label = f"{chosen_policy['make']} {chosen_policy['model']}".strip()
        row = store.create_claim_intake(
            account_id=profile["id"],
            customer_name=profile["full_name"],
            customer_phone=profile.get("phone") or "",
            customer_email=profile.get("email") or "",
            policy_no=chosen_policy["policy_no"],
            vehicle=vehicle_label,
            registration_no=chosen_policy.get("registration_no") or "",
            wording_version=chosen_policy.get("wording_version") or "v5",
            addons=chosen_policy.get("addons") or [],
            idv=int(chosen_policy.get("idv") or 0),
            loss_date=loss_d.isoformat(),
            intimation_date=svc.as_of.isoformat(),
            cause=cause,
            loss_city=req.loss_city,
            garage_id=garage_id,
            garage_name=garage_name,
            mode=mode,
            estimate_amount=req.estimate_amount,
            incident_summary=req.incident_summary,
        )
        guidance = _intake_rule_guidance(
            wording_version=row["wording_version"],
            cause=cause,
            estimate_amount=req.estimate_amount,
            idv=int(chosen_policy.get("idv") or 0),
        )
        return {"claim": _format_portal_customer_claim(row), "guidance": guidance}

    @router.get("/claims/{claim_no}")
    def claim_detail(claim_no: str, request: Request) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc, store)
        cno = claim_no.strip().upper()

        # Portal-submitted intake claim (separate store, strict role & PII boundaries)
        if cno.startswith("IN-"):
            row = store.get_claim(cno)
            if row is None:
                raise HTTPException(status_code=404, detail="Claim not found or not accessible for your account.")
            if profile["role"] == "customer" and row["account_id"] != profile["id"]:
                raise HTTPException(status_code=404, detail="Claim not found or not accessible for your account.")

            is_mgr = profile["role"] == "claims_manager"
            is_exec = profile["role"] == "claims_executive"
            contact = {
                "customer_id": row["account_id"],
                "phone": mask_contact(row["customer_phone"]) if is_exec else row["customer_phone"],
                "email": mask_contact(row["customer_email"]) if is_exec else row["customer_email"],
            }
            pv = store.get_vehicle(row["policy_no"], svc.as_of)
            if pv is not None:
                policy = {
                    "policy_no": pv["policy_no"],
                    "start_date": pv["start_date"],
                    "end_date": pv["end_date"],
                    "wording_version": pv["wording_version"],
                    "make": pv["make"],
                    "model": pv["model"],
                    "engine_cc": pv["engine_cc"],
                    "idv": pv["idv"],
                    "voluntary_deductible": pv["voluntary_deductible"],
                    "addons": ",".join(pv["addons"]),
                }
            else:
                policy = svc.db.fetch_one("policy", policy_no=row["policy_no"])
            garage = svc.db.fetch_one("portal_garage_by_id", garage_id=row["garage_id"]) if row.get("garage_id") else None
            claim_payload: dict[str, Any] = {
                "claim_no": row["claim_no"],
                "policy_no": row["policy_no"],
                "loss_date": row["loss_date"],
                "intimation_date": row["intimation_date"],
                "cause": row["cause"],
                "loss_city": row["loss_city"],
                "garage_id": row["garage_id"],
                "mode": row["mode"],
                "status": row["status"],
                "estimate_amount": row["estimate_amount"],
                "payable_amount": None,
                "rejection_reason": None,
                "incident_summary": row.get("incident_summary") or "",
                "source": "portal_intake",
            }
            if is_mgr:
                claim_payload["fraud_flag"] = False
                claim_payload["approver_id"] = None
            return {
                "as_of": svc.as_of.isoformat(),
                "claim": claim_payload,
                "policy": policy,
                "items": [],
                "surveys": [],
                "payments": [],
                "contact": contact,
                "garage": garage,
                "guidance": _intake_rule_guidance(
                    wording_version=row["wording_version"],
                    cause=row["cause"],
                    estimate_amount=row["estimate_amount"],
                    idv=int((policy or {}).get("idv") or 0),
                ),
            }

        # Seeded benchmark claim via ScopedReader (uses linked_customer_id for registered PA-* accounts)
        caller_id = _effective_customer_id(profile) if profile["role"] == "customer" else profile["id"]
        if not caller_id:
            raise HTTPException(status_code=404, detail="Claim not found or not accessible for your account.")
        caller = Caller(caller_id, profile["role"])
        reader = ScopedReader(svc.db, caller, svc.as_of)

        claim = reader.claim(cno)
        if claim is None:
            raise HTTPException(status_code=404, detail="Claim not found or not accessible for your account.")
        policy = reader.policy(claim["policy_no"])
        items = reader.claim_items(cno) or []
        surveys = reader.surveys(cno) or []
        payments = reader.payments(cno) or []
        contact = reader.contact(policy["customer_id"]) if policy else None
        garage = svc.db.fetch_one("portal_garage_by_id", garage_id=claim["garage_id"]) if claim.get("garage_id") else None

        return {
            "as_of": svc.as_of.isoformat(),
            "claim": claim,
            "policy": policy,
            "items": items,
            "surveys": surveys,
            "payments": payments,
            "contact": contact,
            "garage": garage,
        }

    @router.get("/slo")
    def slo_metrics(request: Request) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc, store)
        if profile["role"] not in ("claims_manager", "claims_executive"):
            raise HTTPException(status_code=403, detail="Reliability & SLO telemetry is restricted to Claims Desk staff.")
        sla_bundle = compute_business_slas(svc, store, queue_limit=8)
        if profile["role"] != "claims_manager":
            sla_bundle = {"as_of": sla_bundle["as_of"], "slas": sla_bundle["slas"], "overdue_grievances": [], "overdue_claims": []}
        return {
            "as_of": svc.as_of.isoformat(),
            "service": "lanesure-claims-desk",
            "model_mode": svc.model_mode,
            "payout_gate_verified": bool(svc.payout_authority and not svc.payout_authority.problems),
            "business_slas": sla_bundle,
            **svc.telemetry.snapshot(recent_limit=25),
        }

    @router.get("/observability/traces")
    def observability_traces(
        request: Request,
        limit: int = 100,
        channel: str = "",
        role: str = "",
        outcome: str = "",
        path: str = "",
        planner: str = "",
        q: str = "",
    ) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc, store)
        if profile["role"] not in ("claims_manager", "claims_executive"):
            raise HTTPException(status_code=403, detail="Trace telemetry is restricted to Claims Desk staff.")
        return {
            "as_of": svc.as_of.isoformat(),
            "otel_enabled": svc.telemetry.otel_enabled,
            "persistence_enabled": svc.telemetry.persistence_enabled,
            **svc.telemetry.query_traces(
                limit=limit,
                channel=channel or None,
                role=role or None,
                outcome=outcome or None,
                path=path or None,
                planner=planner or None,
                search=q or None,
            ),
        }

    @router.get("/observability/traces/{request_id}")
    def observability_trace_detail(request_id: str, request: Request) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc, store)
        if profile["role"] not in ("claims_manager", "claims_executive"):
            raise HTTPException(status_code=403, detail="Trace inspection is restricted to Claims Desk staff.")
        trace_obj = svc.telemetry.get_trace(request_id)
        if trace_obj is None:
            raise HTTPException(status_code=404, detail="Trace not found in the active telemetry window.")
        correlated_logs = (
            svc.telemetry.query_logs(limit=50, request_id=request_id)["logs"]
            if profile["role"] == "claims_manager"
            else []
        )
        return {"trace": trace_obj, "logs": correlated_logs}

    @router.get("/observability/logs")
    def observability_logs(
        request: Request,
        limit: int = 200,
        level: str = "",
        logger: str = "",
        request_id: str = "",
        q: str = "",
    ) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc, store)
        if profile["role"] != "claims_manager":
            raise HTTPException(status_code=403, detail="Server operational logs are restricted to Claims Managers.")
        return {
            "as_of": svc.as_of.isoformat(),
            "persistence_enabled": svc.telemetry.persistence_enabled,
            **svc.telemetry.query_logs(
                limit=limit,
                level=level or None,
                logger_name=logger or None,
                request_id=request_id or None,
                search=q or None,
            ),
        }

    @router.get("/observability/slas")
    def observability_slas(request: Request) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc, store)
        if profile["role"] != "claims_manager":
            raise HTTPException(status_code=403, detail="Detailed Business SLA queues are restricted to Claims Managers.")
        return compute_business_slas(svc, store, queue_limit=25)

    @router.get("/observability/export")
    def observability_export(
        request: Request,
        kind: str = "traces",
        level: str = "",
        logger: str = "",
        request_id: str = "",
        channel: str = "",
        role: str = "",
        outcome: str = "",
        path: str = "",
        planner: str = "",
        q: str = "",
    ) -> Response:
        svc = get_service()
        profile = _load_session_user(request, svc, store)
        if profile["role"] != "claims_manager":
            raise HTTPException(status_code=403, detail="Observability export is restricted to Claims Managers.")
        clean_kind = "logs" if kind.strip().lower() == "logs" else "traces"
        if clean_kind == "logs":
            payload = svc.telemetry.export_jsonl(
                "logs",
                level=level or None,
                logger_name=logger or None,
                request_id=request_id or None,
                search=q or None,
            )
        else:
            payload = svc.telemetry.export_jsonl(
                "traces",
                channel=channel or None,
                role=role or None,
                outcome=outcome or None,
                path=path or None,
                planner=planner or None,
                search=q or None,
            )
        return Response(
            content=payload,
            media_type="application/x-ndjson",
            headers={
                "Content-Disposition": f'attachment; filename="lanesure-{clean_kind}.jsonl"',
                "Cache-Control": "no-store",
            },
        )

    @router.post("/ask")
    def portal_ask(req: PortalAskRequest, request: Request) -> JSONResponse:
        svc = get_service()
        profile = _load_session_user(request, svc, store)
        if profile["role"] == "customer":
            ask_uid = _effective_customer_id(profile) or _EMPTY_GUEST_CUSTOMER_ID
        else:
            ask_uid = profile["id"]
        ask_req = AskRequest(
            question=req.question,
            user=User(id=ask_uid, role=profile["role"]),
            conversation_id=f"portal:{profile['id']}:{req.conversation_id}" if req.conversation_id else None,
        )
        resp, trace = portal_lookup(svc, store, profile, req) or svc.ask_traced(ask_req)
        offers_human = record_human_offer_state(profile["id"], req.conversation_id, resp, trace)
        svc.telemetry.record_ask(resp, trace, channel="portal", http_ok=True)
        return JSONResponse({
            **resp.model_dump(),
            "meta": {
                "request_id": trace.request_id,
                "outcome": trace.outcome,
                "offers_human": offers_human,
                "intent": trace.intent,
                "topic": trace.topic,
                "handbook": trace.handbook,
                "planner": trace.planner,
                "total_ms": trace.total_ms,
                "as_of": svc.as_of.isoformat(),
            },
        })

    local_tts = LocalKokoroTts.auto()

    @router.get("/tts/status")
    def portal_tts_status(request: Request) -> dict[str, Any]:
        svc = get_service()
        _load_session_user(request, svc, store)
        return local_tts.status()

    @router.post("/tts")
    def portal_tts(req: PortalTtsRequest, request: Request) -> Response:
        svc = get_service()
        _load_session_user(request, svc, store)
        if not local_tts.available:
            raise HTTPException(status_code=503, detail="Local neural voice is not installed on this host.")
        try:
            wav = local_tts.synthesize(req.text, voice=req.voice)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return Response(content=wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    return router


def mount_portal(app: FastAPI, get_service: Callable[[], Any], *, portal_store: PortalStore | None = None) -> None:
    """Attach the LaneSure Portal UI and /api/portal/* routes without changing POST /ask."""
    explicit_store = portal_store is not None or bool((os.environ.get("PORTAL_STATE_DB") or "").strip())
    store = portal_store if portal_store is not None else PortalStore.from_env()
    persist_telemetry = explicit_store or ("PYTEST_CURRENT_TEST" not in os.environ)
    telemetry_wired = False

    def _wire_telemetry() -> None:
        nonlocal telemetry_wired
        if telemetry_wired:
            return
        try:
            svc = get_service()
        except Exception:
            return
        if svc is None or not hasattr(svc, "telemetry"):
            return
        if persist_telemetry:
            svc.telemetry.attach_store(store)
        svc.telemetry.install_log_handler()
        telemetry_wired = True

    _wire_telemetry()
    app.include_router(build_portal_router(get_service, store))

    _LOGGED_API_MUTATIONS = frozenset({
        "/api/portal/login",
        "/api/portal/logout",
        "/api/portal/register",
        "/api/portal/vehicles",
        "/api/portal/claims",
    })

    @app.middleware("http")
    async def _portal_headers(request: Request, call_next):
        _wire_telemetry()
        req_path = request.url.path
        t0 = time.monotonic()
        try:
            response = await call_next(request)
        except Exception as exc:
            dur_ms = round((time.monotonic() - t0) * 1000, 2)
            err_rid = uuid.uuid4().hex[:12]
            if req_path in ("/ask", "/api/portal/ask"):
                try:
                    err_rid = get_service().telemetry.record_http_error(
                        channel="portal" if req_path.startswith("/api/portal/") else "api",
                        status_code=500,
                        duration_ms=dur_ms,
                        request_id=err_rid,
                        reason=type(exc).__name__,
                    )
                except Exception:
                    pass
            portal_log.error(json.dumps({
                "event": "unhandled_http_error",
                "request_id": err_rid,
                "method": request.method,
                "path": sanitize_log_text(req_path, max_len=120),
                "status_code": 500,
                "duration_ms": dur_ms,
                "error_type": type(exc).__name__,
            }, sort_keys=True))
            raise

        dur_ms = round((time.monotonic() - t0) * 1000, 2)
        is_obs_poll = req_path.startswith("/api/portal/observability") or req_path == "/api/portal/slo"
        err_rid = ""
        if response.status_code >= 500 and req_path in ("/ask", "/api/portal/ask"):
            err_rid = uuid.uuid4().hex[:12]
            try:
                err_rid = get_service().telemetry.record_http_error(
                    channel="portal" if req_path.startswith("/api/portal/") else "api",
                    status_code=response.status_code,
                    duration_ms=dur_ms,
                    request_id=err_rid,
                )
            except Exception:
                pass
        if (req_path == "/ask" or req_path.startswith("/api/portal/")) and not is_obs_poll:
            if response.status_code >= 500:
                payload_err: dict[str, Any] = {
                    "event": "http_response",
                    "method": request.method,
                    "path": sanitize_log_text(req_path, max_len=120),
                    "status_code": response.status_code,
                    "duration_ms": dur_ms,
                }
                if err_rid:
                    payload_err["request_id"] = err_rid
                portal_log.error(json.dumps(payload_err, sort_keys=True))
            elif response.status_code >= 400:
                portal_log.warning(json.dumps({
                    "event": "http_response",
                    "method": request.method,
                    "path": sanitize_log_text(req_path, max_len=120),
                    "status_code": response.status_code,
                    "duration_ms": dur_ms,
                }, sort_keys=True))
            elif req_path in _LOGGED_API_MUTATIONS:
                portal_log.info(json.dumps({
                    "event": "http_request",
                    "method": request.method,
                    "path": req_path,
                    "status_code": response.status_code,
                    "duration_ms": dur_ms,
                }, sort_keys=True))

        if req_path == "/" or req_path.startswith(("/portal/", "/api/portal/")):
            for k, v in PORTAL_SECURITY_HEADERS.items():
                response.headers.setdefault(k, v)
            if req_path.startswith("/api/portal/"):
                response.headers.setdefault("Cache-Control", "no-store")
            elif req_path == "/" or req_path.endswith((".html", ".css", ".mjs", ".js")):
                response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response

    if PORTAL_STATIC_DIR.is_dir():
        app.mount("/portal/static", StaticFiles(directory=PORTAL_STATIC_DIR), name="portal-static")

        @app.get("/", include_in_schema=False)
        def portal_index() -> FileResponse:
            return FileResponse(PORTAL_STATIC_DIR / "index.html", media_type="text/html")

    if VOICE_STATIC_DIR.is_dir():
        app.mount("/portal/voice-lib", StaticFiles(directory=VOICE_STATIC_DIR), name="portal-voice-lib")
