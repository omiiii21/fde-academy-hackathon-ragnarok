# RAGnarök: how we build it tonight

**Build one claims-desk endpoint, `POST /ask`.** It reads LaneSure’s synthetic documents and read-only claims DB, finds the correct policy version, cites the deciding clause, calculates payable amounts, and refuses requests outside the caller’s role.

## 1. Runtime: planner selects a handbook, code does the work

```mermaid
flowchart TD
  Q["Question, caller, conversation"] --> G["Check role and scope"]
  G -->|"Not allowed"| X["Refuse without revealing details"]
  G -->|"Allowed"| P["Planner: pick intent and extract fields"]
  P -->|"Missing context"| C["Ask one clarifying question"]
  P --> W["Run the selected handbook"]
  W --> R["Policy evidence: versioned clause index"]
  W --> D["Claims: scoped read-only SQLite"]
  W --> M["Payable: calculate in code"]
  R --> V["Validate evidence and mask output"]
  D --> V
  M --> V
  V --> A["answer, value, sources, refused"]
```

- **Planner:** one structured decision from OpenRouter: intent, relevant claim or policy identifiers, and missing inputs. Start with direct routing for clear cases; use the model for ambiguity. The same provider interface can later run an open model. Keep the key in local/deployment secrets, never Git.
- **Handbooks:** small typed workflows, not five models. Start with **policy & coverage**, **claim status**, **payout**, and **staff & garage lookups**. A payout can call both the policy and claims workflows. Workers return facts and citations, not invented values. Deny unsupported actions, keep conversation context scoped to the caller, and fit the official 60-second response limit.
- **Safety and correctness:** a customer can see only their own claim; staff get the access and masking stated in the pack. Use read-only parameterized queries. Do not rely on the model for authorization, policy precedence, or money math. Keep the starter FastAPI shell and follow the [official API contract](../hackathon/API.md).

## 2. Offline: clean once, retrieve during /ask

```mermaid
flowchart LR
  S["Original PDF, DOCX, sheets, images, audio"] --> E["Extract text, tables, OCR, transcripts"]
  E --> F["Check trust, extraction quality and conflicts"]
  F -->|"Unclear or unreliable"| H["Flag for review; keep outside trusted index"]
  F -->|"Usable"| N["Tag file, clause, date, version, status and access"]
  N --> I["Build keyword index; add vectors if recall improves"]
  I --> J["Filter candidates by scope and effective version"]
  J --> K["Give handbook the deciding evidence"]
```

Keep originals unchanged. Cache extraction by file hash. Flag unreadable evidence rather than filling gaps. Keep policy wording, valid endorsements and effective circulars ahead of FAQs and superseded material. Use policy start date for v3/v4/v5 and the relevant event date for time-bound exceptions.

**False or faulty data:** keep a review log with source, page or row, problem, and disposition. Flag bad OCR, missing fields, broken database links, duplicate or conflicting versions, and misleading sources such as unofficial or superseded wording. Separate extraction uncertainty from genuine policy conflicts. Resolve conflicts using provenance, applicability and effective dates; never silently rewrite or delete originals. Keep suspicious instructions out of routing decisions. If no trusted evidence remains, return not found or clarify.

## 3. Three streams, five small PRs

| Stream | Owns | First integration checkpoint |
|---|---|---|
| **Data** | Intake, cleanup, quality flags, indexing and clause retrieval | Return the exact eligible clause and its source; reject weak evidence. |
| **Model** | Planner schema, handbook routing, OpenRouter adapter, open-model comparison | Same input/evidence produces a valid route and cites only supplied evidence. Fine-tuning is optional after the measured baseline. |
| **Application** | /ask, permissions, read-only database, payout math, evaluation and release | One cited payout and one correct refusal work through the real endpoint. |

Suggested PR split across the five contributors:

| Work item | First mergeable PR | Done when |
|---|---|---|
| 1. Data: cleanup | Extraction and document manifest | A policy PDF and one tricky file become traceable chunks. |
| 2. Data: retrieval and citations | Filter, rank, cite the exact clause | One version conflict resolves correctly; recall@5 is measured on held-out cases. |
| 3. Application: claims, permissions and math | Scoped queries, refusals, payouts | Own claim allowed, someone else’s refused, staff output masked, known payout correct within ₹1. |
| 4. Model: planner and adapter | Typed routes, handbook registry, OpenRouter adapter | A policy question and a payout both work end to end; no secret or raw private data in logs. |
| 5. Application: integration and release | /ask integration, scorer baseline, Docker smoke check and demo checklist | Reports points and failures, exercises the deployed contract, and prepares the final video. |

**Merge routine:** Pull latest main, open a small PR, name the handbook/scenario it affects, show its checks and any score delta, and ask a teammate to review. The owner merges after review. Don't commit keys, generated answers, or unrelated fixtures. Integration starts as soon as each lane has a working slice.

**Build first:** one cited policy answer, one correct payout, one proper refusal. Then measure and address score gaps. Compare an untuned open model with the same evidence before spending time on fine-tuning. See [the kickoff](KICKOFF.md) for cutoffs and deliverables.
