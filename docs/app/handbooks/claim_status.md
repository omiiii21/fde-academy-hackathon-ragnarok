---
handbook: claim_status
version: 1.2.0
intents: [claim_status]
roles: [customer, claims_executive, claims_manager]
budget_s: 3
---
# Handbook: claim & payment status (v1.2.0)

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
| `claim_file_document` | reviewed claim files, surveys or the current labour rate card | requested fact or `not_found` |

**Intimation:** the records hold dates, not times, so a gap is on time only if `days + 1` fits the F1 limit, late only if `days - 1` exceeds it; anything between is `not_found`. Circular 41 (heavy-rainfall losses in Pune, Kolhapur and Satara between 20 and 30 Nov 2026) treats an intimation within 30 days as on time. It is an image-only scan, read only from its checksum-pinned printed-page transcription, and corroborated by bulletin 2026-12-07 and Circular 43 paragraph 2.

**Survey:** the photo limit is the SOP 4 figure as varied by the circular in force when the survey is assigned (manual 4.2). The assignment date isn't recorded, so the limit must be the same from intimation to the first survey. An estimate above the limit needs a physical survey. A verified chat message can establish a night-time loss, which always needs a physical survey (1.16, 3.6, 4.7). Without the time of loss, a low estimate alone cannot establish photo eligibility.

**Counts:** a count is refused to customers. It is withheld if any claim in scope changed status after the as-of date.

**Scope and grants:** customers see their own claims. A signed letter can also grant status-only access to one claim under manual 9.5–9.6. The scan must name the policyholder, policy, claim and caller. The caller's registered name and mobile number must match. A claim that is someone else's or doesn't exist gets the same refusal. Executives see every claim with phone and email masked to the last four characters and no fraud flag. Managers see everything.

**As-of rule:** payments and surveys dated after the scenario date (18 December 2026) are excluded from answers, not deleted. A zero payment is reported as ₹0, never as "no payment".

**Claim files**

- [The media register](../../../app/data_pipeline/authority/media.review.json) identifies reviewed originals by SHA-256. Tesseract reads the signed letter, the corrected and initialled odometer line, and the chat image locally. The initialled odometer value comes from OCR. A changed original needs new review. The desk masks both ID and phone digits in letter answers.
- Workbook reads follow the formula cell for the requested operation and garage tier into the multiplier sheet. Only the expected ROUND formula is accepted. The superseded sheet and cached values are ignored.
- A SQLite function extracts complete observation clauses from survey remarks and stops at the first unknown clause. No raw remark or grievance narrative reaches the answer. A rejection reason is shown only if it is short plain text.
