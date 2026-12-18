"""Shared fixtures. Every test uses the synthetic world in eval/app/fixtures; none reads the data room,
the scorer questions or the answer key, and none makes a network call."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for sub in ("app", "tools"):
    if str(ROOT / sub) not in sys.path:
        sys.path.insert(0, str(ROOT / sub))

import ask_harness  # noqa: E402
from contract import AskRequest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_remote_model(monkeypatch):
    """Belt and braces: no test may enable remote calls or see a real key."""
    for var in ("ASK_ALLOW_REMOTE_MODEL", "OPENROUTER_API_KEY", "OPENROUTER_GLM_MODEL", "OPENROUTER_MINIMAX_MODEL",
                "ASK_MODEL_PLANNER"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(scope="session")
def world() -> dict:
    return ask_harness.load_world()


@pytest.fixture(scope="session")
def cases() -> list[dict]:
    return ask_harness.load_cases()


@pytest.fixture()
def service(world, tmp_path):
    svc = ask_harness.build_service(world, tmp_path)
    yield svc
    svc.db.close()


@pytest.fixture()
def ask(service):
    def _ask(user_id: str, role: str, question: str, conversation_id: str | None = None):
        return service.ask_traced(AskRequest(question=question, user={"id": user_id, "role": role},
                                             conversation_id=conversation_id))
    return _ask
