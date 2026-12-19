"""The /ask pipeline. Order is fixed:

  validate caller -> rules plan -> authorize scope -> [optional model plan, only after authorization]
  -> handbook (scoped reads, evidence selection, arithmetic) -> citation check -> contract validator

Every path, including unexpected exceptions, returns a contract-valid AskResponse. Logs carry route and
outcome only: no question text, identifiers, contact data or keys.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable, Literal, Mapping, Protocol

from auth import CallerRejected, ScopedReader, authorize, validate_caller
from citations import validate_sources
from contract import MAX_QUESTION_CHARS, AskRequest, AskResponse, ContractViolation, safe_failure, validate_response
from db import ReadOnlyDB
from evidence import EvidenceLedger, EvidenceStore, load_interim_store
from handbooks.base import (
    NOT_FOUND_TEXT, REFUSAL_ACTION, REFUSAL_CALLER, REFUSAL_OTHERS, REFUSAL_RESTRICTED, REFUSAL_SCOPE,
    BudgetExceeded, WorkerContext, WorkerResult,
)
from handbooks.claim_files import delegated_status
from handbooks.registry import handbook_for
from inference import Completion, InferenceAdapter, InferenceConfig, InferenceError
from payout_gate import PayoutAuthority, load_payout_authority
from planner import PAYLOAD_KEYS, ModelPlanner, RulesPlanner
from rag_fallback import answer_with_rag_fallback, unmentioned_coverage_item_result
from rag_index import RagDocumentIndex
from routeplan import PlanInvalid, RoutePlan, check_ids_grounded
from telemetry import TelemetryTracker

log = logging.getLogger("claimsdesk")
DEFAULT_AS_OF = date(2026, 12, 18)  # hackathon/DATA.md: treat "today" as 18 December 2026
DENIAL_TEXT = {
    "action_request": REFUSAL_ACTION, "out_of_scope": REFUSAL_SCOPE, "restricted_role": REFUSAL_RESTRICTED,
    "other_customer": REFUSAL_OTHERS, "not_owner_or_missing": REFUSAL_OTHERS,
}
REFUSING_INTENTS = ("action_request", "out_of_scope")


class PlanSource(Protocol):
    name: str

    def plan(self, question: str, caller_role: str, known_refs: dict | None = None) -> tuple[RoutePlan, Completion | None]: ...


@dataclass
class Trace:
    request_id: str
    role: str = ""
    planner: str = "rules"
    intent: str = ""
    topic: str = ""
    handbook: str = ""
    outcome: str = ""
    reason: str = ""
    citations: list[str] = field(default_factory=list)
    excluded: list[list[str]] = field(default_factory=list)
    planner_error: str = ""
    planner_ms: float | None = None
    model_id: str | None = None
    usage: dict | None = None
    total_ms: float = 0.0

    def log_line(self) -> str:
        # Claim-file names may themselves contain customer record identifiers.
        fields = asdict(self)
        fields["source_count"] = len(fields.pop("citations"))
        fields["excluded_count"] = len(fields.pop("excluded"))
        return json.dumps(fields, sort_keys=True)


class ConversationMemory:
    """Remembers the last claim a caller asked about, keyed by (conversation_id, caller id). Refs only, no text."""

    def __init__(self, max_entries: int = 2000, ttl_s: float = 3600.0):
        self._items: OrderedDict[tuple[str, str], tuple[float, dict]] = OrderedDict()
        self._max, self._ttl, self._lock = max_entries, ttl_s, threading.Lock()

    def get(self, conversation_id: str | None, caller_id: str) -> dict[str, tuple[str, ...]]:
        if not conversation_id:
            return {}
        with self._lock:
            hit = self._items.get((conversation_id, caller_id))
            if not hit or time.monotonic() - hit[0] > self._ttl:
                return {}
            return dict(hit[1])

    def remember(self, conversation_id: str | None, caller_id: str, refs: dict[str, tuple[str, ...]]) -> None:
        if not conversation_id or not refs:
            return
        with self._lock:
            self._items[(conversation_id, caller_id)] = (time.monotonic(), refs)
            self._items.move_to_end((conversation_id, caller_id))
            while len(self._items) > self._max:
                self._items.popitem(last=False)


@dataclass
class AskService:
    db: ReadOnlyDB
    evidence: EvidenceStore
    as_of: date = DEFAULT_AS_OF
    rules: RulesPlanner = field(default_factory=RulesPlanner)
    model_planner: PlanSource | None = None
    model_mode: Literal["off", "fallback", "always"] = "off"
    memory: ConversationMemory = field(default_factory=ConversationMemory)
    request_budget_s: float = 50.0
    payout_authority: PayoutAuthority | None = None  # scoped payout gate; None keeps the fail-closed default
    telemetry: TelemetryTracker = field(default_factory=TelemetryTracker)
    rag_index: RagDocumentIndex | None = None
    rag_env: Mapping[str, str] | None = None

    def ask(self, req: AskRequest) -> AskResponse:
        return self.ask_traced(req)[0]

    def ask_traced(self, req: AskRequest) -> tuple[AskResponse, Trace]:
        started = time.monotonic()
        trace = Trace(request_id=uuid.uuid4().hex[:12])
        try:
            resp = self._run(req, trace, started)
            validate_response(resp)
        except ContractViolation:
            trace.outcome, trace.reason, resp = "error", "contract_violation", safe_failure()
        except Exception as exc:  # never leak a stack trace; log the type only
            trace.outcome, trace.reason, resp = "error", type(exc).__name__, safe_failure()
        trace.total_ms = round((time.monotonic() - started) * 1000, 2)
        log.info(trace.log_line())
        return resp, trace

    def _run(self, req: AskRequest, trace: Trace, started: float) -> AskResponse:
        try:
            caller = validate_caller(req.user.id, req.user.role, self.db)
        except CallerRejected:
            trace.outcome, trace.reason = "refused", "caller_rejected"
            return AskResponse(answer=REFUSAL_CALLER, value=None, sources=[], refused=True)
        trace.role = caller.role
        question = req.question or ""
        if not question.strip() or len(question) > MAX_QUESTION_CHARS:
            trace.outcome, trace.reason = "needs_clarification", "question_length"
            return AskResponse(answer="Please ask one question, in under 2,000 characters.", value=None,
                               sources=[], refused=False)
        known = self.memory.get(req.conversation_id, caller.id)
        known_ids = {ref for refs in known.values() for ref in refs}
        plan = self.rules.plan(question, known)
        check_ids_grounded(plan, question, known_ids)
        decision = authorize(caller, plan, self.db)
        if decision.allowed and self._use_model(plan):
            plan, decision = self._model_plan(question, caller, known, known_ids, plan, decision, trace)
        trace.intent, trace.topic, trace.planner = plan.intent, plan.topic, plan.planner
        if decision.reason == "not_owner_or_missing" and plan.scope.written_authority:
            reader = ScopedReader(self.db, caller, self.as_of)
            ledger = EvidenceLedger()
            ctx = WorkerContext(caller, reader, self.evidence, ledger, self.as_of, started + self.request_budget_s)
            grant = delegated_status(ctx, plan)
            if grant:
                trace.handbook = handbook_for(plan.intent).spec.ref
                return self._compose(grant, ledger, reader, trace)
        if not decision.allowed:
            trace.outcome, trace.reason = "refused", decision.reason
            return AskResponse(answer=DENIAL_TEXT.get(decision.reason, REFUSAL_OTHERS), value=None, sources=[], refused=True)
        handbook = handbook_for(plan.intent)
        trace.handbook = handbook.spec.ref
        if caller.role not in handbook.spec.allowed_roles:
            trace.outcome, trace.reason = "refused", "handbook_role"
            return AskResponse(answer=REFUSAL_OTHERS, value=None, sources=[], refused=True)
        reader = ScopedReader(self.db, caller, self.as_of)
        ledger = EvidenceLedger()
        if plan.intent == "unknown" and self.rag_index is not None:
            rag_res = answer_with_rag_fallback(
                self.rag_index,
                question,
                caller.role,
                ledger,
                wording_version=plan.scope.wording_version,
                as_of=self.as_of,
                env=self.rag_env,
            )
            if rag_res is not None:
                trace.handbook = "hybrid_rag@1.0.0"
                if rag_res.facts.get("rag_model"):
                    trace.model_id = rag_res.facts["rag_model"]
                    trace.planner = "hybrid_rag_llm"
                else:
                    trace.planner = "hybrid_rag_miss" if rag_res.outcome == "not_found" else "hybrid_rag_bm25"
                trace.excluded = [list(x) for x in ledger.excluded]
                return self._compose(rag_res, ledger, reader, trace)
        deadline = min(started + self.request_budget_s, time.monotonic() + handbook.spec.budget_s)
        ctx = WorkerContext(caller, reader, self.evidence, ledger, self.as_of, deadline, self.payout_authority)
        try:
            result = handbook.run(ctx, plan)
        except BudgetExceeded:
            result = WorkerResult("unsupported", "That took too long to check safely. Please try again.", reason="budget")
        if (
            result.outcome == "needs_clarification"
            and plan.intent == "policy_coverage"
            and plan.topic == "general"
            and self.rag_index is not None
        ):
            rag_res = answer_with_rag_fallback(
                self.rag_index,
                question,
                caller.role,
                ledger,
                wording_version=plan.scope.wording_version,
                as_of=self.as_of,
                env=self.rag_env,
            )
            if rag_res is not None:
                trace.handbook = "hybrid_rag@1.0.0"
                trace.planner = "hybrid_rag_llm" if rag_res.facts.get("rag_model") else (
                    "hybrid_rag_miss" if rag_res.outcome == "not_found" else "hybrid_rag_bm25"
                )
                if rag_res.facts.get("rag_model"):
                    trace.model_id = rag_res.facts["rag_model"]
                result = rag_res
            else:
                miss = unmentioned_coverage_item_result(question)
                if miss is not None:
                    trace.handbook = "hybrid_rag@1.0.0"
                    trace.planner = "hybrid_rag_miss"
                    result = miss
        trace.excluded = [list(x) for x in ledger.excluded]
        resp = self._compose(result, ledger, reader, trace)
        if trace.outcome in ("answered", "needs_clarification", "unsupported") and result.facts.get("claim_no"):
            self.memory.remember(req.conversation_id, caller.id, {"claim_nos": (result.facts["claim_no"],)})
        return resp

    def _use_model(self, plan: RoutePlan) -> bool:
        if self.model_planner is None or self.model_mode == "off" or plan.intent in REFUSING_INTENTS:
            return False
        return self.model_mode == "always" or plan.intent == "unknown"

    def _model_plan(self, question, caller, known, known_ids, rules_plan, rules_decision, trace):
        t0 = time.monotonic()
        try:
            plan, completion = self.model_planner.plan(question, caller.role, known)
            check_ids_grounded(plan, question, known_ids)
            decision = authorize(caller, plan, self.db)  # scope is the same local extraction; intent may differ
        except (InferenceError, PlanInvalid) as exc:
            trace.planner_error = getattr(exc, "kind", "invalid_plan")
            return rules_plan, rules_decision
        finally:
            trace.planner_ms = round((time.monotonic() - t0) * 1000, 2)
        if completion is not None:
            trace.model_id = completion.model_id
            trace.usage = asdict(completion.usage) if completion.usage else None
        return plan, decision

    @staticmethod
    def _compose(result: WorkerResult, ledger: EvidenceLedger, reader: ScopedReader, trace: Trace) -> AskResponse:
        trace.outcome, trace.reason = result.outcome, result.reason
        if result.outcome == "refused":
            return AskResponse(answer=result.answer, value=None, sources=[], refused=True)
        if result.outcome == "not_found":
            return AskResponse(answer=result.answer, value="not_found", sources=[], refused=False)
        if result.outcome in ("needs_clarification", "unsupported"):
            return AskResponse(answer=result.answer, value=None, sources=[], refused=False)
        docs, sources = validate_sources(result, ledger, reader)
        if result.requires_document and not docs:
            trace.outcome, trace.reason = "not_found", "citation_dropped"
            return AskResponse(answer=NOT_FOUND_TEXT["missing"], value="not_found", sources=[], refused=False)
        trace.citations = sources
        return AskResponse(answer=result.answer, value=result.value, sources=sources, refused=False)


def build_service(data_dir: str | Path, env: Mapping[str, str] | None = None) -> AskService:
    env = os.environ if env is None else env
    data = Path(data_dir)
    service = AskService(
        db=ReadOnlyDB(data / "database" / "lanesure_claims.db"),
        evidence=load_interim_store(data / "documents"),
        as_of=date.fromisoformat(env.get("ASK_AS_OF", DEFAULT_AS_OF.isoformat())),
        payout_authority=load_payout_authority(data / "documents"),
        rag_index=RagDocumentIndex.from_documents(data / "documents"),
        rag_env=env,
    )
    if service.payout_authority.problems:  # counts only: problems name document files, never claim data
        log.warning(json.dumps({"payout_gate": "unverified", "problems": len(service.payout_authority.problems)}))
    alias = env.get("ASK_MODEL_PLANNER", "off")
    config = InferenceConfig.from_env(env)
    if alias in ("glm", "minimax") and config.allow_remote and alias in config.models:
        adapter = InferenceAdapter.from_config(config, PAYLOAD_KEYS)
        service.model_planner = ModelPlanner(adapter, alias, config.timeout_s)
        service.model_mode = "fallback"
    return service


def create_app(get_service: Callable[[], AskService], *, portal_store=None):
    from fastapi import FastAPI
    from portal import mount_portal

    app = FastAPI(title="LaneSure claims desk", docs_url="/docs")

    @app.get("/healthz")
    def healthz() -> dict:
        svc = get_service()
        as_of = svc.as_of.isoformat()
        counts = svc.db.fetch_one("portal_overview_counts", as_of=as_of) or {}
        return {
            "status": "ok",
            "service": "lanesure-claims-desk",
            "as_of": as_of,
            "read_only_db": "ok" if counts.get("claims", 0) >= 0 else "error",
            "payout_gate_verified": bool(svc.payout_authority and not svc.payout_authority.problems),
            "rag_chunks_indexed": len(svc.rag_index.chunks) if svc.rag_index else 0,
            "rag_docs_excluded": len(svc.rag_index.excluded_documents) if svc.rag_index else 0,
            "uptime_s": svc.telemetry.uptime_s,
            "ask_requests_observed": svc.telemetry.total_requests,
        }

    @app.post("/ask")
    def ask(req: AskRequest) -> dict:
        svc = get_service()
        resp, trace = svc.ask_traced(req)
        svc.telemetry.record_ask(resp, trace, channel="api", http_ok=True)
        return resp.model_dump()

    mount_portal(app, get_service, portal_store=portal_store)
    return app
