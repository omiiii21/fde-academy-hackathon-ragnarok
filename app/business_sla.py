"""Read-only Business SLA Compliance metrics for the Claims Manager Command workspace.

Computes live compliance against LaneSure's published policy & SOP SLAs as of `service.as_of`:
- Grievance Redressal Policy (LS-GR 3, Clauses R2 & R3):
    * Acknowledgement within 2 working days
    * Resolution within 14 calendar days
    * Escalation response within 10 calendar days
- Claims Desk SOP §6 & Manual §14.3:
    * Customer status update every 48 hours (≤ 2 days since last update)
    * Settlement within 7 days of assessment/last document (assessed/approved queue)
- Policy Wording Clause F1:
    * Intimation window (≤ 7 days on Wording v3; ≤ 48 hours / 2 days on Wording v4 & v5)

Never selects free-text fields (`remarks`, `grievances.text`) and never writes to the benchmark database.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any


def _parse_date(raw: Any) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


def _working_days_between(start: date, end: date) -> int:
    if end <= start:
        return 0
    days = 0
    cur = start
    while cur < end:
        cur += timedelta(days=1)
        if cur.weekday() < 5:  # Monday=0 .. Friday=4
            days += 1
    return days


def _sla_status(compliance_pct: float | None, *, target_pct: float = 95.0, warn_pct: float = 80.0) -> str:
    if compliance_pct is None:
        return "awaiting_traffic"
    if compliance_pct >= target_pct:
        return "met"
    if compliance_pct >= warn_pct:
        return "warning"
    return "breached"


def compute_business_slas(service: Any, store: Any | None = None, *, queue_limit: int = 12) -> dict[str, Any]:
    as_of: date = service.as_of
    as_of_iso = as_of.isoformat()

    # 1. Grievance Redressal SLAs (Policy LS-GR 3, Clauses R2 & R3)
    grievances = service.db.fetch("portal_sla_grievances", as_of=as_of_iso)
    g_total = len(grievances)
    g_open_rows = [g for g in grievances if (g.get("status") or "").lower() in ("open", "escalated")]
    g_resolved = sum(1 for g in grievances if (g.get("status") or "").lower() in ("resolved", "closed"))

    g_ack_overdue = 0
    g_res_within = 0
    g_res_approaching = 0
    g_res_overdue = 0
    g_overdue_items: list[dict[str, Any]] = []

    for g in g_open_rows:
        raised = _parse_date(g.get("raised_on"))
        age_days = max(0, (as_of - raised).days) if raised else 0
        work_days = _working_days_between(raised, as_of) if raised else 0
        status_low = (g.get("status") or "").lower()
        limit_days = 10 if status_low == "escalated" else 14

        if work_days > 2:
            g_ack_overdue += 1
        if age_days > limit_days:
            g_res_overdue += 1
            sla_state = "breached"
        elif age_days >= max(1, limit_days - 4):
            g_res_approaching += 1
            sla_state = "approaching"
        else:
            g_res_within += 1
            sla_state = "within_sla"

        if sla_state in ("breached", "approaching"):
            g_overdue_items.append({
                "grievance_id": g["grievance_id"],
                "claim_no": g.get("claim_no") or "",
                "raised_on": g.get("raised_on") or "",
                "channel": g.get("channel") or "",
                "status": status_low or "open",
                "age_days": age_days,
                "sla_limit_days": limit_days,
                "sla_state": sla_state,
            })

    g_overdue_items.sort(key=lambda x: (-x["age_days"], x["grievance_id"]))
    g_compliance = round(((g_total - g_res_overdue) / g_total) * 100.0, 1) if g_total else None

    # 2. Claims Turnaround SLAs (SOP §6: 48h update cadence & 7-day settlement window)
    open_claims = service.db.fetch("portal_sla_open_claims", as_of=as_of_iso)
    portal_intakes = store.list_all_claims(limit=200) if store is not None else []
    for r in portal_intakes:
        st = (r.get("status") or "intimated").lower()
        if st in ("intimated", "surveyed", "assessed", "approved", "referred"):
            open_claims.append({
                "claim_no": r["claim_no"],
                "loss_date": r.get("loss_date"),
                "intimation_date": r.get("intimation_date"),
                "status": st,
                "last_updated": r.get("intimation_date") or as_of_iso,
                "estimate_amount": r.get("estimate_amount"),
                "loss_city": r.get("loss_city") or "",
                "fraud_flag": 0,
                "wording_version": r.get("wording_version") or "v5",
                "last_survey_date": None,
            })

    upd_total = len(open_claims)
    upd_within = 0
    upd_overdue = 0

    settle_total = 0
    settle_within = 0
    settle_overdue = 0
    claim_overdue_items: list[dict[str, Any]] = []

    for c in open_claims:
        st = (c.get("status") or "").lower()
        ref_upd = _parse_date(c.get("last_updated")) or _parse_date(c.get("intimation_date"))
        upd_age = max(0, (as_of - ref_upd).days) if ref_upd else 0
        if upd_age <= 2:
            upd_within += 1
        else:
            upd_overdue += 1

        added_overdue = False
        if st in ("assessed", "approved"):
            settle_total += 1
            ref_settle = _parse_date(c.get("last_updated")) or _parse_date(c.get("last_survey_date")) or ref_upd
            settle_age = max(0, (as_of - ref_settle).days) if ref_settle else 0
            if settle_age <= 7:
                settle_within += 1
            else:
                settle_overdue += 1
                added_overdue = True
                claim_overdue_items.append({
                    "claim_no": c["claim_no"],
                    "status": st,
                    "loss_city": c.get("loss_city") or "",
                    "last_updated": c.get("last_updated") or "",
                    "age_days": settle_age,
                    "sla_kind": "settlement_7d",
                    "sla_label": "Settlement > 7d (SOP §6)",
                    "estimate_amount": c.get("estimate_amount"),
                })
        if not added_overdue and upd_age > 2:
            claim_overdue_items.append({
                "claim_no": c["claim_no"],
                "status": st,
                "loss_city": c.get("loss_city") or "",
                "last_updated": c.get("last_updated") or "",
                "age_days": upd_age,
                "sla_kind": "update_48h",
                "sla_label": "Update > 48h (SOP §6)",
                "estimate_amount": c.get("estimate_amount"),
            })

    claim_overdue_items.sort(key=lambda x: (-x["age_days"], x["claim_no"]))
    upd_compliance = round((upd_within / upd_total) * 100.0, 1) if upd_total else None
    settle_compliance = round((settle_within / settle_total) * 100.0, 1) if settle_total else None

    # 3. Claim Intimation Timeliness (Wording Clause F1: 7d v3, 48h v4/v5)
    int_rows = list(service.db.fetch("portal_sla_intimation_window", as_of=as_of_iso))
    for r in portal_intakes:
        int_rows.append({
            "wording_version": r.get("wording_version") or "v5",
            "loss_date": r.get("loss_date"),
            "intimation_date": r.get("intimation_date"),
        })
    int_total = len(int_rows)
    int_timely = 0
    for r in int_rows:
        ld = _parse_date(r.get("loss_date"))
        id_ = _parse_date(r.get("intimation_date"))
        if not ld or not id_:
            continue
        delta = max(0, (id_ - ld).days)
        limit = 7 if (r.get("wording_version") or "").lower() == "v3" else 2
        if delta <= limit:
            int_timely += 1
    int_compliance = round((int_timely / int_total) * 100.0, 1) if int_total else None

    slas = [
        {
            "id": "grievance_resolution",
            "name": "Grievance Resolution SLA",
            "target": "≤ 14 days (Ack ≤ 2 working days · Escalation ≤ 10d)",
            "source": "14_Grievance_Redressal_Policy.pdf, Clauses R2 & R3",
            "total": g_total,
            "open": len(g_open_rows),
            "resolved": g_resolved,
            "within_sla": g_total - g_res_overdue,
            "approaching": g_res_approaching,
            "breached": g_res_overdue,
            "open_over_2_workdays": g_ack_overdue,
            "ack_overdue": g_ack_overdue,
            "compliance_pct": g_compliance,
            "status": _sla_status(g_compliance),
        },
        {
            "id": "claim_update_48h",
            "name": "Customer Update Cadence",
            "target": "Update every 48 hours on active open claims",
            "source": "04_Claims_Desk_SOP.docx §6 & Manual §14.3",
            "total": upd_total,
            "open": upd_total,
            "within_sla": upd_within,
            "breached": upd_overdue,
            "compliance_pct": upd_compliance,
            "status": _sla_status(upd_compliance),
        },
        {
            "id": "claim_settlement_7d",
            "name": "Post-Assessment Settlement SLA",
            "target": "Settle within 7 days of last document / assessment",
            "source": "04_Claims_Desk_SOP.docx §6",
            "total": settle_total,
            "open": settle_total,
            "within_sla": settle_within,
            "breached": settle_overdue,
            "compliance_pct": settle_compliance,
            "status": _sla_status(settle_compliance),
        },
        {
            "id": "intimation_window",
            "name": "Claim Intimation Timeliness",
            "target": "≤ 7 days (Wording v3) · ≤ 48 hours (Wording v4/v5)",
            "source": "Private Car Policy Wordings v3/v4/v5, Clause F1",
            "total": int_total,
            "within_sla": int_timely,
            "breached": int_total - int_timely,
            "compliance_pct": int_compliance,
            "status": _sla_status(int_compliance, target_pct=90.0, warn_pct=70.0),
        },
    ]

    return {
        "as_of": as_of_iso,
        "slas": slas,
        "overdue_grievances": g_overdue_items[:queue_limit],
        "overdue_claims": claim_overdue_items[:queue_limit],
    }
