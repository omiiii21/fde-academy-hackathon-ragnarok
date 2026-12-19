"""Thread-safe, PII-free SLI/SLO telemetry, stage-level trace explorer, and structured log buffer.

Records only operational signals (timestamps, channel, role, outcome, execution path, intent, topic,
handbook, planner, stage timings, latency ms, and strict contract/citation/refusal checks) — never
question text, claim/customer/policy IDs, or contact details.

Supports:
- Bounded in-memory rolling windows for low-latency SLI/SLO snapshots and live querying
- Optional SQLite persistence via PortalStore (separate from the read-only benchmark DB)
- PII-scrubbed structured log capture from Python `logging` (`claimsdesk`, `lanesure.portal`, etc.)
- Optional OpenTelemetry span emission when `OTEL_EXPORTER_OTLP_ENDPOINT` and `opentelemetry` SDK are present
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
import uuid
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

CONTRACT_KEYS = ("answer", "refused", "sources", "value")

# Allowlisted operational JSON keys preserved verbatim when parsing structured log lines.
SAFE_LOG_FIELD_KEYS = frozenset({
    "request_id", "role", "planner", "intent", "topic", "handbook", "outcome", "reason",
    "source_count", "excluded_count", "planner_error", "planner_ms", "model_id", "usage",
    "total_ms", "spans", "execution_path", "channel", "payout_gate", "problems",
    "event", "method", "path", "status_code", "duration_ms", "error_type",
})

# Defense-in-depth PII / identifier scrubbers for any unstructured log message.
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\w)(?:(?:\+91|0)[\s-]?)?[6-9]\d{2}[\s-]?\d{2,3}[\s-]?\d{4,5}(?!\w)")
_VEHICLE_PLATE_RE = re.compile(r"\b[A-Z]{2}[-\s]?\d{2}[-\s]?[A-Z]{1,2}[-\s]?\d{4}\b")
_RECORD_ID_RE = re.compile(
    r"\b(?:CL-\d{2}-\d{5,8}|CU-\d{4,8}|LS-PC-\d{2}-\d{5,8}|LS-SELF-[A-F0-9]{6}|IN-\d{2}-[A-F0-9]{6}"
    r"|PA-[A-F0-9]{6}|GR-\d{2}-\d{4,8}|SV-\d{2}-\d{4,8}|PY-\d{2}-\d{4,8})\b",
    re.IGNORECASE,
)


def sanitize_log_text(text: str, *, max_len: int = 500) -> str:
    """Scrub emails, phone numbers, vehicle plates, and LaneSure record identifiers from log strings."""
    cleaned = " ".join(str(text or "").split())
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", cleaned)
    cleaned = _PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    cleaned = _RECORD_ID_RE.sub("[REDACTED_ID]", cleaned)
    cleaned = _VEHICLE_PLATE_RE.sub("[REDACTED_PLATE]", cleaned)
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1] + "…"
    return cleaned


def _sanitize_value(val: Any) -> Any:
    if isinstance(val, str):
        return sanitize_log_text(val, max_len=240)
    if isinstance(val, (int, float, bool)) or val is None:
        return val
    if isinstance(val, list):
        return [_sanitize_value(v) for v in val[:24]]
    if isinstance(val, dict):
        return {str(k)[:48]: _sanitize_value(v) for k, v in list(val.items())[:24]}
    return sanitize_log_text(str(val), max_len=160)


def _normalize_spans(raw_spans: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_spans, list):
        return []
    out: list[dict[str, Any]] = []
    for sp in raw_spans[:24]:
        if not isinstance(sp, dict):
            continue
        name = sanitize_log_text(str(sp.get("name") or "stage"), max_len=48)
        start_ms = round(max(0.0, float(sp.get("start_ms") or 0.0)), 2)
        dur_ms = round(max(0.0, float(sp.get("duration_ms") or 0.0)), 2)
        status = str(sp.get("status") or "ok")
        if status not in ("ok", "error", "skipped", "refused"):
            status = "ok"
        detail = sanitize_log_text(str(sp.get("detail") or ""), max_len=96)
        out.append({
            "name": name,
            "start_ms": start_ms,
            "duration_ms": dur_ms,
            "status": status,
            "detail": detail,
        })
    return out


def classify_execution_path(
    *,
    outcome: str,
    refused: bool,
    http_ok: bool,
    handbook: str,
    planner: str,
    model_id: str | None,
) -> str:
    if not http_ok or outcome == "error":
        return "error"
    if refused or outcome == "refused":
        return "refused"
    if planner == "hybrid_rag_llm" or (model_id and handbook.startswith("hybrid_rag")):
        return "rag_llm"
    if planner in ("hybrid_rag_bm25", "hybrid_rag_miss") or handbook.startswith("hybrid_rag"):
        return "rag_bm25"
    if planner in ("glm", "minimax", "fake") or model_id:
        return "model_planner"
    if handbook.startswith("portal_"):
        return "portal"
    return "deterministic"


class TelemetryStoreProtocol(Protocol):
    def save_trace(self, obs_dict: dict[str, Any]) -> None: ...
    def get_trace(self, request_id: str) -> dict[str, Any] | None: ...
    def load_recent_traces(self, limit: int = 1000) -> list[dict[str, Any]]: ...
    def save_log(self, entry_dict: dict[str, Any]) -> None: ...
    def load_recent_logs(self, limit: int = 1000) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class AskObservation:
    ts_utc: str
    channel: str  # "api" | "portal"
    role: str
    outcome: str
    intent: str
    handbook: str
    planner: str
    total_ms: float
    http_ok: bool
    contract_valid: bool
    cited_ok: bool | None  # applicable to answered replies only
    refusal_ok: bool | None  # applicable to refused replies only
    source_count: int
    request_id: str
    topic: str = ""
    reason: str = ""
    execution_path: str = "deterministic"
    excluded_count: int = 0
    planner_ms: float | None = None
    planner_error: str = ""
    model_id: str | None = None
    usage: dict[str, Any] | None = None
    spans: tuple[dict[str, Any], ...] = ()

    def to_dict(self, *, include_spans: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ts_utc": self.ts_utc,
            "channel": self.channel,
            "role": self.role,
            "outcome": self.outcome,
            "execution_path": self.execution_path,
            "intent": self.intent,
            "topic": self.topic,
            "handbook": self.handbook,
            "planner": self.planner,
            "reason": self.reason,
            "total_ms": self.total_ms,
            "planner_ms": self.planner_ms,
            "planner_error": self.planner_error,
            "model_id": self.model_id,
            "usage": self.usage,
            "http_ok": self.http_ok,
            "contract_valid": self.contract_valid,
            "cited_ok": self.cited_ok,
            "refusal_ok": self.refusal_ok,
            "source_count": self.source_count,
            "excluded_count": self.excluded_count,
            "request_id": self.request_id,
            "span_count": len(self.spans),
        }
        if include_spans:
            out["spans"] = list(self.spans)
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AskObservation":
        return cls(
            ts_utc=str(data.get("ts_utc") or ""),
            channel=str(data.get("channel") or "api"),
            role=str(data.get("role") or "unknown"),
            outcome=str(data.get("outcome") or "answered"),
            intent=str(data.get("intent") or ""),
            handbook=str(data.get("handbook") or ""),
            planner=str(data.get("planner") or "rules"),
            total_ms=round(float(data.get("total_ms") or 0.0), 2),
            http_ok=bool(data.get("http_ok", True)),
            contract_valid=bool(data.get("contract_valid", True)),
            cited_ok=data.get("cited_ok"),
            refusal_ok=data.get("refusal_ok"),
            source_count=int(data.get("source_count") or 0),
            request_id=str(data.get("request_id") or ""),
            topic=str(data.get("topic") or ""),
            reason=str(data.get("reason") or ""),
            execution_path=str(data.get("execution_path") or "deterministic"),
            excluded_count=int(data.get("excluded_count") or 0),
            planner_ms=float(data["planner_ms"]) if data.get("planner_ms") is not None else None,
            planner_error=str(data.get("planner_error") or ""),
            model_id=str(data["model_id"]) if data.get("model_id") else None,
            usage=data.get("usage") if isinstance(data.get("usage"), dict) else None,
            spans=tuple(_normalize_spans(data.get("spans") or [])),
        )


@dataclass(frozen=True)
class LogEntry:
    seq: int
    ts_utc: str
    level: str
    logger: str
    message: str
    request_id: str = ""
    fields: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "ts_utc": self.ts_utc,
            "level": self.level,
            "logger": self.logger,
            "message": self.message,
            "request_id": self.request_id,
            "fields": dict(self.fields),
        }


def _percentile(sorted_vals: list[float], pct: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return round(sorted_vals[lo], 2)
    frac = rank - lo
    return round(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac, 2)


def _try_get_otel_tracer() -> Any | None:
    """Return an OpenTelemetry tracer if OTLP is configured and SDK is installed; never raises."""
    if not (os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or os.environ.get("OTEL_SERVICE_NAME")):
        return None
    try:
        from opentelemetry import trace as otel_trace  # type: ignore[import-not-found]
        return otel_trace.get_tracer("lanesure.claimsdesk")
    except Exception:
        return None


class _TelemetryLogHandler(logging.Handler):
    """Logging handler that forwards PII-scrubbed records into a TelemetryTracker."""

    def __init__(self, tracker: "TelemetryTracker"):
        super().__init__(level=logging.INFO)
        self._tracker = tracker

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._tracker.ingest_log_record(record)
        except Exception:
            pass


class TelemetryTracker:
    """Bounded in-memory + optionally persisted SLI/SLO, Trace, and Log tracker."""

    AVAILABILITY_SLO_PCT = 99.5
    LATENCY_P95_SLO_MS = 2000.0
    LATENCY_HARD_CAP_MS = 60000.0
    CONTRACT_SLO_PCT = 100.0
    CITATION_SLO_PCT = 100.0
    REFUSAL_SLO_PCT = 100.0

    def __init__(self, max_events: int = 1000, max_logs: int = 1000):
        self._started_mono = time.monotonic()
        self._started_utc = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        self._events: deque[AskObservation] = deque(maxlen=max_events)
        self._logs: deque[LogEntry] = deque(maxlen=max_logs)
        self._log_seq = 0
        self._total_requests = 0
        self._http_ok_count = 0
        self._contract_valid_count = 0
        self._answered_count = 0
        self._answered_cited_count = 0
        self._refused_count = 0
        self._refusal_clean_count = 0
        self._within_latency_slo_count = 0
        self._outcomes: Counter[str] = Counter()
        self._channels: Counter[str] = Counter()
        self._paths: Counter[str] = Counter()
        self._lock = threading.Lock()
        self._store: TelemetryStoreProtocol | None = None
        self._log_handler: _TelemetryLogHandler | None = None
        self._attached_loggers: list[str] = []
        self._otel_tracer = _try_get_otel_tracer()

    @property
    def otel_enabled(self) -> bool:
        return self._otel_tracer is not None

    @property
    def persistence_enabled(self) -> bool:
        return self._store is not None

    def attach_store(self, store: TelemetryStoreProtocol | None) -> None:
        """Attach an optional persistent store and hydrate recent telemetry once."""
        if store is None:
            return
        with self._lock:
            if self._store is store:
                return
            self._store = store
            should_hydrate_traces = self._total_requests == 0
            should_hydrate_logs = len(self._logs) == 0

        if should_hydrate_traces:
            try:
                rows = store.load_recent_traces(limit=self._events.maxlen or 1000)
                with self._lock:
                    if self._total_requests == 0:
                        for row in rows:
                            obs = AskObservation.from_dict(row)
                            self._append_observation_locked(obs)
            except Exception:
                pass

        if should_hydrate_logs:
            try:
                log_rows = store.load_recent_logs(limit=self._logs.maxlen or 1000)
                with self._lock:
                    if not self._logs:
                        for row in log_rows:
                            self._log_seq += 1
                            entry = LogEntry(
                                seq=self._log_seq,
                                ts_utc=str(row.get("ts_utc") or ""),
                                level=str(row.get("level") or "INFO"),
                                logger=str(row.get("logger") or "claimsdesk"),
                                message=sanitize_log_text(str(row.get("message") or "")),
                                request_id=str(row.get("request_id") or ""),
                                fields=row.get("fields") if isinstance(row.get("fields"), dict) else {},
                            )
                            self._logs.append(entry)
            except Exception:
                pass

    def install_log_handler(
        self,
        logger_names: tuple[str, ...] = ("claimsdesk", "lanesure.portal", "lanesure.telemetry"),
    ) -> None:
        """Attach a single non-duplicating PII-scrubbing handler to operational loggers."""
        with self._lock:
            if self._log_handler is None:
                self._log_handler = _TelemetryLogHandler(self)
            handler = self._log_handler
            for name in logger_names:
                lg = logging.getLogger(name)
                if lg.level == logging.NOTSET and lg.getEffectiveLevel() > logging.INFO:
                    lg.setLevel(logging.INFO)
                # Replace any prior tracker handler so test suites never leak handlers across services.
                for existing in list(lg.handlers):
                    if isinstance(existing, _TelemetryLogHandler) and existing is not handler:
                        lg.removeHandler(existing)
                if handler not in lg.handlers:
                    lg.addHandler(handler)
                if name not in self._attached_loggers:
                    self._attached_loggers.append(name)

    def uninstall_log_handler(self) -> None:
        with self._lock:
            if self._log_handler is None:
                return
            for name in self._attached_loggers:
                logging.getLogger(name).removeHandler(self._log_handler)
            self._attached_loggers.clear()

    def _append_observation_locked(self, obs: AskObservation) -> None:
        self._events.append(obs)
        self._total_requests += 1
        if obs.http_ok:
            self._http_ok_count += 1
        if obs.contract_valid:
            self._contract_valid_count += 1
        if obs.total_ms <= self.LATENCY_P95_SLO_MS:
            self._within_latency_slo_count += 1
        if obs.cited_ok is not None:
            self._answered_count += 1
            if obs.cited_ok:
                self._answered_cited_count += 1
        if obs.refusal_ok is not None:
            self._refused_count += 1
            if obs.refusal_ok:
                self._refusal_clean_count += 1
        self._outcomes[obs.outcome] += 1
        self._channels[obs.channel] += 1
        self._paths[obs.execution_path] += 1

    def _emit_otel(self, obs: AskObservation) -> None:
        tracer = self._otel_tracer
        if tracer is None:
            return
        try:
            with tracer.start_as_current_span("lanesure.ask") as span:
                span.set_attribute("lanesure.request_id", obs.request_id)
                span.set_attribute("lanesure.channel", obs.channel)
                span.set_attribute("lanesure.role", obs.role)
                span.set_attribute("lanesure.outcome", obs.outcome)
                span.set_attribute("lanesure.execution_path", obs.execution_path)
                span.set_attribute("lanesure.intent", obs.intent)
                span.set_attribute("lanesure.handbook", obs.handbook)
                span.set_attribute("lanesure.total_ms", obs.total_ms)
                span.set_attribute("lanesure.source_count", obs.source_count)
                span.set_attribute("lanesure.http_ok", obs.http_ok)
        except Exception:
            pass

    def record_ask(self, resp: Any, trace: Any, *, channel: str = "api", http_ok: bool = True) -> None:
        dumped = resp.model_dump() if hasattr(resp, "model_dump") else dict(resp)
        contract_valid = (
            tuple(sorted(dumped.keys())) == CONTRACT_KEYS
            and isinstance(dumped.get("answer"), str)
            and bool(dumped["answer"].strip())
            and isinstance(dumped.get("sources"), list)
            and isinstance(dumped.get("refused"), bool)
        )
        refused = bool(dumped.get("refused"))
        sources = dumped.get("sources") if isinstance(dumped.get("sources"), list) else []
        outcome = str(getattr(trace, "outcome", "") or ("refused" if refused else "answered"))
        total_ms = float(getattr(trace, "total_ms", 0.0) or 0.0)
        handbook = str(getattr(trace, "handbook", "") or "")
        planner = str(getattr(trace, "planner", "") or "rules")
        model_id_raw = getattr(trace, "model_id", None)
        model_id = str(model_id_raw) if model_id_raw else None

        # Caught internal pipeline errors (ContractViolation, unexpected exceptions) count against Availability.
        effective_http_ok = bool(http_ok) and outcome != "error"

        cited_ok: bool | None = None
        if outcome == "answered" and not refused:
            cited_ok = len(sources) > 0

        refusal_ok: bool | None = None
        if refused:
            refusal_ok = dumped.get("value") is None and len(sources) == 0

        excluded_raw = getattr(trace, "excluded", None)
        excluded_count = len(excluded_raw) if isinstance(excluded_raw, (list, tuple)) else int(
            getattr(trace, "excluded_count", 0) or 0
        )
        planner_ms_raw = getattr(trace, "planner_ms", None)
        planner_ms = round(float(planner_ms_raw), 2) if planner_ms_raw is not None else None
        usage_raw = getattr(trace, "usage", None)
        usage = _sanitize_value(usage_raw) if isinstance(usage_raw, dict) else None
        spans = tuple(_normalize_spans(getattr(trace, "spans", None) or []))
        execution_path = classify_execution_path(
            outcome=outcome,
            refused=refused,
            http_ok=effective_http_ok,
            handbook=handbook,
            planner=planner,
            model_id=model_id,
        )

        obs = AskObservation(
            ts_utc=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            channel=channel,
            role=str(getattr(trace, "role", "") or "unknown"),
            outcome=outcome,
            intent=str(getattr(trace, "intent", "") or ""),
            handbook=handbook,
            planner=planner,
            total_ms=round(total_ms, 2),
            http_ok=effective_http_ok,
            contract_valid=contract_valid,
            cited_ok=cited_ok,
            refusal_ok=refusal_ok,
            source_count=len(sources),
            request_id=str(getattr(trace, "request_id", "") or ""),
            topic=str(getattr(trace, "topic", "") or ""),
            reason=sanitize_log_text(str(getattr(trace, "reason", "") or ""), max_len=80),
            execution_path=execution_path,
            excluded_count=excluded_count,
            planner_ms=planner_ms,
            planner_error=sanitize_log_text(str(getattr(trace, "planner_error", "") or ""), max_len=80),
            model_id=model_id,
            usage=usage,
            spans=spans,
        )

        with self._lock:
            self._append_observation_locked(obs)
            store = self._store

        self._emit_otel(obs)
        if store is not None:
            try:
                store.save_trace(obs.to_dict(include_spans=True))
            except Exception:
                pass

    def record_http_error(
        self,
        *,
        channel: str = "api",
        status_code: int = 500,
        duration_ms: float = 0.0,
        request_id: str = "",
        role: str = "unknown",
        reason: str = "http_5xx",
    ) -> str:
        """Record an unhandled 5xx HTTP response against Availability and Latency SLIs."""
        rid = request_id.strip() or uuid.uuid4().hex[:12]
        obs = AskObservation(
            ts_utc=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            channel=channel,
            role=role,
            outcome="error",
            intent="http_error",
            handbook="",
            planner="none",
            total_ms=round(max(0.0, float(duration_ms)), 2),
            http_ok=False,
            contract_valid=False,
            cited_ok=None,
            refusal_ok=None,
            source_count=0,
            request_id=rid,
            reason=f"{reason}_{status_code}",
            execution_path="error",
            spans=({"name": "http_request", "start_ms": 0.0, "duration_ms": round(max(0.0, float(duration_ms)), 2), "status": "error", "detail": f"HTTP {status_code}"},),
        )
        with self._lock:
            self._append_observation_locked(obs)
            store = self._store
        if store is not None:
            try:
                store.save_trace(obs.to_dict(include_spans=True))
            except Exception:
                pass
        return rid

    def record_log(
        self,
        *,
        level: str,
        logger: str,
        message: str,
        request_id: str = "",
        fields: dict[str, Any] | None = None,
    ) -> None:
        """Record a structured, PII-scrubbed operational log entry."""
        clean_level = str(level or "INFO").upper()
        clean_logger = sanitize_log_text(str(logger or "claimsdesk"), max_len=64)
        clean_fields: dict[str, Any] = {}
        if isinstance(fields, dict):
            for k, v in fields.items():
                if k in SAFE_LOG_FIELD_KEYS:
                    clean_fields[k] = _sanitize_value(v)
        req_id = sanitize_log_text(str(request_id or clean_fields.get("request_id") or ""), max_len=32)
        clean_msg = sanitize_log_text(message, max_len=400)
        ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

        with self._lock:
            self._log_seq += 1
            entry = LogEntry(
                seq=self._log_seq,
                ts_utc=ts,
                level=clean_level,
                logger=clean_logger,
                message=clean_msg,
                request_id=req_id,
                fields=clean_fields,
            )
            self._logs.append(entry)
            store = self._store

        if store is not None:
            try:
                store.save_log(entry.to_dict())
            except Exception:
                pass

    def ingest_log_record(self, record: logging.LogRecord) -> None:
        raw_msg = record.getMessage()
        parsed_fields: dict[str, Any] = {}
        req_id = ""
        summary = raw_msg

        stripped = raw_msg.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                obj = json.loads(stripped)
                if isinstance(obj, dict):
                    for k, v in obj.items():
                        if k in SAFE_LOG_FIELD_KEYS:
                            parsed_fields[k] = _sanitize_value(v)
                    req_id = str(parsed_fields.get("request_id") or "")
                    if parsed_fields.get("outcome") or parsed_fields.get("intent"):
                        bits = [
                            f"outcome={parsed_fields.get('outcome') or 'unknown'}",
                            f"intent={parsed_fields.get('intent') or 'none'}",
                        ]
                        if parsed_fields.get("handbook"):
                            bits.append(f"handbook={parsed_fields['handbook']}")
                        if parsed_fields.get("role"):
                            bits.append(f"role={parsed_fields['role']}")
                        if parsed_fields.get("total_ms") is not None:
                            bits.append(f"total_ms={parsed_fields['total_ms']}")
                        if parsed_fields.get("reason"):
                            bits.append(f"reason={parsed_fields['reason']}")
                        summary = " ".join(bits)
                    elif parsed_fields.get("event"):
                        bits = [f"event={parsed_fields['event']}"]
                        for key in ("method", "path", "status_code", "duration_ms", "role", "reason"):
                            if parsed_fields.get(key) is not None and parsed_fields.get(key) != "":
                                bits.append(f"{key}={parsed_fields[key]}")
                        summary = " ".join(bits)
                    elif "payout_gate" in parsed_fields:
                        summary = f"payout_gate={parsed_fields['payout_gate']} problems={parsed_fields.get('problems', 0)}"
            except Exception:
                pass

        self.record_log(
            level=record.levelname,
            logger=record.name,
            message=summary,
            request_id=req_id,
            fields=parsed_fields,
        )

    @property
    def uptime_s(self) -> float:
        return round(time.monotonic() - self._started_mono, 1)

    @property
    def total_requests(self) -> int:
        with self._lock:
            return self._total_requests

    def get_trace(self, request_id: str) -> dict[str, Any] | None:
        target = request_id.strip()
        if not target:
            return None
        with self._lock:
            for e in reversed(self._events):
                if e.request_id == target:
                    return e.to_dict(include_spans=True)
            store = self._store
        if store is not None and hasattr(store, "get_trace"):
            try:
                persisted = store.get_trace(target)
                if persisted is not None:
                    return AskObservation.from_dict(persisted).to_dict(include_spans=True)
            except Exception:
                pass
        return None

    def query_traces(
        self,
        *,
        limit: int = 100,
        channel: str | None = None,
        role: str | None = None,
        outcome: str | None = None,
        path: str | None = None,
        planner: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        capped = max(1, min(int(limit or 100), 500))
        q = (search or "").strip().lower()
        ch = (channel or "").strip().lower()
        rl = (role or "").strip().lower()
        oc = (outcome or "").strip().lower()
        ep = (path or "").strip().lower()
        pl = (planner or "").strip().lower()

        with self._lock:
            events = list(reversed(self._events))
            total_buffered = len(events)

        matched: list[dict[str, Any]] = []
        for e in events:
            if ch and ch != "all" and e.channel.lower() != ch:
                continue
            if rl and rl != "all" and e.role.lower() != rl:
                continue
            if oc and oc != "all" and e.outcome.lower() != oc:
                continue
            if ep and ep != "all" and e.execution_path.lower() != ep:
                continue
            if pl and pl != "all" and e.planner.lower() != pl:
                continue
            if q:
                hay = " ".join((
                    e.request_id, e.intent, e.topic, e.handbook, e.planner,
                    e.outcome, e.reason, e.role, e.execution_path, e.model_id or "",
                )).lower()
                if q not in hay:
                    continue
            matched.append(e.to_dict(include_spans=True))

        return {
            "total_buffered": total_buffered,
            "total_matched": len(matched),
            "returned": min(len(matched), capped),
            "traces": matched[:capped],
        }

    def query_logs(
        self,
        *,
        limit: int = 200,
        level: str | None = None,
        logger_name: str | None = None,
        request_id: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        capped = max(1, min(int(limit or 200), 500))
        lv = (level or "").strip().upper()
        lg = (logger_name or "").strip().lower()
        rid = (request_id or "").strip().lower()
        q = (search or "").strip().lower()

        with self._lock:
            entries = list(reversed(self._logs))
            total_buffered = len(entries)
        counts_by_level = dict(Counter(e.level for e in entries))

        matched: list[dict[str, Any]] = []
        for e in entries:
            if lv and lv != "ALL" and e.level.upper() != lv:
                continue
            if lg and lg != "all" and e.logger.lower() != lg:
                continue
            if rid and e.request_id.lower() != rid:
                continue
            if q:
                hay = f"{e.request_id} {e.level} {e.logger} {e.message}".lower()
                if q not in hay:
                    continue
            matched.append(e.to_dict())

        return {
            "total_buffered": total_buffered,
            "total_matched": len(matched),
            "returned": min(len(matched), capped),
            "counts_by_level": counts_by_level,
            "logs": matched[:capped],
        }

    def export_jsonl(self, kind: str, **filters: Any) -> str:
        if kind == "logs":
            rows = self.query_logs(limit=500, **filters)["logs"]
        else:
            rows = self.query_traces(limit=500, **filters)["traces"]
        return "\n".join(json.dumps(r, sort_keys=True) for r in rows) + ("\n" if rows else "")

    def snapshot(self, *, recent_limit: int = 25) -> dict[str, Any]:
        with self._lock:
            total = self._total_requests
            http_ok = self._http_ok_count
            contract_ok = self._contract_valid_count
            ans_total = self._answered_count
            ans_cited = self._answered_cited_count
            ref_total = self._refused_count
            ref_clean = self._refusal_clean_count
            within_lat = self._within_latency_slo_count
            outcomes = dict(self._outcomes)
            channels = dict(self._channels)
            paths_counts = dict(self._paths)
            events_copy = list(self._events)
            logs_copy = list(self._logs)
        log_buffered = len(logs_copy)
        log_levels = dict(Counter(e.level for e in logs_copy))

        latencies = sorted(e.total_ms for e in events_copy)
        by_path_vals: dict[str, list[float]] = {}
        for e in events_copy:
            by_path_vals.setdefault(e.execution_path, []).append(e.total_ms)

        latency_by_path: dict[str, dict[str, Any]] = {}
        for path_name, vals in sorted(by_path_vals.items()):
            s_vals = sorted(vals)
            within = sum(1 for v in s_vals if v <= self.LATENCY_P95_SLO_MS)
            latency_by_path[path_name] = {
                "count": len(s_vals),
                "p50": _percentile(s_vals, 50),
                "p95": _percentile(s_vals, 95),
                "p99": _percentile(s_vals, 99),
                "max": round(s_vals[-1], 2),
                "within_slo_pct": round((within / len(s_vals)) * 100.0, 2),
            }

        recent = [e.to_dict(include_spans=True) for e in reversed(events_copy[-recent_limit:])]

        avail_pct = round((http_ok / total) * 100.0, 3) if total else None
        err_budget_rem: float | None = None
        if avail_pct is not None:
            allowed_err = 100.0 - self.AVAILABILITY_SLO_PCT
            actual_err = 100.0 - avail_pct
            err_budget_rem = round(max(0.0, 100.0 - (actual_err / allowed_err) * 100.0), 1)

        p50 = _percentile(latencies, 50)
        p95 = _percentile(latencies, 95)
        p99 = _percentile(latencies, 99)
        max_ms = round(latencies[-1], 2) if latencies else None
        lat_within_pct = round((within_lat / total) * 100.0, 2) if total else None
        contract_pct = round((contract_ok / total) * 100.0, 2) if total else None
        citation_pct = round((ans_cited / ans_total) * 100.0, 2) if ans_total else None
        refusal_pct = round((ref_clean / ref_total) * 100.0, 2) if ref_total else None

        def _status(observed: float | None, target: float, *, lower_is_better: bool = False) -> str:
            if observed is None:
                return "awaiting_traffic"
            ok = observed <= target if lower_is_better else observed >= target
            return "met" if ok else "breached"

        slos = [
            {
                "id": "availability",
                "name": "Service Availability",
                "target": f"≥ {self.AVAILABILITY_SLO_PCT}%",
                "observed": f"{avail_pct:.2f}%" if avail_pct is not None else None,
                "observed_num": avail_pct,
                "samples": total,
                "error_budget_remaining_pct": err_budget_rem,
                "status": _status(avail_pct, self.AVAILABILITY_SLO_PCT),
                "source": "Operational Availability SLO",
            },
            {
                "id": "latency_p95",
                "name": "/ask Latency (p95)",
                "target": f"≤ {int(self.LATENCY_P95_SLO_MS):,} ms (hard cap 60s)",
                "observed": f"{p95:.2f} ms" if p95 is not None else None,
                "observed_num": p95,
                "samples": len(latencies),
                "within_slo_pct": lat_within_pct,
                "status": _status(p95, self.LATENCY_P95_SLO_MS, lower_is_better=True),
                "source": "hackathon/API.md & EVALUATION_PLAN.md",
            },
            {
                "id": "contract_validity",
                "name": "4-Field Contract Compliance",
                "target": "100.0%",
                "observed": f"{contract_pct:.2f}%" if contract_pct is not None else None,
                "observed_num": contract_pct,
                "samples": total,
                "status": _status(contract_pct, self.CONTRACT_SLO_PCT),
                "source": "hackathon/API.md",
            },
            {
                "id": "citation_integrity",
                "name": "Citation Grounding Integrity",
                "target": "100.0%",
                "observed": f"{citation_pct:.2f}%" if citation_pct is not None else None,
                "observed_num": citation_pct,
                "samples": ans_total,
                "status": _status(citation_pct, self.CITATION_SLO_PCT),
                "source": "docs/app/EVALUATION_PLAN.md",
            },
            {
                "id": "refusal_hygiene",
                "name": "Refusal Privacy Hygiene",
                "target": "100.0%",
                "observed": f"{refusal_pct:.2f}%" if refusal_pct is not None else None,
                "observed_num": refusal_pct,
                "samples": ref_total,
                "status": _status(refusal_pct, self.REFUSAL_SLO_PCT),
                "source": "hackathon/API.md & SOP §7",
            },
        ]

        return {
            "started_utc": self._started_utc,
            "uptime_s": self.uptime_s,
            "window_capacity": self._events.maxlen,
            "otel_enabled": self.otel_enabled,
            "persistence_enabled": self.persistence_enabled,
            "totals": {
                "requests": total,
                "http_ok": http_ok,
                "answered": ans_total,
                "refused": ref_total,
                "by_outcome": outcomes,
                "by_channel": channels,
                "by_path": paths_counts,
            },
            "latency_ms": {
                "p50": p50,
                "p95": p95,
                "p99": p99,
                "max": max_ms,
                "slo_target": self.LATENCY_P95_SLO_MS,
                "hard_cap": self.LATENCY_HARD_CAP_MS,
                "within_slo_pct": lat_within_pct,
            },
            "latency_by_path": latency_by_path,
            "log_summary": {
                "buffered": log_buffered,
                "capacity": self._logs.maxlen,
                "by_level": log_levels,
            },
            "error_budget_remaining_pct": err_budget_rem,
            "slos": slos,
            "recent_traces": recent,
        }
