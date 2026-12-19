"""Tests for optional local Kokoro-82M neural TTS safety guards and authenticated portal routes."""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from local_tts import check_speech_safety  # noqa: E402
from portal_store import PortalStore  # noqa: E402
from service import build_service, create_app  # noqa: E402


def test_speech_safety_blocks_pii_secrets_and_overlong_but_allows_claim_ids_and_masked_digits():
    assert check_speech_safety("Claim CL-26-0003158 is assessed with estimated payout ₹35,970.") == (True, "ok")
    assert check_speech_safety("Policy LS-PC-26-015553 phone ends in ****8483.") == (True, "ok")
    assert check_speech_safety("") == (False, "empty")
    assert check_speech_safety("A" * 801) == (False, "too_long")
    assert check_speech_safety("Contact priya@example.com for details.") == (False, "contains_email")
    assert check_speech_safety("Phone is +91 98200 12345.") == (False, "contains_phone")
    assert check_speech_safety("Token sk-1234567890abcdef should never speak.") == (False, "contains_secret")


def test_portal_tts_routes_require_authentication_and_fail_cleanly_when_uninstalled(tmp_path, monkeypatch):
    monkeypatch.setenv("ARIA_LOCAL_TTS", "0")
    svc = build_service(ROOT / "data", env={"RAG_LLM_ENABLED": "0"})
    store = PortalStore(tmp_path / "portal.db")
    app = create_app(lambda: svc, portal_store=store)
    client = TestClient(app)

    # Unauthenticated callers rejected
    assert client.get("/api/portal/tts/status").status_code == 401
    assert client.post("/api/portal/tts", json={"text": "Hello"}).status_code == 401

    # Authenticated caller sees available=False cleanly (never crashes on hosts without Kokoro)
    assert client.post("/api/portal/login", json={"identifier": "CU-12288"}).status_code == 200
    st = client.get("/api/portal/tts/status")
    assert st.status_code == 200
    assert st.json()["available"] is False
    assert client.post("/api/portal/tts", json={"text": "Hello"}).status_code == 503
    store.close()
