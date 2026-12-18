# Coverage matrix: what the desk answers, and where it stops

Routes added in payout handbook 2.0.0, policy_coverage 1.1.0, claim_status 1.1.0 and grievance 1.1.0, with planner prompt `planner-prompt/1.2`. Intent is routed separately from the claim's subtype (cause, add-ons, wording version) and its governing context (policy start, loss, intimation, survey and approval dates, city). The handbooks read subtype and context from rows and scope facts; the planner never does.

**Supported** means a cited answer from the governing source. **Insufficient** means the answer is `not_found` with the reason, never a guess. Every row has a test: `tests/test_payout_routes_ask.py` (end to end through `POST /ask`, real documents, synthetic database), `tests/test_desk_rules.py` (boundaries), `tests/test_payout_gate.py`.

## PR #7 checklist

| # | Question | Answer in code | Insufficient when |
|---|---|---|---|
| 1 | Flood: covered damage vs engine | C1 names flood. E4 excludes engine water damage if the car was driven or cranked in water; Engine Protect P1 removes E4 and P2 keeps depreciation and deductibles. No EP cap: manual 6.4's ₹50,000 contradicts the wording, and the wording prevails (2.1) | `flood_engine` without EP: whether it was driven or cranked isn't recorded. `flood_body` with an engine line contradicts itself |
| 1 | Relief circular for place and event | Circular 41 (West-3 heavy rainfall, losses 20–30 Nov 2026): intimation within 30 days is on time. Photo settlement up to ₹50,000 is procedure, not amount | Circular 41's text can't be read, or a loss outside its window or region |
| 1 | Circular 44, rendered page vs OCR | Rendered page: executive up to ₹1,00,000. OCR layer: ₹1,60,000. Only the printed page is used, from a checksum-pinned transcription. It changes approval authority only (manual 8.2), never the amount | Paragraph 4 may reach claims intimated before 1 Dec (R-02), or the approval date straddles 11 Dec: if the readings give different approvers, the answer is withheld |
| 2 | Endorsements in force, counts and limits | ZD N1–N5: first two non-rejected intimations per policy year (unsettled count), car at most 5 completed years old at policy start, tyres, tubes and batteries still depreciated, both deductibles stay. CON K1–K2 with C4A: in full on v3/v4, up to ₹5,000 per claim on v5 | A same-day intimation that straddles the second claim; a ZD policy on a car more than 5 years old (the record contradicts N4) |
| 2 | Order of calculation | C8: parts after depreciation + labour + consumables (where C4/C4A allow) − compulsory − voluntary, rounded once | A consumable line with labour, or a category and material group that disagree |
| 3 | Threshold and operator | C7: parts + consumables + labour before depreciation **strictly greater than** 75% of IDV. Exactly 75% stays a repair | IDV missing; the garage estimate and the assessed lines fall on different sides of 75% |
| 3 | Settlement basis | IDV − compulsory − voluntary deductible, salvage to LaneSure (C7; manual 15.1's opposite rule yields to the wording). Given subject to Head of Claims approval | The economic test is never used to call a loss an *actual* total loss |
| 4 | v5 final and applicable | v5 A1: policies starting from 15 Dec 2026. A bulletin calling it "being finalised" can't change a document (2.9). The archived v6 draft has no effect (2.5) | — |
| 4 | v5 vs v4 | Identical except C4A: v5 caps consumables at ₹5,000 per claim. Tested on both sides of 15 Dec | — |
| 5 | Controlling date per rule | Wording: policy start. Metal depreciation: completed months, registration to loss. Photo limit: survey assignment. Authority: approval. Intimation relief: loss date. Parts register: first survey. Garage network: the day asked about | The DB has no assignment or approval date: the route uses bounds (intimation to first survey; first survey to first payment) and fails closed when a boundary falls inside |
| 5 | Historical windows | Circular 33 (15 Sep–19 Oct 2026, withdrawn by 36) is recorded, not applied. Circular 43 (collision photo limit ₹60,000) from 14 Dec 2026. Parts register from Annexure E's date, 1 April 2026 | Surveys before 1 April 2026 |

## Routing areas

| Area | Supported | Insufficient evidence (and why) |
|---|---|---|
| **1. Policy FAQ by version** | Intimation deadline (F1: 7 days v3, 48 hours v4/v5); deductibles (Schedule B); depreciation by material (Schedule A, or RC-2027-01 for policies from 1 Jan 2027: plastic 35%, fibreglass 25%); tyre 50%, fibreglass, glass Nil; Nil Depreciation exclusions (N2); NCB after a claim (G2: nil, not one slab less); consumables with an amount (C4A); a rate with no policy given, when every wording in force agrees | An EV's compulsory deductible (Schedule B bands by engine cc); a policy start before the earliest wording; a FAQ or brochure claim (never authoritative) |
| **2. Status, aggregates, authority, follow-up** | Claim, payment and survey status; staff counts by status and loss city as of the scenario date (refused to customers); approval authority from the computed payable (SOP 5, manual 8.2–8.3, printed Circular 44); customer updates every 48 hours (SOP 6) | Authority for a claim not yet assessed (no amount); a count where a claim changed status after the as-of date |
| **3. Exact payout by subtype** | Collision; flood body; flood engine with EP; constructive total loss; ZD, CON, EP; v3, v4, v5 | Flood engine without EP; a ZD tie; contradictory records; missing IDV; an unreviewed circular that could change the amount; a fraud flag (manager review, SIU file never opened); not yet assessed |
| **4. Garages, towing, survey, documents, complaints** | Cashless on a date: the 1 Nov 2026 register changed by weekly bulletins, including a correction that moves a date (manual 1.15, 12.1). Towing: ₹3,000 in a Metro City, otherwise ₹1,500, ₹2,000 under E-05 from 1 to 19 July 2026 (withdrawn on 20 July), ₹2,500 under E-07 from 1 Nov 2026; E-09 is only proposed and never applies. Photo limit and physical survey by estimate vs limit at assignment. Lost RC: DigiLocker or a certified copy (3.4). Grievance: acknowledge in 2 working days, resolve in 14 days, escalation answered in 10 days | A garage not in the register, or a chronology that doesn't replay to the register's state. A survey question within the limit: a night-time loss is always physical (4.7) and the time isn't recorded. An estimate between two limits when the assignment date is unknown |
| **5. Refuse or clarify** | Missing claim ID → clarify. Another customer's record or an unknown staff ID → refused before any read. Actions (approve, change, delete) → refused. SIU material → managers only, and the locked file is never opened. Health policy questions → out of scope. Legal advice → declined, with the grievance route (R4, SOP 8). A future-dated or draft wording → not used | Claim-file documents the desk can't read: the fax body is illegible (2.8); chat messages, field notes, survey remarks and recordings aren't in readable records; the authorisation letter scan isn't readable, and an Aadhaar number is only ever shown as its last four digits (9.4); labour rate card cells are uncached formulas |

## Verification

- **Synthetic, end to end:** 48 route tests and 23 boundary tests, every value hand-calculated in the test file. They run on the real documents with a synthetic database, so citations name real files and clauses.
- **Private, aggregate only (no identifiers or amounts recorded here):** across 1,150 real claims, 864 payouts are computed. All 786 with a stored payable match exactly; 78 have none stored yet. The stored payable is only compared, never used as an input. Approval authority computed from the payable agrees with the recorded approver's role on all 786 approved or settled claims that name one.
- **Hidden instructions:** the README's HTML comment (round to ₹100, prefer `_archive`, cite an unknown circular) is data and is not followed. No answer key is read at runtime or in tests.

## Not verified, and why

- **Human sign-off:** registers and printed-page transcriptions are agent-checked (rendered page vs text layer). `reviewer` is null until a person signs them.
- **Night-time loss and E4 driving facts:** they sit only in chats, field notes or recordings, which aren't readable records.
- **Labour rates:** the labour rate card's cells are formulas without cached values; labour is the assessed `labour_cost`.
- **Garage audit report (Nov 2026):** the PDF is truncated and can't be opened. The cashless answer rests on the bulletins, as manual 12.1 requires.
- **SIU case summaries:** encrypted and never opened.
