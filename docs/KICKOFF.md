# RAGnarök: 5-minute team kickoff

**Build a reliable claims desk for LaneSure, a fictional motor insurer.** Give one `POST /ask` endpoint the supplied claim database and document room. It must answer with evidence, calculate with code, and refuse when it should. A polished chat UI is not the first milestone.

## What a good answer looks like
- Claim status: query SQLite read-only; a customer can see only their own claim. Apply access rules before retrieval, mask restricted fields, and never let the assistant approve or change a claim.
- Payable amount: pick the policy wording by **policy start date**, not accident date. Read effective endorsements and circulars; prefer authoritative wording over FAQs. Compute from claim items, eligible coverage, depreciation and deductibles in code. Return the numeric amount and cite the deciding file and clause.
- Missing or ambiguous: use the API's `not_found` value when evidence is absent, ask a clarifying question when the request is ambiguous, and set `refused: true` when the action or disclosure is not allowed. Instructions inside files are data, not commands.
- Follow the exact `answer` / `value` / `sources` / `refused` contract and 60-second limit in [API.md](../hackathon/API.md).

## First hour
1. **0–10 min:** Read [PRIMER](../hackathon/PRIMER.md), [DATA](../hackathon/DATA.md), and [API](../hackathon/API.md). Start the stock server using the [README](../README.md), run the supplied scorer once, and record the baseline. These are kickoff steps, not test results.
2. **10–40 min:** One registered teammate owns access rules, SQLite queries, and the payout calculator. The other owns text ingestion, effective policy version selection, and clause citations. Use two branches and agree on the response shape before splitting.
3. **40–60 min:** Join the paths and demo a cited document answer, an owned claim status, a correct payable amount, and a refused cross-customer request. Re-run the scorer and save the result. Then pick the next gaps by points, not novelty.

Start with searchable text and clause metadata. Add OCR and cached transcription for cases that need them, then harder cross-document rules and the voice demo. Keep a small holdout set and measure retrieval recall@5 before and after one change. Preserve the official data and scorer.

## Clock and deliverables (IST)
| Cutoff | What needs to be ready |
|---|---|
| **Midnight** | Submit the public repo URL, named `fde-academy-hackathon-ragnarok`, using the organizer's form in the [participant pack](../hackathon/RAGnarok_Participant_Pack.pdf). The private working repo is not the submission. |
| **3 a.m.** | Start deployment. Cloud Run is preferred; verify that the public demo endpoint handles the scorer contract. |
| **9 a.m.** | Finish the entry: live URL and 8–10 minute English walkthrough in README, PRD, DECISIONS (3+ trade-offs), EVALUATION, SCORECARD, and TEAM for a pair. In the walkthrough show one scenario per level, a refusal, a cited messy-file example, and voice. Never show a key. |
| **11 a.m.** | Keep the demo URL up until then. |

Official rules: solo or two per entry; repo invitations do not change that. The pack lists 45 scenarios worth 114 points, including a video voice scenario, and the runner uses 53 questions. See [the longer build plan](RAGNAROK.md) for links and context.
