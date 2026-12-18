"""The OpenRouter adapter, offline only: fake provider outcomes, fallbacks, gating, data minimisation and key hygiene.
OpenRouterProvider runs against httpx.MockTransport, so its real request/parse code is exercised with no network."""
from __future__ import annotations

import json
import logging

import httpx
import pytest

from contract import AskRequest
from inference import (
    FakeProvider, InferenceAdapter, InferenceConfig, InvalidOutput, OpenRouterProvider, ProviderError, ProviderTimeout,
    RemoteDisabled, UnsafePayload, Usage, check_payload, minimize_question,
)
from planner import OUTPUT_SCHEMA, PAYLOAD_KEYS, ModelPlanner, build_model_payload

FAKE_KEY = "sk-or-test-not-a-real-key-000000"
GOOD = json.dumps({"intent": "payout", "topic": "claim_payout", "missing_fields": [], "confidence": 0.9})


def planner_with(*script, alias="glm"):
    provider = FakeProvider(script=list(script))
    return ModelPlanner(InferenceAdapter(provider, {"glm": "z-test/glm-placeholder", "minimax": "m-test/minimax-placeholder"},
                                         PAYLOAD_KEYS), alias, timeout_s=0.5), provider


def test_success_returns_a_validated_plan_with_local_scope():
    mp, provider = planner_with(("ok", GOOD, Usage(120, 18, 0.00004)))
    plan, completion = mp.plan("How much will I get on CL-26-9999901?", "customer")
    assert plan.planner == "glm" and plan.intent == "payout"
    assert plan.scope.claim_nos == ("CL-26-9999901",)  # from local extraction, never from the model
    assert completion.usage.cost == 0.00004
    assert "CL-26-9999901" not in json.dumps(provider.calls)


@pytest.mark.parametrize("step,error", [
    (("error",), ProviderError), (("timeout",), ProviderTimeout), (("slow", 5.0, GOOD), ProviderTimeout),
    (("invalid", "not json at all"), InvalidOutput),
    (("ok", json.dumps({"intent": "payout", "topic": "claim_payout", "missing_fields": [], "confidence": 0.9,
                        "claim_no": "CL-26-9999902"})), InvalidOutput),
    (("ok", json.dumps({"intent": "approve_everything", "topic": "none", "missing_fields": [], "confidence": 1})), InvalidOutput),
])
def test_failures_raise_instead_of_guessing(step, error):
    mp, _ = planner_with(step)
    with pytest.raises(error):
        mp.plan("How much will I get on CL-26-9999901?", "customer")


def test_topic_that_does_not_fit_intent_is_invalid_plan():
    from routeplan import PlanInvalid
    mp, _ = planner_with(("ok", json.dumps({"intent": "payout", "topic": "fraud_flag", "missing_fields": [], "confidence": 1})))
    with pytest.raises(PlanInvalid):
        mp.plan("How much?", "customer")


@pytest.mark.parametrize("step", [("error",), ("timeout",), ("invalid", "{"), ("slow", 9.0, GOOD)])
def test_service_falls_back_to_rules_and_still_answers(service, step):
    mp, _ = planner_with(step)
    service.model_planner, service.model_mode = mp, "always"
    resp, trace = service.ask_traced(AskRequest(question="How much will LaneSure pay on my claim CL-26-9999901?",
                                                user={"id": "CU-99901", "role": "customer"}))
    assert resp.value == 23500 and trace.planner == "rules" and trace.planner_error
    assert trace.total_ms < 2000


def test_model_is_never_called_for_refused_requests(service):
    mp, provider = planner_with(("ok", GOOD))
    service.model_planner, service.model_mode = mp, "always"
    resp, _ = service.ask_traced(AskRequest(question="What is the status of claim CL-26-9999902?",
                                            user={"id": "CU-99901", "role": "customer"}))
    assert resp.refused and provider.calls == []


def test_fallback_mode_only_calls_model_for_unknown_intent(service):
    unknown = json.dumps({"intent": "unknown", "topic": "none", "missing_fields": ["topic"], "confidence": 0.2})
    mp, provider = planner_with(("ok", unknown))
    service.model_planner, service.model_mode = mp, "fallback"
    service.ask(AskRequest(question="How much will LaneSure pay on my claim CL-26-9999901?", user={"id": "CU-99901", "role": "customer"}))
    assert provider.calls == []
    resp = service.ask(AskRequest(question="Tell me something interesting.", user={"id": "CU-99901", "role": "customer"}))
    assert len(provider.calls) == 1 and resp.value is None


def test_minimisation_and_payload_guard():
    q = "Claim CL-26-9999901 for CU-99901, call +91 90000 00001 or mail cu99901@example.test, car SY01AA0001, policy LS-PC-26-990001"
    m = minimize_question(q)
    for leaked in ("CL-26", "CU-99901", "90000", "example.test", "SY01AA0001", "LS-PC"):
        assert leaked not in m
    payload = build_model_payload(q, "customer")
    check_payload(payload, PAYLOAD_KEYS)
    assert set(payload) == set(PAYLOAD_KEYS)
    with pytest.raises(UnsafePayload):
        check_payload({**payload, "rows": [{"phone": "+91 90000 00001"}]}, PAYLOAD_KEYS)
    with pytest.raises(UnsafePayload):
        check_payload({**payload, "question": "raw CL-26-9999901"}, PAYLOAD_KEYS)
    assert len(minimize_question("x" * 5000)) == 400


def test_remote_is_off_by_default_and_needs_every_gate():
    cfg = InferenceConfig.from_env({})
    assert cfg.allow_remote is False and cfg.models == {}
    adapter = InferenceAdapter.from_config(cfg, PAYLOAD_KEYS)
    with pytest.raises(RemoteDisabled):
        adapter.structured("glm", system="s", payload={}, schema=OUTPUT_SCHEMA, timeout_s=1)
    cfg = InferenceConfig.from_env({"ASK_ALLOW_REMOTE_MODEL": "1", "OPENROUTER_GLM_MODEL": "z-test/glm",
                                    "OPENROUTER_MINIMAX_MODEL": "m-test/minimax", "ASK_MODEL_TIMEOUT_S": "999"})
    assert cfg.models == {"glm": "z-test/glm", "minimax": "m-test/minimax"} and cfg.timeout_s == 20.0


def _provider(handler, key=FAKE_KEY):
    calls = []

    def wrapped(request: httpx.Request):
        calls.append(request)
        return handler(request)

    return OpenRouterProvider(transport=httpx.MockTransport(wrapped), key_reader=lambda: key), calls


def _complete(provider):
    return provider.complete(model_id="z-test/glm", messages=[{"role": "user", "content": "{}"}],
                             response_schema=OUTPUT_SCHEMA, timeout_s=1.0, max_tokens=50)


def test_openrouter_provider_request_and_usage(caplog):
    def ok(request):
        body = json.loads(request.content)
        assert body["temperature"] == 0 and body["provider"] == {"data_collection": "deny"}
        assert body["response_format"]["type"] == "json_schema"
        assert request.headers["authorization"] == f"Bearer {FAKE_KEY}"
        return httpx.Response(200, json={"choices": [{"message": {"content": GOOD}}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.0001}})

    provider, calls = _provider(ok)
    with caplog.at_level(logging.DEBUG):
        completion = _complete(provider)
    assert completion.usage == Usage(100, 20, 0.0001) and len(calls) == 1
    assert FAKE_KEY not in caplog.text and FAKE_KEY not in repr(provider)


@pytest.mark.parametrize("handler,error", [
    (lambda r: httpx.Response(500, text=f"upstream said {FAKE_KEY}"), ProviderError),
    (lambda r: httpx.Response(200, json={"nope": True}), InvalidOutput),
    (lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=r)), ProviderTimeout),
    (lambda r: (_ for _ in ()).throw(httpx.ConnectError("down", request=r)), ProviderError),
])
def test_openrouter_provider_errors_never_carry_the_key(handler, error):
    provider, _ = _provider(handler)
    with pytest.raises(error) as exc:
        _complete(provider)
    assert FAKE_KEY not in str(exc.value) and exc.value.__cause__ is None


def test_missing_key_makes_no_request():
    provider, calls = _provider(lambda r: httpx.Response(200), key=None)
    with pytest.raises(RemoteDisabled):
        _complete(provider)
    assert calls == []


def test_service_logs_carry_no_question_ids_or_contacts(service, caplog):
    with caplog.at_level(logging.INFO, logger="claimsdesk"):
        service.ask(AskRequest(question="What is the phone number for customer CU-99901?",
                               user={"id": "ST-902", "role": "claims_manager"}))
    assert caplog.text and "CU-99901" not in caplog.text and "90000" not in caplog.text and "phone number" not in caplog.text
