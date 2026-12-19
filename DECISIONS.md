# Decision log

## 1. Use rules for access, policy selection and money
- **Context:** An answer must cite the applicable wording and calculate exact rupees while respecting role and record scope.
- **Options:** End-to-end model; model with tools; deterministic workers behind an intent planner.
- **Choice:** Versioned handbooks and deterministic access and calculations, with a swappable planner. This makes a payout reproducible and a refusal testable.
- **Cost:** New policy families need explicit validated rules.
- **Revisit:** When measured routing errors on a blind set, not expanded payout math, dominate misses.

## 2. Search approved sources before using a model
- **Context:** The corpus contains drafts, superseded policies, faulty OCR and restricted media.
- **Options:** Search everything; vector-first retrieval; metadata-filtered keyword retrieval.
- **Choice:** Gate by authority, effective date and role, then use BM25 for unresolved policy questions. When permitted, an optional model summarizes approved excerpts; the underlying cited text remains available without a model.
- **Cost:** Keyword search can miss paraphrases. A miss is not proof that policy is silent.
- **Revisit:** Measure exact-clause recall before adding hybrid embeddings or reranking.

## 3. Keep benchmark facts read-only
- **Context:** The supplied database is read-only, but the portal benefits from realistic intake.
- **Options:** Modify benchmark SQLite; no portal writes; separate portal store.
- **Choice:** Keep benchmark facts immutable. Demonstrate self-service on a separate local store and authorize its lookups.
- **Cost:** Demo sign-in is not production identity and local state needs durable storage to survive redeploys.
- **Revisit:** Before allowing any real users or records, require production authentication, verified tenancy and a migration plan.

## 4. Fail closed on unreadable or ambiguous evidence
- **Context:** A plausible answer is worse than no answer when a decisive source is uncertain.
- **Options:** Guess, use the nearest rule, or withhold and explain.
- **Choice:** Withhold the affected answer or amount, preserve exact source provenance, and distinguish insufficient evidence from denial.
- **Cost:** Some questions require a manual review.
- **Revisit:** Once a reviewer validates the missing source or official wording update.
