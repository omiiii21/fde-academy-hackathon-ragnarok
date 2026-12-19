"""Tests for Manager Observability: enriched SLI/SLOs, stage spans, PII-free logs, persistence, and Business SLAs."""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from business_sla import compute_business_slas
from portal_store import PortalStore
from service import create_app
from telemetry import TelemetryTracker, sanitize_log_text


@pytest.fixture()
def portal_store(tmp_path):
    store = PortalStore(tmp_path / "obs_portal_state.db")
    yield store
    store.close()


def _login(app, identifier: str) -> TestClient:
    c = TestClient(app)
    r = c.post("/api/portal/login", json={"identifier": identifier})
    assert r.status_code == 200, r.text
    return c


def test_sanitize_log_text_scrubs_pii_and_record_ids():
    raw = (
        "Customer arjun.k@example.com phone +91 98200 54321 or +91-982-001-2345 or 09820012345 "
        "plate MH12AB1234 KA-01-MJ-4321 asked about claim CL-26-9999901 policy LS-PC-26-999991 "
        "customer CU-99901 intake IN-26-ABCDEF req ab12cd3456ef"
    )
    cleaned = sanitize_log_text(raw)
    for secret in (
        "arjun.k@example.com", "98200", "982-001", "MH12AB1234", "KA-01-MJ-4321",
        "CL-26-9999901", "LS-PC-26-999991", "CU-99901", "IN-26-ABCDEF",
    ):
        assert secret not in cleaned
    assert "[REDACTED_EMAIL]" in cleaned
    assert "[REDACTED_PHONE]" in cleaned
    assert "[REDACTED_PLATE]" in cleaned
    assert "[REDACTED_ID]" in cleaned
    # Lowercase 12-hex request IDs must never be falsely redacted as vehicle plates
    assert "ab12cd3456ef" in cleaned


def test_observability_rbac_boundaries(service, portal_store):
    app = create_app(lambda: service, portal_store=portal_store)
    anon = TestClient(app)
    cust = _login(app, "CU-99901")
    exec_c = _login(app, "ST-901")
    mgr = _login(app, "ST-902")

    # Generate one trace so trace detail lookup has a real request_id
    ask_res = mgr.post("/api/portal/ask", json={"question": "What is the claim intimation deadline under wording v4?"})
    assert ask_res.status_code == 200
    req_id = ask_res.json()["meta"]["request_id"]
    assert req_id

    # Anonymous: 401 everywhere
    for url in (
        "/api/portal/slo",
        "/api/portal/observability/traces",
        f"/api/portal/observability/traces/{req_id}",
        "/api/portal/observability/logs",
        "/api/portal/observability/slas",
        "/api/portal/observability/export?kind=traces",
        "/api/portal/observability/export?kind=logs",
    ):
        assert anon.get(url).status_code == 401, url

    # Customer: 403 everywhere
    for url in (
        "/api/portal/slo",
        "/api/portal/observability/traces",
        f"/api/portal/observability/traces/{req_id}",
        "/api/portal/observability/logs",
        "/api/portal/observability/slas",
        "/api/portal/observability/export?kind=traces",
    ):
        assert cust.get(url).status_code == 403, url

    # Executive: allowed on /slo and PII-free traces, blocked (403) on raw server logs, manager SLAs, and export
    assert exec_c.get("/api/portal/slo").status_code == 200
    assert exec_c.get("/api/portal/slo").json()["business_slas"]["overdue_claims"] == []
    assert exec_c.get("/api/portal/observability/traces").status_code == 200
    exec_detail = exec_c.get(f"/api/portal/observability/traces/{req_id}")
    assert exec_detail.status_code == 200
    assert exec_detail.json()["logs"] == []
    assert exec_c.get("/api/portal/observability/logs").status_code == 403
    assert exec_c.get("/api/portal/observability/slas").status_code == 403
    assert exec_c.get("/api/portal/observability/export?kind=logs").status_code == 403

    # Manager: full access to traces, correlated logs, business SLAs, and NDJSON export
    assert mgr.get("/api/portal/observability/logs").status_code == 200
    assert mgr.get("/api/portal/observability/slas").status_code == 200
    mgr_detail = mgr.get(f"/api/portal/observability/traces/{req_id}")
    assert mgr_detail.status_code == 200
    detail_body = mgr_detail.json()
    assert detail_body["trace"]["request_id"] == req_id
    assert len(detail_body["trace"]["spans"]) >= 4
    assert any(entry["request_id"] == req_id for entry in detail_body["logs"])

    # Missing trace returns 404
    assert mgr.get("/api/portal/observability/traces/nonexistent999").status_code == 404


def test_traces_spans_per_path_latency_logs_and_export_zero_pii(service, portal_store):
    app = create_app(lambda: service, portal_store=portal_store)
    anon = TestClient(app)
    cust = _login(app, "CU-99901")
    mgr = _login(app, "ST-902")

    # 1. Deterministic /ask API call
    r1 = anon.post("/ask", json={
        "question": "What is the claim intimation deadline under wording v4?",
        "user": {"id": "ST-901", "role": "claims_executive"},
    })
    assert r1.status_code == 200

    # 2. Portal refusal with sensitive IDs & text that must NEVER appear in traces or logs
    r2 = cust.post("/api/portal/ask", json={
        "question": "Please approve claim CL-26-9999901 and email rahul@example.com or call +91 98200 12345.",
    })
    assert r2.status_code == 200 and r2.json()["refused"] is True
    refused_rid = r2.json()["meta"]["request_id"]

    # 3. Portal lookup conversational path (verifies portal_lookup emits trace + claimsdesk log)
    r3 = cust.post("/api/portal/ask", json={"question": "hello"})
    assert r3.status_code == 200
    assert r3.json()["meta"]["handbook"] == "portal_assistant"
    portal_rid = r3.json()["meta"]["request_id"]

    # 4. Also emit an unstructured warning with PII on lanesure.portal to prove handler scrubbing
    logging.getLogger("lanesure.portal").warning("Check CL-26-9999901 for arjun@example.com +91 98200 12345")

    slo = mgr.get("/api/portal/slo").json()
    assert slo["totals"]["requests"] >= 3
    assert "deterministic" in slo["latency_by_path"]
    assert "refused" in slo["latency_by_path"]
    assert "portal" in slo["latency_by_path"]
    assert slo["persistence_enabled"] is True

    # Filter traces by outcome & channel
    ref_traces = mgr.get("/api/portal/observability/traces?outcome=refused&channel=portal").json()
    assert ref_traces["total_matched"] >= 1
    assert any(t["request_id"] == refused_rid for t in ref_traces["traces"])

    # Portal lookup trace has portal_lookup span & correlated log
    portal_detail = mgr.get(f"/api/portal/observability/traces/{portal_rid}").json()
    assert any(sp["name"] == "portal_lookup" for sp in portal_detail["trace"]["spans"])
    assert any(lg["request_id"] == portal_rid for lg in portal_detail["logs"])

    # Logs filter by level & verify zero PII across ALL traces, logs, and NDJSON exports
    warn_logs = mgr.get("/api/portal/observability/logs?level=WARNING").json()
    assert warn_logs["total_matched"] >= 1

    traces_export = mgr.get("/api/portal/observability/export?kind=traces")
    assert traces_export.status_code == 200
    assert "application/x-ndjson" in traces_export.headers["content-type"]
    trace_lines = [json.loads(line) for line in traces_export.text.strip().splitlines()]
    assert len(trace_lines) >= 3

    logs_export = mgr.get("/api/portal/observability/export?kind=logs")
    assert logs_export.status_code == 200
    log_lines = [json.loads(line) for line in logs_export.text.strip().splitlines()]
    assert len(log_lines) >= 3

    combined_dump = traces_export.text + "\n" + logs_export.text
    for forbidden in ("CL-26-9999901", "rahul@example.com", "arjun@example.com", "98200", "Please approve"):
        assert forbidden not in combined_dump


def test_internal_error_burns_availability_slo_and_error_budget(service, portal_store, monkeypatch):
    import handbooks.claim_status as cs

    def boom(self, ctx, plan):
        raise RuntimeError("synthetic boom")

    monkeypatch.setattr(cs.ClaimStatusHandbook, "run", boom)
    app = create_app(lambda: service, portal_store=portal_store)
    anon = TestClient(app)
    mgr = _login(app, "ST-902")

    # 1 ok request + 1 internal error request -> Availability drops to 50.0% (breached)
    assert anon.post("/ask", json={
        "question": "What is the claim intimation deadline under wording v4?",
        "user": {"id": "ST-901", "role": "claims_executive"},
    }).status_code == 200

    err_resp = anon.post("/ask", json={
        "question": "What is the status of claim CL-26-9999901?",
        "user": {"id": "CU-99901", "role": "customer"},
    })
    assert err_resp.status_code == 200  # contract safe failure
    slo = mgr.get("/api/portal/slo").json()
    by_id = {s["id"]: s for s in slo["slos"]}
    assert by_id["availability"]["observed_num"] == 50.0
    assert by_id["availability"]["status"] == "breached"
    assert slo["error_budget_remaining_pct"] == 0.0
    assert "error" in slo["latency_by_path"]


def test_telemetry_persists_and_hydrates_across_restart(world, tmp_path):
    import ask_harness

    state_db = tmp_path / "persistent_portal.db"

    # Run 1: record traces & logs into PortalStore
    w1, w2 = tmp_path / "w1", tmp_path / "w2"
    w1.mkdir()
    w2.mkdir()
    svc1 = ask_harness.build_service(world, w1)
    store1 = PortalStore(state_db)
    app1 = create_app(lambda: svc1, portal_store=store1)
    mgr1 = _login(app1, "ST-902")
    r = mgr1.post("/api/portal/ask", json={"question": "What is the claim intimation deadline under wording v4?"})
    assert r.status_code == 200
    rid = r.json()["meta"]["request_id"]
    svc1.db.close()
    store1.close()

    # Run 2: brand new AskService + TelemetryTracker attached to same PortalStore
    svc2 = ask_harness.build_service(world, w2)
    store2 = PortalStore(state_db)
    app2 = create_app(lambda: svc2, portal_store=store2)
    mgr2 = _login(app2, "ST-902")

    slo2 = mgr2.get("/api/portal/slo").json()
    assert slo2["totals"]["requests"] >= 1
    assert any(t["request_id"] == rid for t in slo2["recent_traces"])

    detail2 = mgr2.get(f"/api/portal/observability/traces/{rid}").json()
    assert detail2["trace"]["request_id"] == rid
    assert len(detail2["trace"]["spans"]) >= 1
    assert any(lg["request_id"] == rid for lg in detail2["logs"])

    svc2.db.close()
    store2.close()


def test_business_sla_compliance_computation(service, portal_store):
    res = compute_business_slas(service, portal_store)
    assert res["as_of"] == service.as_of.isoformat()
    by_id = {s["id"]: s for s in res["slas"]}
    assert set(by_id) == {
        "grievance_resolution",
        "claim_update_48h",
        "claim_settlement_7d",
        "intimation_window",
    }
    for s in res["slas"]:
        assert s["total"] >= 0
        assert s["status"] in ("met", "warning", "breached", "awaiting_traffic")


def test_portal_static_observability_guardrails():
    root = Path(__file__).resolve().parents[1]
    html = (root / "app/static/portal/index.html").read_text(encoding="utf-8")
    js = (root / "app/static/portal/portal.mjs").read_text(encoding="utf-8")

    # Zero innerHTML in portal.mjs
    assert ".innerHTML" not in js
    # Native dialog with closedby="any" and aria-labelledby, no redundant role="dialog" or aria-modal
    dlg_start = html.index('id="trace-dialog"')
    dlg_tag = html[html.rfind("<dialog", 0, dlg_start) : html.index(">", dlg_start) + 1]
    assert 'closedby="any"' in dlg_tag
    assert 'aria-labelledby="trace-dialog-title"' in dlg_tag
    assert 'role="dialog"' not in dlg_tag
    assert "aria-modal" not in dlg_tag
    # Manager Logs & Traces view wired
    assert "/api/portal/observability/traces" in js
    assert "/api/portal/observability/logs" in js
    assert "renderObservabilityView" in js
    assert "openTraceDialog" in js


def test_log_level_counts_stay_exact_after_deque_eviction():
    tracker = TelemetryTracker(max_events=5, max_logs=3)
    for i in range(4):
        tracker.record_log(level="WARNING", logger="claimsdesk", message=f"warn {i}")
    tracker.record_log(level="ERROR", logger="claimsdesk", message="err 1")
    res = tracker.query_logs(limit=10)
    assert res["total_buffered"] == 3
    assert sum(res["counts_by_level"].values()) == 3
    assert res["counts_by_level"] == {"WARNING": 2, "ERROR": 1}
    snap = tracker.snapshot()
    assert snap["log_summary"]["buffered"] == 3
    assert snap["log_summary"]["by_level"] == {"WARNING": 2, "ERROR": 1}


def test_get_trace_falls_back_to_persisted_store_after_memory_eviction(portal_store):
    tracker = TelemetryTracker(max_events=2, max_logs=5)
    tracker.attach_store(portal_store)
    rid_old = tracker.record_http_error(channel="api", status_code=503, duration_ms=12.5)
    rid_mid = tracker.record_http_error(channel="api", status_code=502, duration_ms=8.0)
    rid_new = tracker.record_http_error(channel="api", status_code=500, duration_ms=5.0)
    assert len({rid_old, rid_mid, rid_new}) == 3

    # Oldest trace was evicted from the 2-item deque, but SQLite fallback still resolves it
    fetched = tracker.get_trace(rid_old)
    assert fetched is not None
    assert fetched["request_id"] == rid_old
    assert fetched["reason"] == "http_5xx_503"


def test_middleware_5xx_creates_inspectable_correlated_trace_and_export_filters(service, portal_store, monkeypatch):
    app = create_app(lambda: service, portal_store=portal_store)
    mgr = _login(app, "ST-902")
    anon = TestClient(app, raise_server_exceptions=False)

    # Trigger a real 500 inside /ask by breaking record_ask temporarily? Better: monkeypatch ask_traced
    orig_ask_traced = service.ask_traced

    def crash_ask(_req):
        raise RuntimeError("boom_500")

    monkeypatch.setattr(service, "ask_traced", crash_ask)
    res_500 = anon.post("/ask", json={
        "question": "What is the claim intimation deadline under wording v4?",
        "user": {"id": "ST-901", "role": "claims_executive"},
    })
    assert res_500.status_code == 500
    monkeypatch.setattr(service, "ask_traced", orig_ask_traced)

    # Error trace must have a real request_id and correlate to an ERROR log
    err_traces = mgr.get("/api/portal/observability/traces?outcome=error").json()["traces"]
    assert len(err_traces) >= 1
    err_rid = err_traces[0]["request_id"]
    assert err_rid
    detail = mgr.get(f"/api/portal/observability/traces/{err_rid}").json()
    assert detail["trace"]["http_ok"] is False
    assert any(lg["level"] == "ERROR" and lg["request_id"] == err_rid for lg in detail["logs"])

    # Export endpoint honors request_id and role filters
    exp_logs = mgr.get(f"/api/portal/observability/export?kind=logs&request_id={err_rid}")
    assert exp_logs.status_code == 200
    parsed = [json.loads(line) for line in exp_logs.text.strip().splitlines()]
    assert len(parsed) >= 1 and all(r["request_id"] == err_rid for r in parsed)


def test_business_sla_includes_assessed_claim_48h_overdue_and_portal_intakes(service, portal_store):
    from datetime import date

    # Add a portal intake with a 5-day late intimation under v5 (exceeds 48h F1 window)
    portal_store.create_claim_intake(
        account_id="PA-TEST01",
        customer_name="Test User",
        customer_phone="+91 98200 11111",
        customer_email="test@example.com",
        policy_no="LS-SELF-000001",
        vehicle="Hyundai Creta",
        registration_no="MH12AB1234",
        wording_version="v5",
        addons=[],
        idv=800000,
        loss_date="2026-12-10",
        intimation_date="2026-12-15",
        cause="collision",
        loss_city="Pune",
        garage_id="",
        garage_name="",
        mode="cashless",
        estimate_amount=35000,
    )
    sla = compute_business_slas(service, portal_store, queue_limit=50)
    by_id = {s["id"]: s for s in sla["slas"]}
    seeded_count = len(service.db.fetch("portal_sla_intimation_window", as_of=service.as_of.isoformat()))
    assert by_id["intimation_window"]["total"] == seeded_count + 1
    assert "open_over_2_workdays" in by_id["grievance_resolution"]

    # With as_of=2026-12-12, CL-26-9999909 (assessed, last_updated=2026-12-08) is 4 days old:
    # within 7d settlement SLA, yet > 48h update SLA -> must appear in overdue_claims as update_48h!
    orig_as_of = service.as_of
    service.as_of = date(2026, 12, 12)
    try:
        sla_mid = compute_business_slas(service, portal_store, queue_limit=50)
    finally:
        service.as_of = orig_as_of
    by_claim = {c["claim_no"]: c for c in sla_mid["overdue_claims"]}
    assert "CL-26-9999909" in by_claim
    assert by_claim["CL-26-9999909"]["sla_kind"] == "update_48h"

