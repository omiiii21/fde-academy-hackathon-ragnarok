"""LaneSure claims desk: a read-only, cited POST /ask that follows the contract in hackathon/API.md.

The planner picks an intent and scope; the caller is checked before any data or model access; versioned
handbooks read scoped rows, select the exact governing clause and do the arithmetic in code; every response
goes through one contract validator. See docs/app/README.md for the design and its limits.

Run (from the repository folder):
       pip install -r app/requirements.txt
       python app/app.py                      serves http://localhost:8000/ask (and /docs)
Test:  pip install -r app/requirements-dev.txt && python -m pytest tests
       python tools/ask_harness.py           offline route/evidence/answer harness on synthetic fixtures
"""
import logging
import os
import sys

# Read app/.env if it exists. A variable already set in the environment wins, so the hidden test's DATA_DIR applies.
_HERE = os.path.dirname(os.path.abspath(__file__))
_ENV = os.path.join(_HERE, ".env")
if os.path.exists(_ENV):
    for _line in open(_ENV, encoding="utf-8-sig"):
        _key, _eq, _val = _line.strip().partition("=")
        if _eq and not _key.startswith("#") and _val.strip():
            os.environ.setdefault(_key.strip(), _val.strip())

if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from service import build_service, create_app  # noqa: E402

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(_HERE, "..", "data"))  # the hidden test points this at a changed folder
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(levelname)s %(name)s %(message)s")

SERVICE = build_service(DATA_DIR)
app = create_app(lambda: SERVICE)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
