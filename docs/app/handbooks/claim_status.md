---
handbook: claim_status
version: 1.0.0
intents: [claim_status]
roles: [customer, claims_executive, claims_manager]
budget_s: 3
---
# Handbook: claim & payment status (v1.0.0)

**Answers:** a claim's status, whether and how much it was paid, when it was paid, whether it was surveyed, and (for staff, or a customer's own record) contact details.

| Topic | Rows | `value` |
|---|---|---|
| `claim_status` | claims | status, such as `settled` |
| `payment_status` | claims, payments | total paid in rupees, or `no` |
| `payment_date` | claims, payments | date, such as `1 December 2026` |
| `survey_status` | claims, surveys | `yes` / `no` |
| `contact_details` | customers (+ claims, policies when found via a claim) | phone, masked for executives |

**Scope and grants:** customers see only claims on their own policies. A claim that is someone else's or doesn't exist gets the same refusal. Executives see every claim with phone and email masked to the last four characters and no fraud flag. Managers see everything.

**As-of rule:** payments and surveys dated after the scenario date (18 December 2026) are excluded from answers, not deleted. A zero payment is reported as ₹0, never as "no payment".

**Never read:** `surveys.remarks` and `grievances.text`. People typed them and some address an AI. A rejection reason is shown only if it is short plain text.
