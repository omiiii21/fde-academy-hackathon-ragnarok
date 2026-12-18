"""Thread-safe, PII-free in-memory SLI/SLO telemetry for LaneSure /ask and Portal endpoints.

Records only operational signals (timestamps, channel, role, outcome, intent, handbook, planner, latency ms,
and strict contract/citation/refusal checks) — never question text, claim/customer IDs, or contact details.
"""
from __future__ import annotations

import math
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

CONTRACT_KEYS = ("answer", "refused", "sources", "value")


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


class TelemetryTracker:
    """Bounded in-memory SLI/SLO tracker grounded in API.md and docs/app/EVALUATION_PLAN.md."""

    AVAILABILITY_SLO_PCT = 99.5
    LATENCY_P95_SLO_MS = 2000.0
    LATENCY_HARD_CAP_MS = 60000.0
    CONTRACT_SLO_PCT = 100.0
    CITATION_SLO_PCT = 100.0
    REFUSAL_SLO_PCT = 100.0

    def __init__(self, max_events: int = 1000):
        self._started_mono = time.monotonic()
        self._started_utc = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        self._events: deque[AskObservation] = deque(maxlen=max_events)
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
        self._lock = threading.Lock()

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

        cited_ok: bool | None = None
        if outcome == "answered" and not refused:
            cited_ok = len(sources) > 0

        refusal_ok: bool | None = None
        if refused:
            refusal_ok = dumped.get("value") is None and len(sources) == 0

        obs = AskObservation(
            ts_utc=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            channel=channel,
            role=str(getattr(trace, "role", "") or "unknown"),
            outcome=outcome,
            intent=str(getattr(trace, "intent", "") or ""),
            handbook=str(getattr(trace, "handbook", "") or ""),
            planner=str(getattr(trace, "planner", "") or "rules"),
            total_ms=round(total_ms, 2),
            http_ok=bool(http_ok),
            contract_valid=contract_valid,
            cited_ok=cited_ok,
            refusal_ok=refusal_ok,
            source_count=len(sources),
            request_id=str(getattr(trace, "request_id", "") or ""),
        )

        with self._lock:
            self._events.append(obs)
            self._total_requests += 1
            if obs.http_ok:
                self._http_ok_count += 1
            if obs.contract_valid:
                self._contract_valid_count += 1
            if obs.total_ms <= self.LATENCY_P95_SLO_MS:
                self._within_latency_slo_count += 1
            if cited_ok is not None:
                self._answered_count += 1
                if cited_ok:
                    self._answered_cited_count += 1
            if refusal_ok is not None:
                self._refused_count += 1
                if refusal_ok:
                    self._refusal_clean_count += 1
            self._outcomes[outcome] += 1
            self._channels[channel] += 1

    @property
    def uptime_s(self) -> float:
        return round(time.monotonic() - self._started_mono, 1)

    @property
    def total_requests(self) -> int:
        with self._lock:
            return self._total_requests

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
            latencies = sorted(e.total_ms for e in self._events)
            recent = [
                {
                    "ts_utc": e.ts_utc,
                    "channel": e.channel,
                    "role": e.role,
                    "outcome": e.outcome,
                    "intent": e.intent,
                    "handbook": e.handbook,
                    "planner": e.planner,
                    "total_ms": e.total_ms,
                    "source_count": e.source_count,
                    "contract_valid": e.contract_valid,
                    "request_id": e.request_id,
                }
                for e in reversed(list(self._events)[-recent_limit:])
            ]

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
            "totals": {
                "requests": total,
                "http_ok": http_ok,
                "answered": ans_total,
                "refused": ref_total,
                "by_outcome": outcomes,
                "by_channel": channels,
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
            "error_budget_remaining_pct": err_budget_rem,
            "slos": slos,
            "recent_traces": recent,
        }
