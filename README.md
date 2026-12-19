# LaneSure Claims Desk (ARIA)

A synthetic motor-insurance claims assistant built for FDE Academy Hackathon RAGnarök. It answers from dated policy clauses and read-only claim records, computes eligible payouts, and refuses requests outside the caller’s scope.

| Deliverable | Status |
|---|---|
| Live assistant and API docs | Railway build configuration is included. A public service URL has not been verified in this snapshot. |
| Voice demo (D9) | [Watch the recorded voice exchanges](https://drive.google.com/file/d/1jQxZlT9FLJ8-WwigwE7qHmauFRMVNm_l/view?usp=sharing) · [Timestamps and on-screen sources](SCORECARD.md#recorded-voice-demo-d9) |
| Results and trade-offs | [Evaluation](EVALUATION.md) · [Decisions](DECISIONS.md) · [Product requirements](PRD.md) |

## Three things to try

- **Coverage:** “What does Nil Depreciation cover?” Compare exclusions and quote the governing clause.
- **Payout:** “How much will this collision claim pay?” Show the amount, its breakdown, and the specific evidence for an authorized claim.
- **Privacy:** Ask for a different customer’s claim. The assistant refuses without revealing whether the record exists.

## Architecture

```mermaid
flowchart LR
  A[Portal or /ask] --> B[Resolve caller and check scope]
  B --> C[Planner selects intent]
  C --> D[Versioned handbook and deterministic workers]
  D --> E[(Read-only claims SQLite)]
  D --> F[Approved policy evidence]
  D --> G[Answer, value, citations]
  D -->|Unresolved policy question| H[Role and date filtered BM25]
  H --> I[Optional model summary or cited excerpts]
  I --> G
```

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r app/requirements.txt
python app/app.py
```

Open `http://localhost:8000/` for the portal or `http://localhost:8000/docs` to try `POST /ask`. The deterministic and excerpt paths work without provider keys. To disable external model calls while rehearsing, set `RAG_LLM_ENABLED=0`. Keep any local keys out of Git.

The portal and benchmark identities are for **synthetic demo data only**, not production authentication. The original claims database stays read-only. Portal-created accounts, vehicles and intakes use a separate local store.

## Results and tools

The team reported **110/110 checked points (44/44 scenarios)** on the local scorer in [PR #21](https://github.com/omiiii21/fde-academy-hackathon-ragnarok/pull/21). That is not a live scorecard, independent holdout, or voice score. See [Evaluation](EVALUATION.md).

Python, FastAPI, SQLite, BM25, optional Groq/OpenRouter model fallback, browser on-device speech, Docker, Claude Code, and ChatGPT/Codex. Railway configuration is present; deployment is not claimed here.

LaneSure General Insurance is fictional. Use synthetic data only.
