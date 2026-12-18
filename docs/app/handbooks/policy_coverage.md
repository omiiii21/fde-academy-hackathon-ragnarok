---
handbook: policy_coverage
version: 1.0.0
intents: [policy_coverage]
roles: [customer, claims_executive, claims_manager]
budget_s: 5
---
# Handbook: policy & coverage (v1.0.0)

**Answers:** what the governing wording says on one topic, quoting and citing the one clause that decides it.

| Topic | Clause | `value` |
|---|---|---|
| `intimation_deadline` | F1 | period, such as `48 hours` |
| `settlement_time` | F5 | period |
| `physical_survey_threshold` | F3 | rupees |
| `total_loss` | C7 | percentage of IDV |
| `cashless_network`, `depreciation_rule`, `consumables`, `payout_order`, `ncb_after_claim` | F4, C3, C4, C8, G2 | null (the clause is quoted) |
| `engine_water_damage` | E4, plus add-on P1 when the policy has Engine Protect | `yes` / `no` |

**Scope:** a named claim or policy, a named wording version, or the customer's only policy. Two or more candidate policies get a clarifying question that lists only the caller's own policy numbers.

**Evidence rules:** the wording is chosen by **policy commencement date**, never by loss date or document recency. If the record's `wording_version` label disagrees with the date-selected wording, the answer fails closed. Policies older than the earliest wording on file get `not_found`; no other version is substituted. A value is read from the cited clause text by a fixed pattern. If the pattern doesn't match, the answer is `not_found`, not a guess.

**Outcomes:** answered with `"<file>, clause <id>"` (plus `database: policies` when a policy row was read); `not_found` when the clause is missing, unreadable, quarantined or conflicting; clarification when the topic or policy is unclear.

**Not in v1:** add-on rules beyond Engine Protect, endorsements, circular relaxations, FAQ or brochure claims (never authoritative).
