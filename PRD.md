# Product requirements: LaneSure Claims Desk

**Problem.** Customers and claims staff need one defensible answer across 53 benchmark questions, even when policy versions, records, and documents disagree.

| User | Scope |
|---|---|
| Customer | Own policies and claims. Claim-specific delegated access requires authorized evidence. |
| Claims executive | Operational records within permitted scope; restricted fields remain masked. |
| Claims manager | Wider authorized review access; locked evidence is still not readable. |

## What ARIA must do

| Task | Example |
|---|---|
| Coverage and wording | “Does Nil Depreciation include tyres?” |
| Claim status | “What stage is my claim at?” |
| Payout and authority | “How much is payable, and who can approve it?” |
| Grievance | “When should the claims desk acknowledge my complaint?” |
| Clarify or refuse | “What is my neighbor’s claim status?” → refuse without confirming a record exists. |

**Evidence.** Read authorized claim, policy, survey and payment facts from immutable benchmark SQLite. Retrieve exact clauses from approved, dated wordings, endorsements, circulars and manuals. Keep reviewed media checksum-bound. Do not treat retrieval misses as formal coverage exclusions.

**Targets.** Pass the 110 checked local points, disclose no cross-customer data in refusal tests, and target an answer within 3 seconds for the live demo. Measure latency separately for deterministic, excerpt and model paths; the target is not a reported result.

**Out of scope.** Production identity verification, actual claim approval or payouts, ingesting unreadable material, and automatic policy publishing. Customer-submitted questions do not become authority.

**Risks.** Wrong version, misleading OCR, unauthorized identity, and provider latency can all change the outcome. Verify source dates, require scoped records, withhold unsupported amounts and provide a cited excerpt when model synthesis is unavailable.
