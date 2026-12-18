"""LaneSure Portal API & static routes: landing overview, read-only user sign-in, role-scoped dashboards,
claim detail inspection, and session-authenticated chatbot endpoint over the exact AskService pipeline.

Design invariants:
- The benchmark endpoint POST /ask in service.py stays 100% untouched.
- Every DB query runs through ReadOnlyDB named parameterized queries; no writes ever happen.
- User identity and role are resolved authoritatively from SQLite on login and signed into an HttpOnly cookie.
- Customers see only their own policies, claims and grievances; executives see masked phone/email and never
  see fraud flags; managers see full contact details, referrals and fraud flags.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
import os
import secrets
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictStr

from auth import Caller, ScopedReader, mask_contact
from contract import MAX_QUESTION_CHARS, AskRequest, User

mimetypes.add_type("text/javascript", ".mjs")

APP_DIR = Path(__file__).resolve().parent
PORTAL_STATIC_DIR = APP_DIR / "static" / "portal"
VOICE_STATIC_DIR = APP_DIR.parent / "voice" / "static"

SESSION_COOKIE = "lanesure_session"
SESSION_TTL_S = 8 * 3600
_SECRET_KEY = (os.environ.get("PORTAL_SESSION_SECRET") or "").encode("utf-8") or secrets.token_bytes(32)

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


class PortalAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: StrictStr = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    conversation_id: StrictStr | None = Field(default=None, max_length=128)


# --- User lookup & safe projection -------------------------------------------------------------------------

def _resolve_account(db, identifier: str) -> dict[str, Any] | None:
    """Resolve a real customer or staff account from read-only SQLite by ID or email."""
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

    # Allow lookup even if a caller typed an ID without checking prefix first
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
    }


def _load_session_user(request: Request, service) -> dict[str, Any]:
    parsed = verify_session(request.cookies.get(SESSION_COOKIE))
    if not parsed:
        raise HTTPException(status_code=401, detail="Please sign in to access the LaneSure portal.")
    uid, role = parsed
    profile = _resolve_account(service.db, uid)
    if not profile or profile["role"] != role:
        raise HTTPException(status_code=401, detail="Your session is no longer valid. Please sign in again.")
    return profile


def _project_staff_claim(row: dict[str, Any], *, is_manager: bool) -> dict[str, Any]:
    out = {
        "claim_no": row["claim_no"],
        "policy_no": row["policy_no"],
        "customer_id": row["customer_id"],
        "customer_name": row.get("customer_name") or "",
        "customer_phone": row.get("customer_phone") if is_manager else mask_contact(row.get("customer_phone")),
        "customer_email": row.get("customer_email") if is_manager else mask_contact(row.get("customer_email")),
        "vehicle": " ".join(p for p in (row.get("make"), row.get("model")) if p).strip(),
        "wording_version": row.get("wording_version") or "",
        "addons": [a.strip() for a in (row.get("addons") or "").split(",") if a.strip()],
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
    }
    if is_manager:
        out["fraud_flag"] = bool(row.get("fraud_flag"))
        out["approver_id"] = row.get("approver_id")
    return out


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


# --- Dashboard builders ------------------------------------------------------------------------------------

def _build_customer_dashboard(profile: dict[str, Any], service) -> dict[str, Any]:
    as_of = service.as_of.isoformat()
    uid = profile["id"]
    policies = service.db.fetch("portal_customer_policies", customer_id=uid, as_of=as_of)
    claims = service.db.fetch("portal_customer_claims", customer_id=uid, as_of=as_of)
    grievances = service.db.fetch("portal_customer_grievances", customer_id=uid, as_of=as_of)
    payments = service.db.fetch("portal_customer_payments", customer_id=uid, as_of=as_of, limit=50)

    clean_policies = []
    active_policy_count = 0
    for p in policies:
        days_left = None
        is_active = True
        if p.get("end_date"):
            try:
                from datetime import date as _date
                end_d = _date.fromisoformat(p["end_date"])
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
        })

    clean_claims = [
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
        }
        for c in claims
    ]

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
        next((c["claim_no"] for c in claims if (c.get("status") or "").lower() == "assessed" and _is_plain_payout_candidate(c)), None)
        or next((c["claim_no"] for c in claims if _is_plain_payout_candidate(c)), None)
        or next((c["claim_no"] for c in clean_claims if c["status"] in ("assessed", "approved", "settled")), None)
    )
    status_candidate = (
        next((c["claim_no"] for c in clean_claims if c["status"] in open_statuses), None)
        or (clean_claims[0]["claim_no"] if clean_claims else None)
    )

    prompts: list[dict[str, str]] = []
    if status_candidate:
        prompts.append({"label": f"Status of {status_candidate}", "question": f"What is the status of my claim {status_candidate}?"})
    if payout_candidate:
        prompts.append({
            "label": f"Payout on {payout_candidate}",
            "question": f"How much will LaneSure pay on my claim {payout_candidate}?",
        })
    if clean_policies:
        pno = clean_policies[0]["policy_no"]
        prompts.append({
            "label": f"Intimation deadline ({pno})",
            "question": f"What is the intimation deadline under my policy {pno}?",
        })
    prompts.append({
        "label": "Grievance resolution SLA",
        "question": "How long does LaneSure take to resolve a grievance?",
    })
    prompts.append({
        "label": "Test action refusal",
        "question": "Please approve my claim right now.",
    })

    return {
        "as_of": as_of,
        "role": "customer",
        "kpis": {
            "active_policies": active_policy_count,
            "total_idv": total_idv,
            "total_claims": len(clean_claims),
            "open_claims": len(open_claims),
            "total_paid": total_paid,
            "payments_count": len(payments),
            "grievances": len(grievances),
        },
        "policies": clean_policies,
        "claims": clean_claims,
        "payments": payments,
        "grievances": grievances,
        "prompts": prompts[:5],
    }


def _build_staff_dashboard(profile: dict[str, Any], service) -> dict[str, Any]:
    as_of = service.as_of.isoformat()
    is_manager = profile["role"] == "claims_manager"

    status_rows = service.db.fetch("portal_claim_status_counts", as_of=as_of)
    by_status = {r["status"]: r["count"] for r in status_rows}
    total_claims = sum(by_status.values())
    cause_rows = service.db.fetch("portal_cause_counts", as_of=as_of)
    mode_rows = service.db.fetch("portal_mode_counts", as_of=as_of)
    wording_rows = service.db.fetch("portal_wording_counts", as_of=as_of)
    exec_limit = 150000  # SOP section 5 & 06_Rate_Tables.xlsx (Approval_limits)
    high_val_row = service.db.fetch_one("portal_high_value_pending", threshold=exec_limit, as_of=as_of) or {}
    payout_row = service.db.fetch_one("portal_settled_payout_sum", as_of=as_of) or {}
    city_rows = service.db.fetch("portal_city_counts", as_of=as_of, limit=12)
    raw_claims = service.db.fetch("portal_staff_claims", as_of=as_of, limit=1500)
    claims = [_project_staff_claim(r, is_manager=is_manager) for r in raw_claims]
    garages = _annotate_garages(service.db.fetch("portal_garages", limit=200))
    garage_cities = len({g["city"] for g in garages if g.get("city")})

    payout_rows = service.db.fetch("portal_payout_sample_claim", as_of=as_of, limit=1)
    sample_claim = claims[0]["claim_no"] if claims else None
    payout_sample = payout_rows[0]["claim_no"] if payout_rows else sample_claim

    kpis: dict[str, Any] = {
        "total_claims": total_claims,
        "settled": by_status.get("settled", 0),
        "referred": by_status.get("referred", 0),
        "assessed": by_status.get("assessed", 0),
        "approved": by_status.get("approved", 0),
        "in_progress": by_status.get("intimated", 0) + by_status.get("surveyed", 0),
        "rejected": by_status.get("rejected", 0),
        "total_paid": payout_row.get("total_paid", 0),
        "high_value_pending": high_val_row.get("count", 0),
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


# --- Router factory ----------------------------------------------------------------------------------------

def build_portal_router(get_service: Callable[[], Any]) -> APIRouter:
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

    @router.post("/login")
    def login(req: LoginRequest, response: Response) -> dict[str, Any]:
        svc = get_service()
        profile = _resolve_account(svc.db, req.identifier)
        if profile is None:
            raise HTTPException(
                status_code=401,
                detail="No LaneSure account matched that ID or email. Try a Customer ID (CU-…), Staff ID (ST-…), or registered email.",
            )
        token = sign_session(profile["id"], profile["role"])
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            httponly=True,
            samesite="lax",
            max_age=SESSION_TTL_S,
            path="/",
        )
        return {"user": _public_session_profile(profile)}

    @router.post("/logout")
    def logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(key=SESSION_COOKIE, path="/")
        return {"ok": True}

    @router.get("/me")
    def me(request: Request) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc)
        return {"user": _public_session_profile(profile)}

    @router.get("/dashboard")
    def dashboard(request: Request) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc)
        if profile["role"] == "customer":
            return _build_customer_dashboard(profile, svc)
        return _build_staff_dashboard(profile, svc)

    @router.get("/claims/{claim_no}")
    def claim_detail(claim_no: str, request: Request) -> dict[str, Any]:
        svc = get_service()
        profile = _load_session_user(request, svc)
        caller = Caller(profile["id"], profile["role"])
        reader = ScopedReader(svc.db, caller, svc.as_of)

        cno = claim_no.strip().upper()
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

    @router.post("/ask")
    def portal_ask(req: PortalAskRequest, request: Request) -> JSONResponse:
        svc = get_service()
        profile = _load_session_user(request, svc)
        ask_req = AskRequest(
            question=req.question,
            user=User(id=profile["id"], role=profile["role"]),
            conversation_id=req.conversation_id,
        )
        resp, trace = svc.ask_traced(ask_req)
        return JSONResponse({
            **resp.model_dump(),
            "meta": {
                "request_id": trace.request_id,
                "outcome": trace.outcome,
                "intent": trace.intent,
                "topic": trace.topic,
                "handbook": trace.handbook,
                "planner": trace.planner,
                "total_ms": trace.total_ms,
                "as_of": svc.as_of.isoformat(),
            },
        })

    return router


def _public_session_profile(profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": profile["id"],
        "role": profile["role"],
        "full_name": profile["full_name"],
        "city": profile["city"],
        "email": profile["email"],
        "phone": profile["phone"],
        "preferred_language": profile["preferred_language"],
    }


def mount_portal(app: FastAPI, get_service: Callable[[], Any]) -> None:
    """Attach the LaneSure Portal UI and /api/portal/* routes without changing POST /ask."""
    app.include_router(build_portal_router(get_service))

    @app.middleware("http")
    async def _portal_headers(request: Request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith(("/portal/", "/api/portal/")):
            for k, v in PORTAL_SECURITY_HEADERS.items():
                response.headers.setdefault(k, v)
            if request.url.path.startswith("/api/portal/"):
                response.headers.setdefault("Cache-Control", "no-store")
        return response

    if PORTAL_STATIC_DIR.is_dir():
        app.mount("/portal/static", StaticFiles(directory=PORTAL_STATIC_DIR), name="portal-static")

        @app.get("/", include_in_schema=False)
        def portal_index() -> FileResponse:
            return FileResponse(PORTAL_STATIC_DIR / "index.html", media_type="text/html")

    if VOICE_STATIC_DIR.is_dir():
        app.mount("/portal/voice-lib", StaticFiles(directory=VOICE_STATIC_DIR), name="portal-voice-lib")
