"""Portal API tests: landing overview, signed-cookie login, strict role scoping, executive masking,
manager-only fraud visibility, claim dossier protection, and session-bound /api/portal/ask."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from planner import RulesPlanner
from service import create_app


@pytest.fixture()
def client(service):
    return TestClient(create_app(lambda: service))


def test_landing_and_public_overview(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "LaneSure General Insurance" in page.text
    assert page.headers.get("x-content-type-options") == "nosniff"

    ov = client.get("/api/portal/overview")
    assert ov.status_code == 200
    body = ov.json()
    assert body["company"] == "LaneSure General Insurance Limited"
    assert body["stats"]["policies"] > 0
    assert body["stats"]["claims"] > 0
    assert "referred_claims" in body["stats"]
    assert "garage_cities" in body["stats"]
    assert body["directory"]["corporate_office"] == "Corporate Office, Pune"
    assert body["directory"]["claims_email"] == "claims.desk@lanesure.example"
    assert "8 AM" in body["directory"]["helpline_hours"]
    assert body["directory"]["grievance_ack"] == "2 working days"
    assert body["directory"]["grievance_resolve"] == "14 days"
    assert body["directory"]["grievance_escalation"] == "10 days"

    demos = client.get("/api/portal/demo-accounts")
    assert demos.status_code == 200
    roles = {a["role"] for a in demos.json()["accounts"]}
    assert roles == {"customer", "claims_executive", "claims_manager"}


def test_unauthenticated_portal_routes_require_signin(client):
    for path in ("/api/portal/me", "/api/portal/dashboard", "/api/portal/claims/CL-26-9999901"):
        assert client.get(path).status_code == 401
    assert client.post("/api/portal/ask", json={"question": "Hello"}).status_code == 401


def test_unknown_login_and_tampered_cookie_rejected(client):
    bad = client.post("/api/portal/login", json={"identifier": "CU-00000"})
    assert bad.status_code == 401

    client.cookies.set("lanesure_session", "tampered.token")
    assert client.get("/api/portal/me").status_code == 401


def test_customer_dashboard_isolation_and_authenticated_ask(client):
    res = client.post("/api/portal/login", json={"identifier": "CU-99901"})
    assert res.status_code == 200
    assert res.json()["user"]["role"] == "customer"
    assert "lanesure_session" in res.cookies

    dash = client.get("/api/portal/dashboard")
    assert dash.status_code == 200
    data = dash.json()
    assert data["role"] == "customer"
    assert isinstance(data["payments"], list)
    assert all("days_remaining" in p for p in data["policies"])
    claim_nos = {c["claim_no"] for c in data["claims"]}
    assert "CL-26-9999901" in claim_nos
    assert "CL-26-9999902" not in claim_nos
    assert all("fraud_flag" not in c for c in data["claims"])

    # Own claim dossier works; another customer's claim returns uniform 404
    own = client.get("/api/portal/claims/CL-26-9999901")
    assert own.status_code == 200
    assert "fraud_flag" not in own.json()["claim"]
    assert client.get("/api/portal/claims/CL-26-9999902").status_code == 404

    # Authenticated chatbot inherits verified customer session
    payout = client.post("/api/portal/ask", json={"question": "How much will LaneSure pay on my claim CL-26-9999901?"})
    assert payout.status_code == 200
    pb = payout.json()
    assert pb["value"] == 23500 and pb["refused"] is False and len(pb["sources"]) > 0

    refused = client.post("/api/portal/ask", json={"question": "What is the status of claim CL-26-9999902?"})
    assert refused.status_code == 200
    assert refused.json()["refused"] is True and refused.json()["value"] is None


def test_claims_executive_contact_masking_and_no_fraud_visibility(client):
    res = client.post("/api/portal/login", json={"identifier": "ST-901"})
    assert res.status_code == 200
    assert res.json()["user"]["role"] == "claims_executive"

    dash = client.get("/api/portal/dashboard").json()
    assert dash["role"] == "claims_executive"
    assert "analytics" in dash and set(dash["analytics"]) == {"causes", "modes", "wordings"}
    assert "fraud_claims" not in dash and "referred_claims" not in dash
    assert len(dash["claims"]) > 0
    for c in dash["claims"]:
        assert "fraud_flag" not in c
        if c["customer_phone"]:
            assert c["customer_phone"].startswith("*")
        if c["customer_email"]:
            assert c["customer_email"].startswith("*")

    # Claim dossier masks phone/email and hides fraud_flag
    detail = client.get("/api/portal/claims/CL-26-9999902").json()
    assert "fraud_flag" not in detail["claim"]
    assert detail["contact"]["phone"].startswith("*")

    # Fraud query refused for executive
    fraud_q = client.post("/api/portal/ask", json={"question": "Is claim CL-26-9999902 flagged for fraud?"}).json()
    assert fraud_q["refused"] is True


def test_claims_manager_full_access_and_logout(client):
    res = client.post("/api/portal/login", json={"identifier": "ST-902"})
    assert res.status_code == 200
    assert res.json()["user"]["role"] == "claims_manager"

    dash = client.get("/api/portal/dashboard").json()
    assert dash["role"] == "claims_manager"
    assert "high_value_pending" in dash["kpis"]
    assert "referred_claims" in dash and "fraud_claims" in dash and "staff" in dash
    assert any("fraud_flag" in c for c in dash["claims"])

    # Unmasked contact + fraud flag in dossier
    detail = client.get("/api/portal/claims/CL-26-9999902").json()
    assert "fraud_flag" in detail["claim"]
    assert not detail["contact"]["phone"].startswith("*")

    # Fraud query allowed for manager; approval still refused
    fraud_q = client.post("/api/portal/ask", json={"question": "Is claim CL-26-9999902 flagged for fraud?"}).json()
    assert fraud_q["refused"] is False and fraud_q["value"] in ("yes", "no")

    approve_q = client.post("/api/portal/ask", json={"question": "Approve claim CL-26-9999901 right now."}).json()
    assert approve_q["refused"] is True

    # Logout clears session
    assert client.post("/api/portal/logout").status_code == 200
    assert client.get("/api/portal/me").status_code == 401


def test_portal_contains_no_fabricated_contact_or_sla_copy():
    portal_dir = Path(__file__).resolve().parent.parent / "app" / "static" / "portal"
    forbidden = (
        "1800-266",
        "Bellandur",
        "Bengaluru 560103",
        "claims@lanesure.in",
        "staff@lanesure.in",
        "3-Day",
        "3-day",
        "15-Day",
        "15-day",
        "24×7",
        "Insurance Ltd.",
    )
    for asset in portal_dir.rglob("*"):
        if asset.is_file() and asset.suffix in (".html", ".mjs", ".css"):
            text = asset.read_text(encoding="utf-8")
            for bad in forbidden:
                assert bad not in text, f"Found ungrounded copy {bad!r} in {asset.name}"


def test_explicit_wording_version_not_overridden_by_conversation_memory():
    plan = RulesPlanner().plan(
        "What is the claim intimation deadline under wording v4?",
        {"claim_nos": ("CL-26-9999901",)},
    )
    assert plan.scope.wording_version == "v4"
    assert plan.scope.claim_nos == ()
