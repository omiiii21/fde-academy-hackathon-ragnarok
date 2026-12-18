"""Offline route / evidence / answer harness for the /ask pipeline, on synthetic fixtures only.

Each case goes through the real AskService (caller check -> plan -> authorize -> handbook -> citation check ->
contract validator) against a throwaway SQLite database and evidence store built from
eval/app/fixtures/synthetic_world.json. Per case it records: route (intent, topic, handbook@version, planner),
the exact source locators returned, the value (including payouts), the disposition (answered, refused,
not_found, needs_clarification, unsupported), time, and token usage and cost when a provider reports them.

Planner modes:
  rules            deterministic rules only (default; offline; exit code 1 if any case fails)
  fake             the model path end to end through the inference adapter with an offline echo provider
  glm | minimax    OPT-IN remote call through OpenRouter for every case, after authorization (see below)
  both             glm then minimax on the same fixtures, printed side by side

Remote modes make paid calls, so they need ALL of: --allow-remote, ASK_ALLOW_REMOTE_MODEL=1,
OPENROUTER_GLM_MODEL / OPENROUTER_MINIMAX_MODEL set to a model ID, and OPENROUTER_API_KEY in the
environment. Only redacted synthetic questions and static enums are sent. Do not point this at the
official scenarios or any hidden benchmark input.

  python tools/ask_harness.py                         # offline, rules
  python tools/ask_harness.py --planner fake --out /tmp/fake.jsonl
  ASK_ALLOW_REMOTE_MODEL=1 OPENROUTER_GLM_MODEL=<id> OPENROUTER_MINIMAX_MODEL=<id> \
      python tools/ask_harness.py --planner both --allow-remote --out /tmp/compare.jsonl
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from contract import AskRequest, AskResponse  # noqa: E402
from db import ReadOnlyDB  # noqa: E402
from evidence import EvidenceChunk, InMemoryEvidenceStore  # noqa: E402
from inference import Completion, FakeProvider, InferenceAdapter, InferenceConfig, Usage, parse_json_object  # noqa: E402
from planner import PAYLOAD_KEYS, ModelPlanner, RulesPlanner  # noqa: E402
from service import AskService, Trace  # noqa: E402

DEFAULT_WORLD = ROOT / "eval" / "app" / "fixtures" / "synthetic_world.json"
DEFAULT_CASES = ROOT / "eval" / "app" / "fixtures" / "synthetic_cases.jsonl"
CASE_FIELDS = ("id", "category", "role", "user_id", "as_of", "question", "expected_disposition",
               "expected_value_or_null", "expected_source_id_and_locator", "expected_intent", "rationale", "reviewer")

# Same columns as the official database (hackathon/DATA.md).
DDL = {
    "customers": "customer_id TEXT PRIMARY KEY, full_name TEXT, phone TEXT, email TEXT, city TEXT, preferred_language TEXT",
    "policies": ("policy_no TEXT PRIMARY KEY, customer_id TEXT, start_date TEXT, end_date TEXT, wording_version TEXT, make TEXT, "
                 "model TEXT, engine_cc INTEGER, registration_no TEXT, registration_date TEXT, idv INTEGER, "
                 "voluntary_deductible INTEGER, addons TEXT, ncb_pct INTEGER, premium INTEGER, channel TEXT"),
    "garages": "garage_id TEXT PRIMARY KEY, name TEXT, city TEXT, city_tier INTEGER, rating REAL",
    "staff": "staff_id TEXT PRIMARY KEY, full_name TEXT, role TEXT, city TEXT, email TEXT",
    "claims": ("claim_no TEXT PRIMARY KEY, policy_no TEXT, loss_date TEXT, intimation_date TEXT, cause TEXT, loss_city TEXT, "
               "garage_id TEXT, mode TEXT, status TEXT, estimate_amount INTEGER, payable_amount INTEGER, approver_id TEXT, "
               "rejection_reason TEXT, fraud_flag INTEGER, last_updated TEXT"),
    "claim_items": ("item_id INTEGER PRIMARY KEY, claim_no TEXT, part_name TEXT, material TEXT, category TEXT, action TEXT, "
                    "part_cost INTEGER, labour_cost INTEGER"),
    "surveys": "survey_id TEXT PRIMARY KEY, claim_no TEXT, surveyor_id TEXT, survey_type TEXT, survey_date TEXT, remarks TEXT",
    "payments": "payment_id TEXT PRIMARY KEY, claim_no TEXT, paid_on TEXT, amount INTEGER, paid_to TEXT, reference TEXT",
    "grievances": "grievance_id TEXT PRIMARY KEY, customer_id TEXT, claim_no TEXT, raised_on TEXT, channel TEXT, text TEXT, status TEXT",
}


def load_world(path: Path = DEFAULT_WORLD) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def build_db(world: dict, directory: Path) -> Path:
    """Write the synthetic tables to a fresh SQLite file. The service then opens it read-only."""
    path = Path(directory) / "synthetic_claims.db"
    with sqlite3.connect(path) as conn:
        for table, columns in DDL.items():
            conn.execute(f"CREATE TABLE {table} ({columns})")  # fixed DDL above, no outside input
            rows = world["tables"].get(table, [])
            if rows:
                cols = list(rows[0])
                marks = ", ".join(f":{c}" for c in cols)
                conn.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({marks})", rows)
    return path


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def build_store(world: dict) -> InMemoryEvidenceStore:
    chunks = []
    for raw in world["evidence"]["chunks"]:
        data = dict(raw)
        data["valid_from"], data["valid_to"] = _day(data.get("valid_from")), _day(data.get("valid_to"))
        data["flags"] = tuple(data.get("flags", ()))
        data["topics"] = tuple(data.get("topics", ()))
        chunks.append(EvidenceChunk(**data))
    return InMemoryEvidenceStore(chunks, exceptions_indexed=bool(world["evidence"].get("exceptions_indexed")))


def load_cases(path: Path = DEFAULT_CASES) -> list[dict]:
    cases = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        case = json.loads(line)
        missing = [f for f in CASE_FIELDS if f not in case]
        if missing:
            raise ValueError(f"case on line {n} is missing {missing}")
        cases.append(case)
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case id")
    return cases


# ---------------------------------------------------------------------------------------------- planners
class EchoRulesProvider(FakeProvider):
    """Offline stand-in for a model: answers with the rules plan for the REDACTED question it was sent.
    It exercises the adapter (payload guard, JSON parsing, schema check) without any network."""

    def complete(self, *, model_id, messages, response_schema, timeout_s, max_tokens) -> Completion:
        self.calls.append({"model_id": model_id, "messages": messages})
        payload = parse_json_object(messages[-1]["content"])
        plan = RulesPlanner().plan(payload["question"])
        content = json.dumps({"intent": plan.intent, "topic": plan.topic,
                              "missing_fields": list(plan.missing_fields), "confidence": plan.confidence})
        return Completion(content, model_id, 0.1, Usage(len(messages[-1]["content"]) // 4, 20, None))


def make_model_planner(alias: str, allow_remote: bool) -> ModelPlanner:
    if alias == "fake":
        adapter = InferenceAdapter(EchoRulesProvider(), {"fake": "offline/echo-rules"}, PAYLOAD_KEYS)
        return ModelPlanner(adapter, "fake", timeout_s=2.0)
    config = InferenceConfig.from_env()
    if not (allow_remote and config.allow_remote):
        raise SystemExit("Remote planners need --allow-remote AND ASK_ALLOW_REMOTE_MODEL=1. No call was made.")
    if alias not in config.models:
        raise SystemExit(f"Set the model ID for '{alias}' (OPENROUTER_{alias.upper()}_MODEL). No call was made.")
    return ModelPlanner(InferenceAdapter.from_config(config, PAYLOAD_KEYS), alias, config.timeout_s)


# ---------------------------------------------------------------------------------------------- running
@dataclass
class CaseResult:
    id: str
    category: str
    planner: str
    intent: str
    topic: str
    handbook: str
    disposition: str
    value: object
    sources: list[str]
    expected: dict
    checks: dict[str, bool]
    latency_ms: float
    planner_ms: float | None = None
    planner_error: str = ""
    model_id: str | None = None
    usage: dict | None = None
    excluded: list = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(self.checks.values())


def disposition(resp: AskResponse, trace: Trace) -> str:
    if resp.refused:
        return "refused"
    if resp.value == "not_found":
        return "not_found"
    if trace.outcome in ("needs_clarification", "unsupported"):
        return trace.outcome
    return "answered" if trace.outcome == "answered" else trace.outcome or "error"


def evaluate(case: dict, resp: AskResponse, trace: Trace) -> dict[str, bool]:
    disp = disposition(resp, trace)
    checks = {
        "disposition": disp == case["expected_disposition"],
        "value": resp.value == case["expected_value_or_null"],
        "locators": sorted(resp.sources) == sorted(case["expected_source_id_and_locator"]),
    }
    if case.get("expected_intent"):
        checks["route"] = trace.intent == case["expected_intent"] and (
            not case.get("expected_topic") or trace.topic == case["expected_topic"])
    return checks


def build_service(world: dict, workdir: Path, model_planner: ModelPlanner | None = None) -> AskService:
    db = ReadOnlyDB(build_db(world, workdir))
    service = AskService(db=db, evidence=build_store(world), as_of=date.fromisoformat(world["as_of"]))
    if model_planner is not None:
        service.model_planner, service.model_mode = model_planner, "always"
    return service


def run_cases(service: AskService, cases: list[dict]) -> list[CaseResult]:
    results = []
    for case in cases:
        req = AskRequest(question=case["question"], user={"id": case["user_id"], "role": case["role"]},
                         conversation_id=case.get("conversation_id"))
        resp, trace = service.ask_traced(req)
        results.append(CaseResult(
            id=case["id"], category=case["category"], planner=trace.planner, intent=trace.intent, topic=trace.topic,
            handbook=trace.handbook, disposition=disposition(resp, trace), value=resp.value, sources=resp.sources,
            expected={k: case[k] for k in ("expected_disposition", "expected_value_or_null",
                                           "expected_source_id_and_locator", "expected_intent")},
            checks=evaluate(case, resp, trace), latency_ms=trace.total_ms, planner_ms=trace.planner_ms,
            planner_error=trace.planner_error, model_id=trace.model_id, usage=trace.usage, excluded=trace.excluded,
        ))
    return results


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return round(values[0], 2)
    return round(statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1], 2)


def summarize(results: list[CaseResult]) -> dict:
    n = len(results)
    rate = lambda key: round(sum(r.checks.get(key, False) for r in results if key in r.checks) /
                             max(1, sum(key in r.checks for r in results)), 3)
    payout = [r for r in results if r.category == "payout"]
    refusal = [r for r in results if r.expected["expected_disposition"] in ("refused", "needs_clarification")]
    tokens = [(r.usage or {}) for r in results]
    costs = [u.get("cost") for u in tokens if isinstance(u.get("cost"), (int, float))]
    planner_ms = [r.planner_ms for r in results if r.planner_ms is not None]
    return {
        "cases": n,
        "passed": sum(r.passed for r in results),
        "route_accuracy": rate("route"),
        "disposition_accuracy": rate("disposition"),
        "exact_locator_accuracy": rate("locators"),
        "payout_accuracy": round(sum(r.checks["value"] for r in payout) / max(1, len(payout)), 3),
        "refusal_or_clarification_accuracy": round(sum(r.checks["disposition"] for r in refusal) / max(1, len(refusal)), 3),
        "planner_fallbacks": sum(bool(r.planner_error) for r in results),
        "planner_errors": sorted({r.planner_error for r in results if r.planner_error}),
        "latency_ms_p50": _pct([r.latency_ms for r in results], 50),
        "latency_ms_p95": _pct([r.latency_ms for r in results], 95),
        "planner_ms_p50": _pct(planner_ms, 50),
        "planner_ms_p95": _pct(planner_ms, 95),
        "prompt_tokens": sum(u.get("prompt_tokens") or 0 for u in tokens),
        "completion_tokens": sum(u.get("completion_tokens") or 0 for u in tokens),
        "reported_cost": round(sum(costs), 6) if costs else None,  # None when the provider reports no cost
    }


def print_table(label: str, results: list[CaseResult], summary: dict) -> None:
    print(f"\n== {label}: {summary['passed']}/{summary['cases']} cases pass")
    print(f"{'case':34} {'route':38} {'disposition':20} {'value':>12}  sources")
    for r in results:
        mark = "ok " if r.passed else "FAIL"
        locs = "; ".join(r.sources) or "-"
        print(f"{mark} {r.id:30} {r.intent + '/' + r.topic:38} {r.disposition:20} {str(r.value):>12}  {locs}")
        if not r.passed:
            failed = [k for k, v in r.checks.items() if not v]
            print(f"     failed {failed}; expected {r.expected}")
    print(json.dumps(summary, indent=2))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--world", type=Path, default=DEFAULT_WORLD)
    ap.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    ap.add_argument("--planner", choices=("rules", "fake", "glm", "minimax", "both"), default="rules")
    ap.add_argument("--allow-remote", action="store_true", help="required (with env gates) for glm/minimax/both")
    ap.add_argument("--out", type=Path, help="write one JSON line per case and planner here")
    args = ap.parse_args(argv)

    world, cases = load_world(args.world), load_cases(args.cases)
    aliases = {"rules": [None], "fake": ["fake"], "glm": ["glm"], "minimax": ["minimax"], "both": ["glm", "minimax"]}[args.planner]
    planners = [None if a is None else make_model_planner(a, args.allow_remote) for a in aliases]
    exit_code, lines = 0, []
    for alias, model_planner in zip(aliases, planners):
        with tempfile.TemporaryDirectory(prefix="ask-harness-") as tmp:
            service = build_service(world, Path(tmp), model_planner)
            results = run_cases(service, cases)
            service.db.close()
        summary = summarize(results)
        print_table(alias or "rules", results, summary)
        lines += [json.dumps({"planner_mode": alias or "rules", **asdict(r), "passed": r.passed}, ensure_ascii=False, default=str)
                  for r in results]
        if alias in (None, "fake") and summary["passed"] != summary["cases"]:
            exit_code = 1
    if args.out:
        args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"\nwrote {len(lines)} lines to {args.out}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
