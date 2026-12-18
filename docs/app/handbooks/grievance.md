---
handbook: grievance
version: 1.2.0
intents: [grievance]
roles: [customer, claims_executive, claims_manager]
budget_s: 3
---
# Handbook: grievances (v1.2.0)

**Answers:** the status of the caller's own grievance, and the acknowledgement, resolution and escalation timelines.

| Topic | Evidence | `value` |
|---|---|---|
| `grievance_status` | grievances row (never the free-text field) | `open`, `resolved`, ... |
| `grievance_acknowledgement` | Grievance Redressal Policy, clause R2 | period |
| `grievance_resolution` | clause R2, manual 11.2 for recorded calls | period or resolution date |
| `grievance_escalation` | clause R3 | period |
| `legal_advice` | clauses R4, R1, R2, R3 | `no legal advice`, with the grievance route and its timelines |

**Scope:** customers reach only their own grievances; a customer with several is asked which one. Staff must name a grievance ID. Grievances raised after the as-of date are ignored.

For a recorded call, the reviewed transcript excerpts are bound to the WAV checksum. Verify the spoken claim reference, weekday and date against the loss and reporting dates before adding the R2 period. A changed or unmatched recording gives `not_found`.

Court filing requests receive a refusal. **Never:** legal advice (R4: the desk doesn't advise on legal action; it shares the policy and the grievance route). Escalation actions are refused as actions.
