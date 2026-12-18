"""Opt-in: one REAL claim through the same POST /ask (app/app.py) on the real data room, checked against a value
worked out by hand from the wording and the claim rows.

Nothing identifying is committed. The claim, callers and hand-checked answer are passed privately in the
environment, and the test is skipped unless all are set:

  PAYOUT_DEMO_CLAIM=<claim no>  PAYOUT_DEMO_OWNER=<customer id>  PAYOUT_DEMO_OTHER=<another customer id>
  PAYOUT_DEMO_STAFF=<staff id>:<role>  PAYOUT_DEMO_EXPECTED=<rupees>  PAYOUT_DEMO_WORDING=<wording file name>
  python -m pytest tests/test_payout_real_private.py -q

The database is opened read-only by the service. No network, model or paid call.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from test_payout_ask_integration import DB_TABLES, load_desk_app

ENV = ("PAYOUT_DEMO_CLAIM", "PAYOUT_DEMO_OWNER", "PAYOUT_DEMO_OTHER", "PAYOUT_DEMO_STAFF", "PAYOUT_DEMO_EXPECTED",
       "PAYOUT_DEMO_WORDING")
pytestmark = pytest.mark.skipif(not all(os.environ.get(k) for k in ENV), reason="private demo inputs not set")
DATA = Path(os.environ.get("PAYOUT_DEMO_DATA_DIR") or Path(__file__).resolve().parents[1] / "data")


def test_real_claim_payout_and_controls(monkeypatch):
    env = {k: os.environ[k] for k in ENV}
    module = load_desk_app(DATA, monkeypatch)
    assert module.SERVICE.payout_authority.problems == ()
    client = TestClient(module.app)

    def ask(user_id, role, claim):
        body = client.post("/ask", json={"question": f"How much will LaneSure pay on claim {claim}?",
                                         "user": {"id": user_id, "role": role}, "conversation_id": None}).json()
        assert set(body) == {"answer", "value", "sources", "refused"}
        return body

    wording = env["PAYOUT_DEMO_WORDING"]
    expected_sources = [f"{wording}, clause C8", f"{wording}, Schedule A", f"{wording}, Schedule B", DB_TABLES]
    staff_id, staff_role = env["PAYOUT_DEMO_STAFF"].split(":")
    for user_id, role in ((env["PAYOUT_DEMO_OWNER"], "customer"), (staff_id, staff_role)):
        body = ask(user_id, role, env["PAYOUT_DEMO_CLAIM"])
        assert body["refused"] is False
        assert body["value"] == int(env["PAYOUT_DEMO_EXPECTED"])
        assert body["sources"] == expected_sources

    other = ask(env["PAYOUT_DEMO_OTHER"], "customer", env["PAYOUT_DEMO_CLAIM"])
    missing = ask(env["PAYOUT_DEMO_OTHER"], "customer", "CL-26-9999998")
    assert other["refused"] is True and other["value"] is None and other["sources"] == []
    assert other == missing  # a refusal never reveals whether the claim exists
