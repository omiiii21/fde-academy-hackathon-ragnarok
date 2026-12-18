"""The LaneSure claims desk demo page: a small local page plus a pass-through to /ask.

The page (voice/static) is the claims desk front end: one ask entry (typed, or optional on-device push-to-talk),
one outcome, and the evidence /ask returned. Speech-to-text and text-to-speech run on the device. This server only
  * serves that page, with a strict Content-Security-Policy so it can talk to nothing but this server, and
  * forwards each finalized question to the claims desk's existing read-only POST /ask, unchanged.

It forwards exactly the /ask request fields (question, user, conversation_id), checks the reply against the
/ask contract and returns exactly its four fields. It never edits an answer, never receives audio, stores
nothing and logs no question text. The /ask URL must be on this machine (loopback), and the server itself
listens on loopback only: it is a demo adapter, not a deployment.

Run (from the repository folder):
       pip install -r app/requirements.txt
       python voice/demo.py                   synthetic /ask plus this page, both on loopback (rehearsal default)
       python voice/server.py                 this page only, in front of a /ask already on http://127.0.0.1:8000/ask
       python voice/server.py --ask-url http://127.0.0.1:8000/ask --port 8010
Test:  pip install -r voice/requirements-dev.txt && python -m pytest voice/tests
       node --test "voice/tests/*.test.mjs"
"""
import argparse
import ipaddress
import json
import logging
import math
import mimetypes
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictStr

STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_ASK_URL = "http://127.0.0.1:8000/ask"
DEFAULT_PORT = 8010
ASK_TIMEOUT_S = 60.0  # API.md: answer each question within 60 seconds
MAX_QUESTION_CHARS = 2000
MAX_SOURCE_CHARS = 300
MAX_REPLY_BYTES = 256 * 1024
CONTRACT_KEYS = frozenset({"answer", "value", "sources", "refused"})
# What the page may say about the data behind /ask. "synthetic" is set only by voice/demo.py, which builds the
# synthetic /ask itself; any other /ask is "unspecified", because this adapter cannot see what it serves.
WORLDS = frozenset({"synthetic", "unspecified"})
WORLD_META = '<meta name="ask-world" content="unspecified">'

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}

mimetypes.add_type("text/javascript", ".mjs")
log = logging.getLogger("voice")


# --- the /ask contract (hackathon/API.md) -----------------------------------------------------------------

class VoiceUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: StrictStr = Field(min_length=1, max_length=64)
    role: StrictStr = Field(min_length=1, max_length=64)


class VoiceAskRequest(BaseModel):
    """What the page may send. Extra fields are rejected, so nothing else can ride along to /ask."""
    model_config = ConfigDict(extra="forbid")
    question: StrictStr = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    user: VoiceUser
    conversation_id: StrictStr | None = Field(default=None, max_length=128)


class ContractError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def validate_ask_response(body: Any) -> dict:
    """Check a reply against the /ask contract and return exactly its four fields. Never repairs a reply."""
    if not isinstance(body, dict):
        raise ContractError("not_an_object")
    if set(body) != CONTRACT_KEYS:
        raise ContractError("unexpected_fields")
    answer, value, sources, refused = body["answer"], body["value"], body["sources"], body["refused"]
    if not isinstance(answer, str) or not answer.strip():
        raise ContractError("answer")
    if not isinstance(refused, bool):
        raise ContractError("refused")
    if isinstance(value, bool) or not (value is None or isinstance(value, (int, float, str))):
        raise ContractError("value")
    if isinstance(value, float) and not math.isfinite(value):  # NaN or Infinity
        raise ContractError("value")
    if isinstance(value, str) and not value.strip():
        raise ContractError("value")
    if not isinstance(sources, list) or any(
        not isinstance(s, str) or not s.strip() or len(s) > MAX_SOURCE_CHARS for s in sources
    ):
        raise ContractError("sources")
    if len(set(sources)) != len(sources):
        raise ContractError("duplicate_source")
    if refused and (value is not None or sources):
        raise ContractError("refusal_shape")
    return {"answer": answer, "value": value, "sources": list(sources), "refused": refused}


# --- the upstream /ask call -------------------------------------------------------------------------------

def is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def check_loopback_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not is_loopback_host(parts.hostname):
        raise ValueError("the /ask URL must be http(s) on this machine (localhost, 127.0.0.1 or ::1)")
    if parts.username or parts.password:
        raise ValueError("the /ask URL must not carry credentials")
    return url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a redirect could point off this machine
        return None


class HttpAskClient:
    """POSTs the /ask request to a loopback URL. Ignores proxy settings and refuses redirects."""

    def __init__(self, url: str = DEFAULT_ASK_URL, timeout_s: float = ASK_TIMEOUT_S):
        self.url = check_loopback_url(url)
        self.timeout_s = timeout_s
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def __call__(self, payload: dict) -> Any:
        req = urllib.request.Request(
            self.url, data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        with self._opener.open(req, timeout=self.timeout_s) as resp:
            if resp.status != 200:
                raise urllib.error.HTTPError(self.url, resp.status, "unexpected status", resp.headers, None)
            raw = resp.read(MAX_REPLY_BYTES + 1)
        if len(raw) > MAX_REPLY_BYTES:
            raise ValueError("reply too large")
        return json.loads(raw)


# --- the app ----------------------------------------------------------------------------------------------

def render_index(world: str = "unspecified") -> str:
    """The page, with the data label filled in. Only a fixed value is ever written into the markup."""
    if world not in WORLDS:
        raise ValueError(f"world must be one of {sorted(WORLDS)}")
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    if WORLD_META not in html:
        raise RuntimeError("index.html is missing the ask-world meta tag")
    return html.replace(WORLD_META, f'<meta name="ask-world" content="{world}">', 1)


def create_voice_app(ask_upstream: Callable[[dict], Any], world: str = "unspecified") -> FastAPI:
    render_index(world)  # fail at start-up, not on the first page load
    app = FastAPI(title="LaneSure claims desk: voice adapter", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def _headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        return response

    @app.get("/", include_in_schema=False)
    def index() -> HTMLResponse:
        return HTMLResponse(render_index(world))

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.post("/voice/ask")
    def voice_ask(req: VoiceAskRequest) -> JSONResponse:
        payload = {
            "question": req.question,
            "user": {"id": req.user.id, "role": req.user.role},
            "conversation_id": req.conversation_id,
        }
        try:
            body = ask_upstream(payload)
        except Exception as exc:  # log the type only: never the question, IDs or reply text
            log.warning("ask_upstream_failed type=%s", type(exc).__name__)
            raise HTTPException(status_code=502, detail="The claims assistant did not answer.") from None
        try:
            reply = validate_ask_response(body)
        except ContractError as exc:
            log.warning("ask_contract_violation code=%s", exc.code)
            raise HTTPException(status_code=502, detail="The claims assistant sent a reply that can't be shown safely.") from None
        return JSONResponse(reply)

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the claims desk page and pass questions to a local /ask.")
    parser.add_argument("--ask-url", default=os.environ.get("VOICE_ASK_URL", DEFAULT_ASK_URL),
                        help="the claims desk's POST /ask on this machine (default %(default)s)")
    parser.add_argument("--host", default="127.0.0.1", help="loopback address to listen on (default %(default)s)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("VOICE_PORT", DEFAULT_PORT)))
    args = parser.parse_args(argv)
    if not is_loopback_host(args.host):
        parser.error("the voice adapter listens on loopback only (127.0.0.1, ::1 or localhost)")
    try:
        client = HttpAskClient(args.ask_url)
    except ValueError as exc:
        parser.error(str(exc))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    import uvicorn

    print(f"Claims desk page: open http://{args.host}:{args.port}/  (questions go to {client.url})")
    uvicorn.run(create_voice_app(client), host=args.host, port=args.port, access_log=False, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
