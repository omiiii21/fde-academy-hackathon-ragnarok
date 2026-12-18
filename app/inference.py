"""Shared OpenRouter inference adapter with configurable GLM and MiniMax model IDs, plus an offline fake.

Safety defaults:
- Remote calls are OFF unless ASK_ALLOW_REMOTE_MODEL=1 and a model ID is configured. Nothing here is paid
  for or called in tests; tests use FakeProvider or an httpx MockTransport.
- OPENROUTER_API_KEY is read from the runtime environment at call time only. It is never stored on an
  object, logged, put in an exception message or returned.
- Outbound data is minimised: only allow-listed payload keys, identifiers and contact details are replaced
  with placeholders, and the payload is scanned again before sending. Raw rows, documents, media and
  personal data are never sent.
- Model output is untrusted: it must be JSON that validates against the caller's schema.

No fine-tuning happens here. Model choice is configuration; see docs/app/EVALUATION_PLAN.md.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol

API_KEY_ENV = "OPENROUTER_API_KEY"  # the variable's name only; its value is never read outside OpenRouterProvider
DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
MODEL_ENV = {"glm": "OPENROUTER_GLM_MODEL", "minimax": "OPENROUTER_MINIMAX_MODEL"}


class InferenceError(Exception):
    kind = "error"


class RemoteDisabled(InferenceError):
    kind = "disabled"


class ProviderTimeout(InferenceError):
    kind = "timeout"


class ProviderError(InferenceError):
    kind = "provider_error"


class InvalidOutput(InferenceError):
    kind = "invalid_output"


class UnsafePayload(InferenceError):
    kind = "unsafe_payload"


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost: float | None = None  # as reported by the provider, if it reports one; never estimated here


@dataclass(frozen=True)
class Completion:
    content: str
    model_id: str
    latency_ms: float
    usage: Usage | None = None


class Provider(Protocol):
    def complete(self, *, model_id: str, messages: list[dict], response_schema: dict | None,
                 timeout_s: float, max_tokens: int) -> Completion: ...


# ---------------------------------------------------------------------------------------------- minimisation
_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bCL-\d{2}-\d{7}\b"), "[CLAIM_REF]"),
    (re.compile(r"\bLS-PC-\d{2}-\d{6}\b"), "[POLICY_REF]"),
    (re.compile(r"\bCU-\d{4,8}\b"), "[CUSTOMER_REF]"),
    (re.compile(r"\bST-\d{3,6}\b"), "[STAFF_REF]"),
    (re.compile(r"\bGR-\d{5}\b"), "[GRIEVANCE_REF]"),
    (re.compile(r"\bPY-\d{2}-\d{7}\b"), "[PAYMENT_REF]"),
    (re.compile(r"\b[A-Z]{2}[ -]?\d{1,2}[ -]?[A-Z]{1,3}[ -]?\d{3,4}\b"), "[VEHICLE_REG]"),
    (re.compile(r"[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"), "[EMAIL]"),
    (re.compile(r"(?:\+?\d[\d\s-]{8,}\d)"), "[NUMBER]"),
)
_RESIDUAL_PII = re.compile(
    r"\b(?:CL-\d|LS-PC-\d|CU-\d|ST-\d|GR-\d|PY-\d)|[\w.+-]+@[A-Za-z0-9-]+\.[A-Za-z]|\d{8,}"
)
MAX_OUTBOUND_QUESTION_CHARS = 400


def minimize_question(question: str) -> str:
    text = question[:MAX_OUTBOUND_QUESTION_CHARS]
    for pattern, placeholder in _REDACTIONS:
        text = pattern.sub(placeholder, text)
    return text


def check_payload(payload: Mapping[str, Any], allowed_keys: frozenset[str]) -> None:
    extra = set(payload) - allowed_keys
    if extra:
        raise UnsafePayload("payload has keys outside the allow-list")
    if _RESIDUAL_PII.search(json.dumps(payload, ensure_ascii=False)):
        raise UnsafePayload("payload still contains an identifier, contact detail or long number")


# ---------------------------------------------------------------------------------------------- validation
def validate_json(value: Any, schema: Mapping[str, Any]) -> None:
    """A small validator for the flat schemas used here (object, string enum, number range, array of enum)."""
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            raise InvalidOutput("expected an object")
        props = schema.get("properties", {})
        missing = [k for k in schema.get("required", []) if k not in value]
        if missing:
            raise InvalidOutput("missing required keys")
        if schema.get("additionalProperties") is False and set(value) - set(props):
            raise InvalidOutput("unexpected keys")
        for key, sub in props.items():
            if key in value:
                validate_json(value[key], sub)
    elif kind == "string":
        if not isinstance(value, str):
            raise InvalidOutput("expected a string")
    elif kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise InvalidOutput("expected a number")
        if "minimum" in schema and value < schema["minimum"] or "maximum" in schema and value > schema["maximum"]:
            raise InvalidOutput("number out of range")
    elif kind == "array":
        if not isinstance(value, list) or len(value) > schema.get("maxItems", 1_000):
            raise InvalidOutput("expected a short array")
        for item in value:
            validate_json(item, schema.get("items", {}))
    if "enum" in schema and value not in schema["enum"]:
        raise InvalidOutput("value outside the allowed set")


def parse_json_object(content: str) -> dict:
    text = content.strip()
    if text.startswith("```"):  # tolerate a fenced block, nothing more creative
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise InvalidOutput("output is not JSON") from exc
    if not isinstance(data, dict):
        raise InvalidOutput("output is not a JSON object")
    return data


# ---------------------------------------------------------------------------------------------- providers
class OpenRouterProvider:
    """OpenAI-compatible chat completions on OpenRouter. One attempt per call; the caller owns fallbacks."""

    def __init__(self, base_url: str = DEFAULT_BASE_URL, *, transport: Any = None,
                 data_collection: str = "deny", key_reader: Callable[[], str | None] | None = None):
        self.base_url = base_url.rstrip("/")
        self._transport = transport  # tests pass httpx.MockTransport; production leaves it None
        self._data_collection = data_collection
        self._key_reader = key_reader or (lambda: os.environ.get(API_KEY_ENV))

    def __repr__(self) -> str:
        return f"OpenRouterProvider(base_url={self.base_url!r})"

    def complete(self, *, model_id: str, messages: list[dict], response_schema: dict | None,
                 timeout_s: float, max_tokens: int) -> Completion:
        import httpx

        key = self._key_reader()
        if not key:
            raise RemoteDisabled(f"{API_KEY_ENV} is not set in the runtime environment")
        body: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "temperature": 0,
            "max_tokens": max_tokens,
            "provider": {"data_collection": self._data_collection},
            "usage": {"include": True},
        }
        if response_schema is not None:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "route_plan", "strict": True, "schema": response_schema}}
        started = time.perf_counter()
        try:
            with httpx.Client(timeout=httpx.Timeout(timeout_s), transport=self._transport) as client:
                resp = client.post(f"{self.base_url}/chat/completions", json=body,
                                   headers={"Authorization": f"Bearer {key}", "X-Title": "claims-desk-eval"})
        except httpx.TimeoutException:
            raise ProviderTimeout("provider timed out") from None
        except httpx.HTTPError:
            raise ProviderError("provider request failed") from None
        finally:
            del key
        latency_ms = (time.perf_counter() - started) * 1000
        if resp.status_code != 200:
            raise ProviderError(f"provider returned HTTP {resp.status_code}")
        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError):
            raise InvalidOutput("provider response has no message content") from None
        raw_usage = data.get("usage") or {}
        usage = Usage(raw_usage.get("prompt_tokens"), raw_usage.get("completion_tokens"),
                      raw_usage.get("cost") if isinstance(raw_usage.get("cost"), (int, float)) else None)
        return Completion(content=content, model_id=model_id, latency_ms=latency_ms, usage=usage)


@dataclass
class FakeProvider:
    """Offline provider for tests and the harness. Each script entry is one call's outcome:
    ("ok", content[, Usage]) | ("error",) | ("timeout",) | ("invalid", content) | ("slow", seconds, content)."""

    script: list[tuple] = field(default_factory=list)
    calls: list[dict] = field(default_factory=list)
    default: tuple | None = None

    def complete(self, *, model_id: str, messages: list[dict], response_schema: dict | None,
                 timeout_s: float, max_tokens: int) -> Completion:
        self.calls.append({"model_id": model_id, "messages": messages, "timeout_s": timeout_s})
        step = self.script.pop(0) if self.script else self.default
        if step is None:
            raise ProviderError("fake provider has no scripted response")
        kind = step[0]
        if kind == "ok":
            return Completion(step[1], model_id, 1.0, step[2] if len(step) > 2 else Usage(10, 5, None))
        if kind == "invalid":
            return Completion(step[1], model_id, 1.0, Usage(10, 5, None))
        if kind == "timeout":
            raise ProviderTimeout("fake timeout")
        if kind == "slow":
            if step[1] > timeout_s:
                raise ProviderTimeout("fake call exceeded its budget")
            return Completion(step[2], model_id, step[1] * 1000, Usage(10, 5, None))
        raise ProviderError("fake provider error")


# ---------------------------------------------------------------------------------------------- adapter
@dataclass(frozen=True)
class InferenceConfig:
    allow_remote: bool
    base_url: str
    models: dict[str, str]  # alias -> model ID; only configured aliases appear
    timeout_s: float

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "InferenceConfig":
        env = os.environ if env is None else env
        models = {alias: env[var].strip() for alias, var in MODEL_ENV.items() if env.get(var, "").strip()}
        try:
            timeout_s = min(max(float(env.get("ASK_MODEL_TIMEOUT_S", "8")), 0.5), 20.0)
        except ValueError:
            timeout_s = 8.0
        return cls(allow_remote=env.get("ASK_ALLOW_REMOTE_MODEL", "") == "1",
                   base_url=env.get("OPENROUTER_BASE_URL", DEFAULT_BASE_URL), models=models, timeout_s=timeout_s)


@dataclass
class InferenceAdapter:
    provider: Provider | None
    models: dict[str, str]
    allowed_payload_keys: frozenset[str]
    max_tokens: int = 200

    @classmethod
    def from_config(cls, config: InferenceConfig, allowed_payload_keys: frozenset[str]) -> "InferenceAdapter":
        provider = OpenRouterProvider(config.base_url) if config.allow_remote else None
        return cls(provider, dict(config.models), allowed_payload_keys)

    def available(self, alias: str) -> bool:
        return self.provider is not None and alias in self.models

    def structured(self, alias: str, *, system: str, payload: Mapping[str, Any], schema: Mapping[str, Any],
                   timeout_s: float) -> tuple[dict, Completion]:
        if self.provider is None:
            raise RemoteDisabled("remote model calls are disabled")
        model_id = self.models.get(alias)
        if not model_id:
            raise RemoteDisabled(f"no model ID configured for '{alias}'")
        check_payload(payload, self.allowed_payload_keys)
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False, sort_keys=True)}]
        completion = self.provider.complete(model_id=model_id, messages=messages, response_schema=dict(schema),
                                            timeout_s=timeout_s, max_tokens=self.max_tokens)
        data = parse_json_object(completion.content)
        validate_json(data, schema)
        return data, completion
