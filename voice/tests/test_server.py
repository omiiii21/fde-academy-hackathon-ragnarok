"""Offline tests for the voice adapter's local server: python -m pytest voice/tests

No test reaches the network. The upstream /ask is a fake callable or a stub HTTP server on 127.0.0.1.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

VOICE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("voice_server", VOICE / "server.py")
vs = importlib.util.module_from_spec(_spec)
sys.modules["voice_server"] = vs
_spec.loader.exec_module(vs)

FIXTURES = json.loads((VOICE / "fixtures" / "speech_scripts.json").read_text(encoding="utf-8"))
REPLIES = [r["body"] for c in FIXTURES["cases"] for r in c["replies"] if "body" in r]
GOOD_REPLIES = [b for b in REPLIES if not isinstance(b.get("value"), bool)]
PAYOUT = GOOD_REPLIES[0]
REQUEST = {"question": "How much will LaneSure pay on my claim CL-26-9999901", "user": {"id": "CU-99901", "role": "customer"},
           "conversation_id": "voice-test"}


class FakeUpstream:
    def __init__(self, reply=PAYOUT, exc: Exception | None = None):
        self.reply, self.exc, self.calls = reply, exc, []

    def __call__(self, payload):
        self.calls.append(payload)
        if self.exc:
            raise self.exc
        return self.reply


def client_for(upstream) -> TestClient:
    return TestClient(vs.create_voice_app(upstream))


# --- pass-through --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("reply", GOOD_REPLIES)
def test_fixture_replies_pass_through_unchanged(reply):
    up = FakeUpstream(reply)
    r = client_for(up).post("/voice/ask", json=REQUEST)
    assert r.status_code == 200
    assert r.json() == reply
    assert up.calls == [REQUEST]


def test_forwards_exactly_the_ask_fields():
    up = FakeUpstream()
    client_for(up).post("/voice/ask", json={"question": "q", "user": {"id": "CU-99901", "role": "customer"}})
    assert up.calls == [{"question": "q", "user": {"id": "CU-99901", "role": "customer"}, "conversation_id": None}]


@pytest.mark.parametrize("body", [
    {**REQUEST, "audio": "UklGRiQAAABXQVZF"},
    {**REQUEST, "user": {"id": "CU-99901", "role": "customer", "token": "x"}},
    {**REQUEST, "question": ""},
    {**REQUEST, "question": "x" * 2001},
    {**REQUEST, "question": 42},
    {"user": REQUEST["user"]},
    {**REQUEST, "conversation_id": "c" * 129},
])
def test_bad_requests_never_reach_ask(body):
    up = FakeUpstream()
    r = client_for(up).post("/voice/ask", json=body)
    assert r.status_code == 422
    assert up.calls == []


def test_raw_audio_is_not_accepted():
    up = FakeUpstream()
    r = client_for(up).post("/voice/ask", content=b"RIFF\x00\x00WAVEfmt ", headers={"Content-Type": "audio/wav"})
    assert r.status_code == 422
    assert up.calls == []


def test_only_the_page_and_one_post_route_exist():
    app = vs.create_voice_app(FakeUpstream())
    routes = sorted((getattr(r, "path", ""), tuple(sorted(getattr(r, "methods", None) or ()))) for r in app.routes)
    assert routes == [("/", ("GET",)), ("/static", ()), ("/voice/ask", ("POST",))]


# --- reply contract ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("reply", [
    {**PAYOUT, "value": True},
    {**PAYOUT, "value": float("nan")},
    {**PAYOUT, "value": float("inf")},
    {**PAYOUT, "value": "  "},
    {**PAYOUT, "value": [1]},
    {**PAYOUT, "debug": "trace"},
    {"answer": "x", "value": None, "sources": []},
    {**PAYOUT, "answer": ""},
    {**PAYOUT, "refused": "false"},
    {"answer": "No.", "value": 1, "sources": [], "refused": True},
    {"answer": "No.", "value": None, "sources": ["database: claims"], "refused": True},
    {**PAYOUT, "sources": ["a", "a"]},
    {**PAYOUT, "sources": ["x" * 301]},
    {**PAYOUT, "sources": "database: claims"},
    ["not", "an", "object"],
])
def test_contract_breaking_reply_is_a_502_not_an_answer(reply):
    r = client_for(FakeUpstream(reply)).post("/voice/ask", json=REQUEST)
    assert r.status_code == 502
    assert set(r.json()) == {"detail"}


def test_upstream_failure_is_a_generic_502_and_logs_no_question_text(caplog):
    caplog.set_level(logging.DEBUG)
    r = client_for(FakeUpstream(exc=TimeoutError("CU-99901 asked about CL-26-9999901"))).post("/voice/ask", json=REQUEST)
    assert r.status_code == 502
    assert r.json() == {"detail": "The claims assistant did not answer."}
    logged = " ".join(rec.getMessage() for rec in caplog.records)
    assert "TimeoutError" in logged
    for secret_ish in ("CU-99901", "CL-26-9999901", "How much"):
        assert secret_ish not in logged


# --- page and headers ----------------------------------------------------------------------------------------

def test_page_and_scripts_are_served_with_a_strict_csp():
    c = client_for(FakeUpstream())
    page = c.get("/")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    csp = page.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "connect-src 'self'" in csp and "script-src 'self'" in csp
    assert page.headers["permissions-policy"].startswith("microphone=(self)")
    assert page.headers["referrer-policy"] == "no-referrer"
    js = c.get("/static/voice-core.mjs")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    assert c.post("/voice/ask", json=REQUEST).headers["cache-control"] == "no-store"
    assert c.get("/static/../server.py").status_code == 404


def test_page_is_unlabelled_unless_the_launcher_built_a_synthetic_ask():
    page = client_for(FakeUpstream()).get("/").text
    assert '<meta name="ask-world" content="unspecified">' in page
    synthetic = TestClient(vs.create_voice_app(FakeUpstream(), world="synthetic")).get("/").text
    assert '<meta name="ask-world" content="synthetic">' in synthetic
    assert 'content="unspecified"' not in synthetic


@pytest.mark.parametrize("world", ["production", "real", "", '"><script>'])
def test_only_known_world_labels_reach_the_markup(world):
    with pytest.raises(ValueError):
        vs.create_voice_app(FakeUpstream(), world=world)


def test_page_assets_are_same_origin_files():
    c = client_for(FakeUpstream())
    for asset in ("app.mjs", "desk-view.mjs", "voice-core.mjs", "providers.mjs", "desk.css", "favicon.svg"):
        assert c.get(f"/static/{asset}").status_code == 200, asset


# --- loopback only -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("url", ["http://127.0.0.1:8000/ask", "http://localhost:8000/ask", "http://[::1]:8000/ask",
                                 "https://127.0.0.2/ask"])
def test_loopback_urls_are_accepted(url):
    assert vs.check_loopback_url(url) == url


@pytest.mark.parametrize("url", ["https://example.com/ask", "http://10.0.0.5:8000/ask", "http://0.0.0.0:8000/ask",
                                 "http://127.0.0.1.example.com/ask", "http://user:pw@127.0.0.1:8000/ask", "ftp://127.0.0.1/ask",
                                 "file:///tmp/ask"])
def test_non_loopback_urls_are_refused(url):
    with pytest.raises(ValueError):
        vs.check_loopback_url(url)


def test_cli_refuses_non_loopback_bind_or_upstream():
    with pytest.raises(SystemExit):
        vs.main(["--host", "0.0.0.0"])
    with pytest.raises(SystemExit):
        vs.main(["--ask-url", "https://example.com/ask"])


class _Stub(BaseHTTPRequestHandler):
    seen: list = []
    mode = "ok"

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        type(self).seen.append(json.loads(body))
        if self.mode == "redirect":
            self.send_response(307)
            self.send_header("Location", "http://example.invalid/ask")
            self.end_headers()
            return
        payload = json.dumps(PAYOUT if self.mode == "ok" else {"answer": "x" * (vs.MAX_REPLY_BYTES + 10)}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


@pytest.fixture()
def stub_ask():
    _Stub.seen, _Stub.mode = [], "ok"
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/ask"
    server.shutdown()
    server.server_close()


def test_http_client_reaches_a_loopback_ask_and_ignores_proxy_settings(stub_ask, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:9")
    monkeypatch.setenv("http_proxy", "http://proxy.invalid:9")
    monkeypatch.setenv("NO_PROXY", "")
    r = client_for(vs.HttpAskClient(stub_ask)).post("/voice/ask", json=REQUEST)
    assert r.status_code == 200 and r.json() == PAYOUT
    assert _Stub.seen == [REQUEST]


def test_http_client_refuses_redirects(stub_ask):
    _Stub.mode = "redirect"
    r = client_for(vs.HttpAskClient(stub_ask)).post("/voice/ask", json=REQUEST)
    assert r.status_code == 502
    assert len(_Stub.seen) == 1


def test_http_client_refuses_oversized_replies(stub_ask):
    _Stub.mode = "huge"
    r = client_for(vs.HttpAskClient(stub_ask)).post("/voice/ask", json=REQUEST)
    assert r.status_code == 502
