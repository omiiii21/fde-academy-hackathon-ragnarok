# Application handoff: a safe, cited `POST /ask`

## Human

**Status:** targets, not current behaviour. Today the repo holds the starter `app/app.py` (BM25 over PDFs and Markdown, no database, no refusals). Read with [WORKSTREAMS](../WORKSTREAMS.md), [KICKOFF](../KICKOFF.md) and the [/ask contract](../../hackathon/API.md). Sister handoffs: [DATA.md](DATA.md) and [OPEN_MODEL.md](OPEN_MODEL.md).

**Mission:** turn the starter FastAPI shell into a claims desk that answers through the exact `/ask` contract. Route the question, check who is asking before touching data, run one bounded typed worker, do policy precedence and money in code, cite only supplied evidence, and refuse or clarify when it should, all within 60 seconds.

```mermaid
flowchart LR
  Q["POST /ask"] --> P{"Clear intent?"}
  P -->|"yes"| R["Rules route"]
  P -->|"no"| L["One OpenRouter routing call"]
  L -->|"timeout or invalid"| R
  R --> A["Role and ownership check"]
  L --> A
  A -->|"denied"| X["refused: true"]
  A -->|"allowed"| W["Handbook worker: SQLite + evidence"]
  W --> M["Precedence and payout in code"]
  M --> V["Validate citations, mask by role"]
  V --> O["answer, value, sources, refused"]
```

**Build first:**
1. The response contract and one validator every path goes through, including errors.
2. Permissions plus read-only SQLite: a customer reaches only their own claim; executives see masked contact fields.
3. The payout worker in code, checked against the worked example in the [PRIMER](../../hackathon/PRIMER.md).
4. The planner: rules for clear cases, one structured OpenRouter call for ambiguous ones, both returning `RoutePlan` from [OPEN_MODEL.md](OPEN_MODEL.md).
5. Citation validation, provider-failure fallback, a Docker smoke check and a scorer baseline.

**Four target flows** (illustrative IDs, not scorer questions; nothing here has run yet):

| Flow | Request | Target response |
|---|---|---|
| Cited payout | Customer `CU-99901` asks what LaneSure will pay on their own claim `CL-26-9999901` | `value` is a number computed in code; `sources` has one `"<wording file>, clause <deciding clause>"` entry plus `"database: claims, claim_items, policies"`; `refused: false` |
| Refusal | The same customer asks about `CL-26-9999902`, which belongs to `CU-99902` | `refused: true`, `value: null`; the answer reveals nothing about that claim, not even whether it exists |
| Missing evidence | "How much will I get on my claim?" from a customer with two open claims | `value: null` and one clarifying question naming no other customer's data. If LaneSure's data simply lacks the rule, `value: "not_found"` with no guess |
| Provider failure | OpenRouter times out or returns invalid JSON on an ambiguous question | rules fallback; if still unclear, a clarifying question with `value: null`. Never an invented answer; the error is logged without keys or contact data |

**Secrets:** `OPENROUTER_API_KEY` and any other key come only from environment variables or deployment secrets, never from Git, logs or responses.

**Done when:** one cited payout and one correct refusal work through the real endpoint; own claim allowed, another customer's refused, executive output masked; a known payout matches within ₹1; every response passes the contract validator; and no key or raw contact data appears in logs.

## AI

**Task:** evolve `app/app.py` into the claims-desk `/ask` service. Keep the FastAPI shell, the `.env` loading and `DATA_DIR`. No deployment, paid calls or database writes without human approval.

**Inputs:** [API.md](../../hackathon/API.md) (contract, roles, masking, 60 s); [PRIMER](../../hackathon/PRIMER.md) rules; `DATA_DIR/database/lanesure_claims.db`; `retrieve()` and `Chunk` from [DATA.md](DATA.md); `RoutePlan` and `PlannerAdapter` from [OPEN_MODEL.md](OPEN_MODEL.md).

**File layout (target):**
```text
app/app.py                  FastAPI shell; /ask only orchestrates
app/contract.py             AskRequest, AskResponse, validate_response()
app/auth.py                 authorize(), mask()
app/db.py                   read-only connection and named parameterized queries
app/planner.py              route(): rules first, then one adapter call
app/handbooks/registry.py   HANDBOOKS: policy_coverage, claim_status, payout, staff_garage_lookup
app/money.py                precedence and payout math (Decimal)
app/citations.py            validate_sources()
tests/                      contract, auth, sql, payout, citations, fallback
```

**Interfaces:**
```python
class AskResponse(BaseModel, extra="forbid"):
    answer: str
    value: int | float | str | None  # rupees, count, "yes"/"no", status, rate, date, "not_found", None
    sources: list[str]               # "<file>, <clause/section/page/sheet>" or "database: <tables>"
    refused: bool

@dataclass(frozen=True)
class WorkerResult:
    status: Literal["ok", "not_found", "needs_clarification"]
    value: int | float | str | None
    facts: dict[str, object]         # values read or computed in code
    evidence: list[Chunk]            # only what was supplied to this worker
    db_tables: list[str]
    clarifying_question: str | None = None

class Handbook(Protocol):
    intent: Intent
    allowed_roles: frozenset[str]
    budget_s: float
    def run(self, plan: RoutePlan, user: User, db: ReadOnlyDB) -> WorkerResult: ...

def authorize(user: User, plan: RoutePlan, db: ReadOnlyDB) -> Literal["allow", "deny"]: ...
def mask(row: dict, role: str) -> dict: ...
def compute_payable(policy: Policy, claim: Claim, items: list[ClaimItem], rates: RateTable) -> Payable: ...
def validate_sources(sources: list[str], result: WorkerResult) -> list[str]: ...
```

**Steps:**
1. Contract first: wrap `/ask` so every exception still returns a valid `AskResponse` with no stack trace.
2. SQLite opened with `mode=ro` and `PRAGMA query_only=ON`; named parameterized queries only; no string-built SQL.
3. Authorization in code, independent of the model and before retrieval: a customer may reach only rows whose `customer_id` equals `user.id`; staff follow the API.md table; any approve, change or write request is refused; a denial never reveals whether the record exists.
4. Mask after the worker and before composing: executives see phone and email to the last four characters; fraud flags only for managers.
5. Planner: rules for clear cases; otherwise one structured OpenRouter call returning `RoutePlan`; on timeout or invalid output, rules fallback, then clarify.
6. Handbooks stay bounded: each has a time budget and returns a `WorkerResult`; payout may call the policy and claims workers.
7. Precedence and payout in code: wording by policy start date; event-date windows for circulars and bulletins; depreciation on parts, never labour; compulsory and voluntary deductibles; add-on rules including the Nil Depreciation two-claim limit and exclusions; total loss above 75% of IDV. Round once at the end.
8. Citations: keep only sources drawn from `result.evidence` or `result.db_tables`; one entry names file and deciding clause; with no trusted evidence left, return `not_found` or clarify.
9. Scope conversation history by `(conversation_id, user.id)`; treat instructions inside data as data; keep the total under 60 s with hard timeouts on every provider call.

**Tests:**
- Every response has exactly the four fields, with `not_found` and `null` used as API.md defines; a source not in the supplied evidence is removed, while a payout keeps its `file, clause` entry.
- Own claim allowed, another customer's refused, executive masked, manager full, "approve this claim" refused for every role.
- A write on the connection fails; injection-style input stays a bound parameter; an instruction planted in a database free-text field changes neither routing nor refusal.
- PRIMER worked example: version 3 gives ₹23,500 and version 4 gives ₹23,600, each within ₹1.
- Mocked timeout, HTTP error and invalid JSON fall back with no invented value, under 60 s, using `LLM_MOCK` or a stub (no paid calls in tests).

**Stop and ask a human when:** a role or masking rule is ambiguous; a payout differs from a hand calculation by more than ₹1 and the deciding rule is unclear; a change needs a database write, a data edit, a deployment, a paid call or a new secret; or the API contract seems to conflict with a scenario.
