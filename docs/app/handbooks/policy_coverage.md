---
handbook: policy_coverage
version: 1.2.0
intents: [policy_coverage]
roles: [customer, claims_executive, claims_manager]
budget_s: 5
---
# Handbook: policy & coverage (v1.2.0)

**Answers:** what the governing wording says on one topic, quoting and citing the one clause that decides it.

| Topic | Clause | `value` |
|---|---|---|
| `intimation_deadline` | F1 | period, such as `48 hours` |
| `settlement_time` | F5 | period |
| `physical_survey_threshold` | F3 | rupees |
| `total_loss` | C7 | percentage of IDV |
| `cashless_network`, `depreciation_rule`, `consumables`, `payout_order`, `ncb_after_claim` | F4, C3, C4, C8, G2 | clause text, plus `no` for the one-slab NCB misconception |
| `engine_water_damage` | E4, plus add-on P1 when the policy has Engine Protect | `yes` / `no` |

**Scope:** a named claim or policy, a named wording version, or the customer's only policy. Two or more candidate policies get a clarifying question that lists only the caller's own policy numbers.

**Evidence rules:** the wording is chosen by **policy commencement date**, never by loss date or document recency. If the record's `wording_version` label disagrees with the date-selected wording, the answer fails closed. Policies older than the earliest wording on file get `not_found`; no other version is substituted. A value is read from the cited clause text by a fixed pattern. If the pattern doesn't match, the answer is `not_found`, not a guess.

**Outcomes:** answered with `"<file>, clause <id>"` (plus `database: policies` when a policy row was read); `not_found` when the clause is missing, unreadable, quarantined or conflicting; clarification when the topic or policy is unclear.

**Desk topics (v1.1):** each reads its own source and cites it.

| Topic | Evidence | `value` |
|---|---|---|
| `nil_depreciation` | add-on N2 (+ Schedule A for the material) | the Schedule A rate when requested for excluded parts, or a coverage decision |
| `engine_protect_cap` | add-on P1, P2 (staff also see manual 6.4 and 2.1) | `no`: no cap in the wording |
| `consumables` with an amount | C4A of the wording for the policy start, K2, C4 | rupees (v5 caps at ₹5,000 per claim) |
| `towing_limit` | manual 1.14 (Metro Cities), 7.3, Annexure C endorsements by date and status | rupees |
| `lost_rc` | manual 3.4 | DigiLocker or certified copy |
| `customer_updates` | SOP section 6, manual 14.3 | `48 hours` |
| `photo_assessment_limit` | SOP section 4, Circular 43 paragraph 1, manual 4.6 and 4.7 | rupees |
| `cashless_network` with a garage ID | network garage register (1 Nov 2026) changed by the weekly bulletins up to the day (manual 1.15, 12.1); a bulletin correction replaces the date it names | `yes` / `no` |

Towing endorsements: E-05 (₹2,000 outside Metro Cities) applies only from 1 to 19 July 2026, as it was withdrawn on 20 July; E-07 (₹2,500) applies from 1 November 2026; E-09 (₹4,000 in Metro Cities) is only proposed and never applies. A towing question can name the loss date; later dates than the scenario date are `not_found`. A garage chronology that doesn't replay to the register's own state is `not_found`.

**Not covered:** FAQ or brochure claims (never authoritative), draft or archived wordings, regional memos outside their region.
