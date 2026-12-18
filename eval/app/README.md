# Application fixtures (synthetic)

- `fixtures/synthetic_world.json`: a tiny synthetic claims database (same columns as the official one) plus synthetic evidence chunks. Source names start with `SYN-`. Every row and clause was written for testing; nothing is copied from the data room, the scorer questions or the answer key.
- `fixtures/synthetic_cases.jsonl`: 32 labelled cases, one JSON object per line, in the golden-set fields from the data-quality review plus routing labels:

```text
id, category, role, user_id, as_of, question, conversation_id,
expected_disposition       answered | refused | not_found | needs_clarification | unsupported
expected_value_or_null     exact `value` (rupees as a number, "40%", "yes", "not_found", or null)
expected_source_id_and_locator   the exact `sources` list ("<file>, <locator>" and "database: <tables>")
expected_intent, expected_topic, rationale, reviewer
```

These are **dev fixtures**: they were written with the code and `reviewer` says so. They are not the frozen, human-labelled holdout described in [docs/app/EVALUATION_PLAN.md](../../docs/app/EVALUATION_PLAN.md). Cases sharing a `conversation_id` run in file order.

Run them: `python tools/ask_harness.py` (or `python -m pytest tests/test_harness_cases.py`).
