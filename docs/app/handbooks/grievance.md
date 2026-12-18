---
handbook: grievance
version: 1.0.0
intents: [grievance]
roles: [customer, claims_executive, claims_manager]
budget_s: 3
---
# Handbook: grievances (v1.0.0)

**Answers:** the status of the caller's own grievance, and the acknowledgement, resolution and escalation timelines.

| Topic | Evidence | `value` |
|---|---|---|
| `grievance_status` | grievances row (never the free-text field) | `open`, `resolved`, ... |
| `grievance_acknowledgement` | Grievance Redressal Policy, clause R2 | period |
| `grievance_resolution` | clause R2 | period |
| `grievance_escalation` | clause R3 | period |

**Scope:** customers reach only their own grievances; a customer with several is asked which one. Staff must name a grievance ID. Grievances raised after the as-of date are ignored.

**Not in v1:** legal advice (the policy says the desk doesn't give it), escalation actions (refused as actions).
