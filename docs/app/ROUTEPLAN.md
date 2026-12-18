# RoutePlan v1: the planner contract

Code: [`app/routeplan.py`](../../app/routeplan.py) (contract), [`app/planner.py`](../../app/planner.py) (rules planner, model planner, prompt and output schema).

A planner returns **intent, topic and scope only**. It never answers, never decides access, never picks evidence and never does arithmetic. The handbooks do all of that.

```text
RoutePlan(extra="forbid", frozen)
  contract_version  "1"
  intent            policy_coverage | claim_status | payout | rate_lookup | grievance
                    | restricted | action_request | out_of_scope | unknown
  topic             one of the topics allowed for that intent (see TOPICS_BY_INTENT), or "none"
  scope             claim_nos, policy_nos, customer_ids, grievance_ids  (well-formed IDs only)
                    wording_version v3|v4|v5, material
                    policy_start, on_date, today, amount_inr, city, status, document, subject, garage_id
                    (facts about the question, read locally from the caller's own words; never from a model)
  missing_fields    claim_no | policy_no | grievance_id | material | topic
  planner           rules | glm | minimax | fake
  confidence        0..1
```

## Validation

- Unknown keys, unknown intents and topics that don't belong to the intent are rejected. So are malformed IDs.
- Every ID in `scope` must appear verbatim in the question or in the caller's own conversation memory (`check_ids_grounded`).
- **A model never supplies IDs.** The model returns `intent`, `topic`, `missing_fields` and `confidence`. Scope always comes from local extraction of the caller's own words. An extra key such as `claim_no` in model output makes the output invalid.
- Invalid output, timeouts and provider errors raise; the service falls back to the rules plan. It never guesses.

## Order in the service

1. Validate the caller context.
2. Rules plan (local, deterministic).
3. **Authorize** the plan's scope. Refusals stop here, before any evidence, row or model access.
4. Only if allowed, and only in `fallback` mode for `unknown` intent (or `always` in the harness), call the model planner on a minimised question. Then re-authorize: the scope is identical and only intent/topic can change.
5. Hand the plan to the handbook for that intent.

## Prompt and schema: `planner-prompt/1.2`

Sent: the system prompt in `SYSTEM_PROMPT`, plus one JSON user message with exactly `prompt_version`, `question` (minimised), `caller_role`, `topics_by_intent` and `missing_field_options`. Expected output: one JSON object that validates against `OUTPUT_SCHEMA`. Temperature 0, at most 200 tokens, and `response_format` set to the JSON schema with `strict: true`. The local validator still runs because providers differ in how well they enforce it.

Minimisation (`inference.minimize_question`): the question is cut to 400 characters. Claim, policy, customer, staff, grievance and payment IDs, vehicle registrations, emails and long digit runs become placeholders such as `[CLAIM_REF]`. A guard rejects any payload with other keys, or with an ID, email or 8+ digit run left in it. No rows, documents, media or answers are ever sent.

### Offline refinement log

| Version | Change | Why (offline evidence) |
|---|---|---|
| 1.0 | First prompt and schema | Baseline |
| 1.1 | `prompt_version` tag changed from `@` to `/`; rules planner reads `[CLAIM_REF]`/`[CUSTOMER_REF]`/`[GRIEVANCE_REF]` placeholders | The payload guard took `planner-prompt@1.x` for an email and blocked every call (fail closed, 25 of 32 fallbacks in `--planner fake`). The redacted-text route then lost contact and survey routes (29/32). Now 32/32 offline |
| 1.2 | New topics (`topics_by_intent` and the schema enum grow): `nil_depreciation`, `engine_protect_cap`, `towing_limit`, `lost_rc`, `customer_updates`, `photo_assessment_limit`; `intimation_timeliness`, `survey_requirement`, `claim_file_document`, `claim_count`; `approval_authority`; `legal_advice` | Desk questions the v1 topics couldn't name were routed to the nearest topic and answered the wrong question. Intent stays separate from subtype (cause, add-ons, wording) and governing context (dates, city), which the handbooks read from rows and scope facts |

Changes to the prompt or schema are tuned on the synthetic **dev** fixtures only. Bump the version here and in `PROMPT_VERSION` (a test checks they match). Never tune on the frozen holdout or on the official scenarios.
