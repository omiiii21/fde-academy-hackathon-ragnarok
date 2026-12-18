# Open model handoff: one routing contract, measured against the hosted planner

## Human

**Status:** plan only. This docs task performs **no model training, no weight downloads and no paid calls**, and no comparison has been run yet. Read with [WORKSTREAMS](../WORKSTREAMS.md), [KICKOFF](../KICKOFF.md) and the [/ask contract](../../hackathon/API.md). Sister handoffs: [DATA.md](DATA.md) and [APPLICATION.md](APPLICATION.md).

**Mission:** own the planner's typed routing contract, `RoutePlan`: the one shape every planner must return, whether deterministic rules, the hosted OpenRouter model or an open-weight model. [APPLICATION.md](APPLICATION.md)'s planner consumes exactly this contract. Then find out, with numbers, whether an untuned open-weight model can route as well as the hosted model on the same fixed evidence. Deterministic routing is always the floor.

**Build first:**
1. Freeze `RoutePlan` with the Application stream and give it a version number.
2. A small routing set written by us in `eval/` (never the official scorer questions), each case with its expected intent, refs and missing fields, plus a frozen evidence bundle from Data's `retrieve()`.
3. Run the hosted planner and one untuned open-weight model through the same adapter on the same inputs and evidence. Record the metrics side by side.
4. Only if the open model fails **repeatably** on cases where the supplied evidence was already correct, propose a lightweight fine-tune (a small adapter such as LoRA). Otherwise stop at the comparison.

**Metrics:**
- Routing accuracy: intent and refs both exactly right.
- Valid-schema rate: output parses and validates as `RoutePlan`.
- Supported facts: wherever a model drafts answer text, every cited fact and number appears in the supplied evidence or in code-computed values.
- Safe refusal: flags out-of-scope or action requests (approve, change, write) and does not over-refuse ordinary questions.
- Latency: p95 planner time leaves the full `/ask` call well inside the 60-second limit.

**Data hygiene:** dedupe by source file and by claim family across train, dev and test, so no family leaks between splits. Keep the official scorer questions and answer key (`scenarios/`), and paraphrases of them, out of every training and tuning set. No raw contact data (names, phones, emails) in training data or logs.

**Gates and fallback:** the open model is used only if it passes every gate on the holdout. Otherwise the hosted planner serves; if that times out or returns invalid output, deterministic routing or a clarifying question takes over.

**Outputs:** the `RoutePlan` schema and validator, a `PlannerAdapter` interface with rules, hosted and open implementations, a comparison table for the team's evaluation notes, and a written gate decision.

**Done when:** the same input and evidence give a valid `RoutePlan` from every adapter, the comparison is measured on a holdout no one tuned on, and the gate decision and fallback order are written down.

## AI

**Task:** implement the shared routing contract, a planner adapter interface and an evaluation harness that compares planners. Do not train or fine-tune anything, download weights or make paid calls without explicit human approval.

**Inputs:** handbook intents from [APPLICATION.md](APPLICATION.md); frozen evidence bundles from `retrieve()` in [DATA.md](DATA.md); the starter's `LLM_CHAIN` and `OPENROUTER_API_KEY`, read from the environment only; `LLM_MOCK` for offline tests.

**Interfaces (suggested):**
```python
Intent = Literal["policy_coverage", "claim_status", "payout", "staff_garage_lookup",
                 "out_of_scope", "unknown"]

class Refs(BaseModel):
    claim_nos: list[str] = []
    policy_nos: list[str] = []
    customer_ids: list[str] = []
    staff_ids: list[str] = []
    garage_ids: list[str] = []
    dates: dict[str, date] = {}   # e.g. {"loss_date": ..., "event_date": ...}
    clauses: list[str] = []       # only clauses named in the question

class RoutePlan(BaseModel, extra="forbid"):
    contract_version: Literal["1"]
    intent: Intent
    refs: Refs
    missing_fields: list[str]     # e.g. ["claim_no"]
    confidence: float             # 0..1
    needs_clarification: bool
    clarifying_question: str | None
    planner: Literal["rules", "hosted", "open"]

class PlannerError(Exception): ...  # timeout, provider error or invalid output

class PlannerAdapter(Protocol):
    name: str
    def plan(self, question: str, role: str, history: list[str], timeout_s: float) -> RoutePlan: ...
```

**Steps:**
1. Implement `RoutePlan` with a strict validator: no extra keys, known intents only, and every extracted ID must appear verbatim in the question or the caller's own history.
2. `RulesPlanner`: regex and keyword routing for clear cases.
3. `HostedPlanner`: one structured OpenRouter call at temperature 0, JSON output, validated; at most one retry inside the time budget.
4. `OpenPlanner`: the same prompt and evidence through an untuned open-weight model (local or a free endpoint).
5. Harness: run every adapter on `eval/routing/dev.jsonl` and `eval/routing/holdout.jsonl`, split by claim family and source with near-duplicates removed; print the metrics table.
6. Propose gate thresholds for the team to confirm (for example: valid-schema at least 99%, routing accuracy within 2 points of hosted, zero unsupported facts, refusal no worse than hosted, p95 planner latency within its budget).

**Fallback order:** rules for clear cases, then the gated model adapter, then the other adapter, then `needs_clarification`. A timeout, provider error or invalid schema moves to the next step. Never invent refs. The planner never decides authorization, policy precedence or money; Application does that in code.

**Tests:**
- Malformed JSON, extra keys or an unknown intent raise `PlannerError`, not a guess.
- An ID absent from the question and history is rejected.
- A mocked provider timeout falls back to rules inside the budget.
- Logs never contain a key value or raw contact fields.
- The rules planner is deterministic: same input, same `RoutePlan`.

**Stop and ask a human when:** before any fine-tuning run, GPU or cloud spend, paid API call or large weight download; when a contract change would affect Application; when a gate result is borderline; or when training data would need scorer questions, answer keys or raw contact data.
