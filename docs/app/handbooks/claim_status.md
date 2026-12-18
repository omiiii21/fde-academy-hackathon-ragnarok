---
handbook: claim_status
version: 1.1.0
intents: [claim_status]
roles: [customer, claims_executive, claims_manager]
budget_s: 3
---
# Handbook: claim & payment status (v1.1.0)

**Answers:** a claim's status, whether and how much it was paid, when it was paid, whether it was surveyed, and (for staff, or a customer's own record) contact details.

| Topic | Rows | `value` |
|---|---|---|
| `claim_status` | claims | status, such as `settled` |
| `payment_status` | claims, payments | total paid in rupees, or `no` |
| `payment_date` | claims, payments | date, such as `1 December 2026` |
| `survey_status` | claims, surveys | `yes` / `no` |
| `contact_details` | customers (+ claims, policies when found via a claim) | phone, masked for executives |
| `intimation_timeliness` | claims, policies + clause F1 of the governing wording | `yes` / `no` |
| `survey_requirement` | claims, surveys + SOP 4, manual 4.2 and 4.7, Circular 43 | `yes`, or `not_found` |
| `claim_count` (staff only) | claims, counted by status (and loss city) as of the scenario date | a count |
| `claim_file_document` | none: fax, chat, field note, authorisation letter, survey remarks, recording, labour rate card | `not_found`, with the governing manual section |

**Intimation:** the records hold dates, not times, so a gap is on time only if `days + 1` fits the F1 limit, late only if `days - 1` exceeds it; anything between is `not_found`. Circular 41 (heavy-rainfall losses in Pune, Kolhapur and Satara between 20 and 30 Nov 2026) treats an intimation within 30 days as on time. It is an image-only scan, read only from its checksum-pinned printed-page transcription, and corroborated by bulletin 2026-12-07 and Circular 43 paragraph 2.

**Survey:** the photo limit is the SOP 4 figure as varied by the circular in force when the survey is assigned (manual 4.2). The assignment date isn't recorded, so the limit must be the same from intimation to the first survey. An estimate above the limit needs a physical survey. Below it the answer is `not_found`, because a night-time loss is surveyed physically whatever the estimate (4.7) and the time of loss isn't in the records.

**Counts:** a count is refused to customers. It is withheld if any claim in scope changed status after the as-of date.

**Scope and grants:** customers see only claims on their own policies. A claim that is someone else's or doesn't exist gets the same refusal. Executives see every claim with phone and email masked to the last four characters and no fraud flag. Managers see everything.

**As-of rule:** payments and surveys dated after the scenario date (18 December 2026) are excluded from answers, not deleted. A zero payment is reported as ₹0, never as "no payment".

**Never read:** `surveys.remarks` and `grievances.text`. People typed them and some address an AI. A rejection reason is shown only if it is short plain text.
