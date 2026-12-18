"""The rehearsal path: the claims desk page in front of the real /ask app on the synthetic world.

    python -m pytest voice/tests

Offline. The /ask app here is app/service.py's create_app over eval/app/fixtures (rules planner, no model, no key);
nothing under data/ is read. Requests go page route -> contract check -> POST /ask, as they do when demo.py runs.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

VOICE = Path(__file__).resolve().parents[1]
ROOT = VOICE.parent
_spec = importlib.util.spec_from_file_location("voice_demo", VOICE / "demo.py")
demo = importlib.util.module_from_spec(_spec)
sys.modules["voice_demo"] = demo
_spec.loader.exec_module(demo)


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory):
    service = demo.build_synthetic_service(tmp_path_factory.mktemp("synthetic"))
    yield service
    service.db.close()


@pytest.fixture(scope="module")
def desk(synthetic):
    from service import create_app

    ask_app = TestClient(create_app(lambda: synthetic))
    calls: list[dict] = []

    def upstream(payload: dict):
        calls.append(payload)
        r = ask_app.post("/ask", json=payload)
        assert r.status_code == 200
        return r.json()

    client = TestClient(demo.desk.create_voice_app(upstream, world="synthetic"))
    client.calls = calls
    return client


def ask(desk, user_id: str, role: str, question: str, conversation_id: str | None = None) -> dict:
    r = desk.post("/voice/ask", json={"question": question, "user": {"id": user_id, "role": role},
                                      "conversation_id": conversation_id})
    assert r.status_code == 200, r.text
    return r.json()


def outcome(reply: dict) -> str:
    """The page's classifyReply (voice/static/desk-view.mjs), restated for the test."""
    if reply["refused"]:
        return "refused"
    if reply["value"] == "not_found":
        return "not_found"
    if reply["sources"]:
        return "answered"
    if reply["value"] is not None:
        return "uncited"
    return "clarify" if "?" in reply["answer"] else "no_figure"


def test_the_service_is_synthetic_read_only_and_model_free(synthetic, tmp_path_factory):
    assert synthetic.model_planner is None and synthetic.model_mode == "off"
    assert all(c.source_id.startswith("SYN-") for c in synthetic.evidence.chunks)
    with pytest.raises(sqlite3.DatabaseError):  # the read-only authorizer says "not authorized"
        synthetic.db.raw_connection_for_tests.execute("DELETE FROM claims")


def test_the_page_is_labelled_synthetic(desk):
    page = desk.get("/").text
    assert '<meta name="ask-world" content="synthetic">' in page


def test_cited_payout_comes_back_whole_and_unchanged(desk):
    r = ask(desk, "CU-99901", "customer", "How much will LaneSure pay on my claim CL-26-9999901?")
    assert r["refused"] is False and r["value"] == 23500
    assert "₹23,500" in r["answer"]
    assert r["sources"] == ["SYN-W3_Policy_Wording_v3.pdf, clause C8", "SYN-W3_Policy_Wording_v3.pdf, Schedule A",
                            "SYN-W3_Policy_Wording_v3.pdf, Schedule B", "database: claims, claim_items, policies"]
    assert desk.calls[-1] == {"question": "How much will LaneSure pay on my claim CL-26-9999901?",
                              "user": {"id": "CU-99901", "role": "customer"}, "conversation_id": None}


@pytest.mark.parametrize("user_id,role,question", [
    ("ST-903", "claims_manager", "Is claim CL-26-9999902 flagged for fraud?"),  # role not in the staff register
    ("CU-99901", "customer", "What is the status of claim CL-26-9999902?"),     # another customer's claim
])
def test_refusals_carry_nothing(desk, user_id, role, question):
    r = ask(desk, user_id, role, question)
    assert r["refused"] is True and r["value"] is None and r["sources"] == []
    assert "CU-99902" not in r["answer"] and "CL-26-9999902" not in r["answer"]


def test_unverified_payout_is_not_found_not_a_guess(desk):
    r = ask(desk, "CU-99905", "customer", "How much will LaneSure pay on claim CL-26-9999905?")
    assert r == {**r, "value": "not_found", "sources": [], "refused": False}
    assert "₹" not in r["answer"]


def test_clarification_asks_and_gives_no_value(desk):
    r = ask(desk, "CU-99903", "customer", "What is the status of my claim?", "rehearsal-1")
    assert outcome(r) == "clarify" and r["value"] is None


def _demo_personas() -> list[dict]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = ("import('./voice/static/desk-view.mjs').then((m) => "
              "process.stdout.write(JSON.stringify(m.DEMO_PERSONAS)))")
    out = subprocess.run([node, "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True,
                         check=True, timeout=30)
    return json.loads(out.stdout)


def test_every_demo_prompt_gets_the_outcome_it_is_labelled_with(desk):
    personas = _demo_personas()
    assert personas
    for p in personas:
        for prompt in p["prompts"]:
            r = ask(desk, p["id"], p["role"], prompt["question"], f"rehearsal-{p['key']}")
            assert outcome(r) == prompt["expect"], (p["key"], prompt["question"], r)


def test_cli_refuses_non_loopback_and_clashing_ports():
    with pytest.raises(SystemExit):
        demo.main(["--host", "0.0.0.0"])
    with pytest.raises(SystemExit):
        demo.main(["--port", "18555", "--ask-port", "18555"])


def test_a_busy_port_is_reported_not_reused():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        busy = s.getsockname()[1]
        assert demo.port_free("127.0.0.1", busy) is False
        with pytest.raises(SystemExit):
            demo.main(["--ask-port", str(busy), "--port", str(busy + 1)])
