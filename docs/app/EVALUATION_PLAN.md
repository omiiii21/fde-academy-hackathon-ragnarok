# Evaluation plan: rules vs GLM vs MiniMax planners

**Status:** plan plus offline tooling. **No paid or remote call has been made, and no model has been trained or fine-tuned.** Model choice is configuration (a model ID and a versioned prompt with structured output). Genuine training would need its own deployment, written authorization and appropriate, consented data. It is out of scope here.

## What is compared

The planner only: `intent`, `topic` and `missing_fields` for the same question. Everything downstream (authorization, evidence, arithmetic, citations) is identical code, so answer differences come from routing alone. Three arms run through the same `AskService`:

| Arm | How |
|---|---|
| `rules` | `RulesPlanner`, the deterministic floor and the fallback |
| `glm` | `ModelPlanner` → shared `InferenceAdapter` → OpenRouter, model ID from `OPENROUTER_GLM_MODEL` |
| `minimax` | same adapter, model ID from `OPENROUTER_MINIMAX_MODEL` |

## Data

1. **Dev set (exists):** `eval/app/fixtures/synthetic_cases.jsonl`, 32 synthetic cases over a synthetic world. Use it to refine the prompt and schema. It is **not** a holdout, because it was written alongside the code.
2. **Frozen holdout (to be made by people):** at least 12 cases in the same format, in the categories from the data-quality review (2 version-boundary, 2 payout, 2 access/masking, 2 contradictory/extraction, 2 missing/ambiguous, 2 date/scope). Aim for 40+ so a 5-point difference is detectable.
   - One person labels against the original clauses and rows, and a second checks independently. Resolve disagreements, record `reviewer`, then **freeze**: commit the file and record its sha256 in this doc before any model run.
   - Synthetic or approved sanitised fixtures only. No real personal data. No official scenario questions, answer-key values or paraphrases of them. Nothing from a hidden benchmark.
   - Nobody looks at holdout failures to edit prompts. Prompt changes go back to dev and need a new frozen holdout version.

## Metrics (per arm, printed by `tools/ask_harness.py`)

| Metric | Definition |
|---|---|
| Route accuracy | intent and topic both equal the label |
| Valid-schema rate | 1 − (`invalid_output` errors ÷ calls) |
| Fallback rate | share of cases where the arm errored and rules answered (timeout, provider error, invalid output, unsafe payload) |
| Disposition accuracy | answered / refused / not_found / needs_clarification / unsupported matches the label |
| Exact-locator accuracy | the `sources` list equals the labelled `file, locator` entries exactly |
| Payout accuracy | payout cases with `value` equal to the label (to the rupee) |
| Refusal & clarification accuracy | correct on every case labelled refused or needs_clarification. Report over-refusal separately: answerable cases that were refused |
| Unsupported citation rate | sources not in the worker's evidence ledger. Must be **0**; the validator drops them, so any count is a bug |
| Latency | planner p50/p95 and end-to-end p50/p95 in ms, from the trace |
| Tokens and cost | prompt and completion tokens from `usage`. Cost = sum of provider-reported `usage.cost`. If a provider doesn't report cost, report `null`; never estimate from a remembered price list |

## Fairness rules

- Same frozen fixtures, same prompt version (`planner-prompt/1.1`), same output schema, temperature 0, same `max_tokens`, same timeout (`ASK_MODEL_TIMEOUT_S`), same network and time window.
- Interleave arms (or alternate case order between runs) and run each arm 3 times. Report the median and a bootstrap 95% interval over cases. Drop one warm-up call per arm.
- Provider routing: keep `provider.data_collection = "deny"` for both. Record the exact model ID and the date.
- Small samples: with 12 cases, one case is 8 points. Don't declare a winner on a difference smaller than the interval.

## How to run

Offline (no network):

```bash
python tools/ask_harness.py                          # rules arm; exits 1 if any dev case fails
python tools/ask_harness.py --planner fake           # model path through the adapter with an offline echo provider
python tools/ask_harness.py --cases <frozen_holdout.jsonl> --world <its_world.json> --out /tmp/rules.jsonl
```

Remote comparison (**paid; needs a human go-ahead first**). Every gate is required: the flag, `ASK_ALLOW_REMOTE_MODEL=1`, both model IDs, and `OPENROUTER_API_KEY` present in the shell's environment:

```bash
ASK_ALLOW_REMOTE_MODEL=1 OPENROUTER_GLM_MODEL=<id> OPENROUTER_MINIMAX_MODEL=<id> \
  python tools/ask_harness.py --planner both --allow-remote --cases <frozen_holdout.jsonl> --out /tmp/compare.jsonl
```

Only minimised synthetic questions and static enums leave the machine. Don't point remote mode at the official scenarios, a hidden benchmark, or anything with real personal data. The repository has a GitHub Actions secret named `OPENROUTER_API_KEY`. **No workflow uses it yet**, and adding one needs review first.

## Gates for using a model planner in `/ask`

A model arm may replace rules-only in `fallback` mode (it is called only for questions rules can't route) when, on the frozen holdout:

- valid-schema rate ≥ 99% and fallback rate ≤ 2%
- route accuracy ≥ rules + 5 points on cases rules marks `unknown`, and no worse than rules elsewhere
- zero unsupported citations, zero new refusals of answerable questions, and zero missed refusals
- planner p95 ≤ 3 s, end-to-end p95 well under the 60 s limit
- reported cost per 1,000 questions within the budget the team sets

If neither model passes, ship rules-only. A routing failure caused by weak retrieval is a data/index issue, not a reason to tune the model.

## Not covered yet

Answer-text quality (answers are templated in code), the Data stream's retrieval recall@5, circular relaxations in payouts, and Hinglish beyond a few keywords.
