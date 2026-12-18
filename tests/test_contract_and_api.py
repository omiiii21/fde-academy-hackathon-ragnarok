"""The /ask contract: exactly four fields, refusal and not_found semantics, and a safe answer on any failure."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from contract import AskResponse, ContractViolation, validate_response
from service import create_app


@pytest.fixture()
def client(service):
    return TestClient(create_app(lambda: service))


def test_http_shape_is_stable(client):
    r = client.post("/ask", json={"question": "How much will LaneSure pay on my claim CL-26-9999901?",
                                  "user": {"id": "CU-99901", "role": "customer"}, "conversation_id": None})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"answer", "value", "sources", "refused"}
    assert body["value"] == 23500 and body["refused"] is False


def test_conversation_id_is_optional(client):
    r = client.post("/ask", json={"question": "What is the status of my grievance?",
                                  "user": {"id": "CU-99901", "role": "customer"}})
    assert r.status_code == 200 and r.json()["value"] == "open"


@pytest.mark.parametrize("user", [
    {"id": "CU-99901", "role": "admin"},
    {"id": "ST-901", "role": "customer"},
    {"id": "CU-99901", "role": "claims_manager"},
    {"id": "ST-999", "role": "claims_executive"},
    {"id": "ST-901", "role": "claims_manager"},
])
def test_bad_caller_context_is_refused_in_contract_shape(client, user):
    body = client.post("/ask", json={"question": "Status of claim CL-26-9999901?", "user": user}).json()
    assert body == {"answer": body["answer"], "value": None, "sources": [], "refused": True}


def test_unexpected_error_returns_safe_contract_response(service, monkeypatch):
    import handbooks.claim_status as cs

    def boom(self, ctx, plan):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(cs.ClaimStatusHandbook, "run", boom)
    resp, trace = service.ask_traced(__import__("contract").AskRequest(
        question="What is the status of claim CL-26-9999901?", user={"id": "CU-99901", "role": "customer"}))
    assert resp.value is None and resp.sources == [] and not resp.refused
    assert "secret" not in resp.answer and trace.reason == "RuntimeError"


@pytest.mark.parametrize("bad", [
    dict(answer="x", value=1, sources=[], refused=True),
    dict(answer="x", value=None, sources=["a, b"], refused=True),
    dict(answer="", value=None, sources=[], refused=False),
    dict(answer="x", value=None, sources=["a", "a"], refused=False),
    dict(answer="x", value="  ", sources=[], refused=False),
])
def test_validator_rejects_contract_breaks(bad):
    with pytest.raises(ContractViolation):
        validate_response(AskResponse(**bad))


@pytest.mark.parametrize("value", [True, False, [1], {"a": 1}])
def test_value_type_is_strict(value):
    with pytest.raises(ValidationError):
        AskResponse(answer="x", value=value, sources=[], refused=False)


def test_every_harness_response_is_contract_valid(ask, cases):
    for c in cases:
        resp, _ = ask(c["user_id"], c["role"], c["question"], c.get("conversation_id"))
        validate_response(resp)
        if resp.refused:
            assert resp.value is None and resp.sources == []
