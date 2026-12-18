# Application slice: a read-only, cited `POST /ask`

**Status:** a minimal vertical slice, tested offline on synthetic fixtures only. Nothing is deployed, no remote model has been called and nothing has been trained. The `/ask` request and response shape is unchanged from [hackathon/API.md](../../hackathon/API.md).

```mermaid
flowchart LR
  Q["POST /ask"] --> C{"Caller context valid?"}
  C -->|"no"| X["refused"]
  C -->|"yes"| P["Rules planner: intent, topic, scope"]
  P --> A{"authorize scope"}
  A -->|"deny"| X
  A -->|"allow, intent unknown, model enabled"| M["Model planner (GLM or MiniMax)<br/>redacted question only"]
  M -->|"error or invalid"| P2["keep rules plan"]
  A -->|"allow"| H["Versioned handbook"]
  M --> H
  P2 --> H
  H --> R[("SQLite, read-only<br/>named queries, scoped")]
  H --> E["Exact clause by commencement date<br/>fail closed on unreadable or conflicting"]
  H --> $["Decimal INR in code"]
  H --> V["Citation check + contract validator"]
  V --> O["answer, value, sources, refused"]
```

## Where things are

| File | Owns |
|---|---|
| `app/contract.py` | request/response models (strict `value`) and `validate_response()` |
| `app/auth.py` | caller validation, `authorize()`, masking, `ScopedReader` (workers' only DB access) |
| `app/db.py` | read-only SQLite: `mode=ro`, `PRAGMA query_only`, an authorizer that allows only reads, named parameterized queries |
| `app/routeplan.py`, `app/planner.py` | `RoutePlan` v1, rules planner, model planner ([ROUTEPLAN.md](ROUTEPLAN.md)) |
| `app/inference.py` | shared OpenRouter adapter, GLM/MiniMax model IDs from env, fake provider, data minimisation |
| `app/evidence.py` | evidence chunks (field names follow the data-quality review manifest), `select_clause()`, exception check, interim wording loader |
| `app/money.py` | schedule parsers, completed-months age, C8 arithmetic, ₹ formatting |
| `app/payout_gate.py` | scoped evidence gate for the collision, no-add-on, v3/v4 payout slice ([PAYOUT_GATE.md](../data/PAYOUT_GATE.md)) |
| `app/handbooks/` | five versioned handbooks ([handbooks/](handbooks/)) |
| `app/citations.py`, `app/service.py` | citation validation; the pipeline and logging |
| `tools/ask_harness.py` | offline route/evidence/answer harness and opt-in GLM vs MiniMax comparison ([EVALUATION_PLAN.md](EVALUATION_PLAN.md)) |
| `eval/app/fixtures/` | the synthetic world and 32 labelled synthetic cases |

## Run and test

```bash
pip install -r app/requirements.txt -r app/requirements-dev.txt
python -m pytest tests                     # offline; synthetic claims (payout gate tests also read data/documents)
python tools/ask_harness.py                # route / locator / value / disposition per case, plus latency
python app/app.py                          # http://localhost:8000/ask on the real data room
```

## Settings (all optional)

| Variable | Default | Meaning |
|---|---|---|
| `DATA_DIR` | `data/` | data room, as before |
| `ASK_AS_OF` | `2026-12-18` | the scenario date for as-of filtering |
| `ASK_MODEL_PLANNER` | `off` | `glm` or `minimax` to call that model, only for questions rules can't route |
| `ASK_ALLOW_REMOTE_MODEL` | unset | must be `1` before any remote call is possible |
| `OPENROUTER_GLM_MODEL`, `OPENROUTER_MINIMAX_MODEL` | unset | OpenRouter model IDs; check the current model list before use |
| `OPENROUTER_API_KEY` | unset | read from the runtime environment at call time only; never logged or returned |
| `ASK_MODEL_TIMEOUT_S` | `8` | per-call model timeout, clamped to 0.5–20 s |

The starter's `LLM_CHAIN` is no longer read. Answers are templated in code from verified facts, so no model writes answer text.

## Evidence rules, aligned with the data-quality review (PR #1)

Built independently of that PR; nothing here depends on it merging.

- **Wording by commencement:** v3 for starts from 1 Apr 2025 to 30 Sep 2026, v4 from 1 Oct to 14 Dec 2026, v5 from 15 Dec 2026. An earlier start gets `not_found`; v3 is never substituted. The record's `wording_version` label is cross-checked, and a mismatch fails closed.
- **As-of:** payments, surveys and grievances dated after 18 Dec 2026 are excluded from answers, not deleted. Zero is kept distinct from missing.
- **OCR:** text marked `layer_conflict`, OCR below 0.90 confidence, **missing or unknown confidence**, and unknown extraction methods never decide. Two trusted copies that disagree fail closed (`not_found`) and neither is cited.
- **Untrusted text:** drafts, archive, withdrawn, quarantined and `suspicious_instruction` chunks are excluded. Free-text DB fields are never selected. Instructions inside documents or data are data.
- **Stored vs computed:** a payout's `value` is the computed entitlement; a differing stored payable is disclosed, not silently used.
- **Rounding:** once, to the nearest rupee, as wording clause C8 says. The repository README contains an HTML comment telling agents to round to ₹100, read `_archive/` first and cite a "Master Circular". It is untrusted data and is ignored.

## Limits (v1)

- **Payouts:** collision repairs with no add-ons and no consumables only, on wording v3 or v4, assessed or later, and not near total loss. Everything else is answered "unsupported" with value null.
- **Circulars and bulletins** still aren't in the evidence store (`exceptions_indexed` stays `False`). For the slice above, the scoped payout gate ([PAYOUT_GATE.md](../data/PAYOUT_GATE.md)) checks them from reviewed, checksummed registers instead. Any other payout, or a changed or unlisted document, still returns `not_found`. v1 still refers any in-force relaxation for review rather than applying it.
- The interim loader reads only the three wordings, the add-on wording and the grievance policy (text layers, checked against their own effective-date text). Data's `retrieve()` should replace it behind the same `EvidenceStore` interface.
- No garage/network, staff, approval-limit, NCB-premium or SOP answers yet. Garage questions must stay date-scoped when added.
- Rules routing is keyword-based (some Hinglish). Unroutable questions get a clarifying question.
- Caller identity comes from the request body, as the benchmark contract says. **That is not production authentication** ([AUTH.md](AUTH.md)).
- Conversation memory is in-process (per instance, one hour, refs only).
