# ARIA | Judge walkthrough

**Core line:** ARIA gives you a claim answer you can check. It shows the rule, uses code for the money, and stops when access or evidence is missing.

**Before presenting:** Open the deck in Chrome. Keep the app and the recorded voice demo ready. The slide-four traces are illustrations, not live logs. If you want to demonstrate a model-generated answer, rehearse the live open-policy question and confirm the answer-model trace; otherwise show the cited-excerpt path and call it that. Don’t imply the recording is a live run.

## 1. Team opener
**Do:** Play the lineup; let it finish.
**Say:** “That’s the team. Now let’s look at the real challenge: when someone asks whether insurance will pay, can we give them an answer they can verify?”

## 2. Meet ARIA
**Say:** “ARIA is an insurance claims desk. Ask what’s covered, how a claim is progressing, or what it might pay. The useful part isn’t the chat bubble. It’s seeing which rule decides the answer, without seeing anything you’re not entitled to.”

## 3. What the desk knows
**Do:** Open the evidence boxes.
**Say:** “Three things stay separate. The policy states the rule. The claim tells us what happened. Our golden examples are the answer key we test against, not material ARIA searches to find answers. For a payout, we match the facts of that claim to the wording in force.”

## 4. Compute first. Search only when needed.
**Do:** Select **Demo claim**. Press **→** one step at a time. The panel on the right names the technology. Then select **Open policy question** and advance to retrieval.
**Say:** “For this demo claim, Python rules choose the payout handbook. The worker reads the authorized claim from SQLite and applies the policy in code. For this fixture, the assessed total is ₹15,800 under version 4: ₹6,000 parts + ₹4,500 labour + ₹6,800 consumables − ₹1,500 deductible. The ₹6,800 is a line item, not the total. No answer model calculates it. An open policy question can take a different path: after access checks, we search the policy documents for a deciding clause.”


**If asked why we use each component:**

| Component | Tech | Why / how |
| --- | --- | --- |
| Question + role | Browser UI + FastAPI | Keep voice and typed input on one API. The request carries synthetic demo caller context; don’t describe it as production sign-in. |
| Caller check | Python + SQLite | Resolve who is asking and check record scope before letting a worker read claim facts. |
| Planner | Python rules | Known intents take a predictable route. GLM or MiniMax can assist routing only if configured. |
| Versioned handbook | Python modules | Keep allowed tools and policy workflow inspectable, versioned and testable without a prompt. |
| Worker | Python + read-only SQLite | Pull scoped facts and apply versioned policy arithmetic in code. |
| Policy filters | Python metadata checks | A relevant clause is not usable if it’s out of date, the wrong wording version, or outside the caller’s scope. |
| Retrieval | rank-bm25 + Snowball stemming | Expand aliases, rank terms, then rerank on subject, phrase and governing authority. No vector database. |
| Couldn’t verify | Python evidence checks | No deciding clause means no model call or guessed answer. |
| Answer synthesis | Groq GPT-OSS 20B → OpenRouter free router | Optional. Draft from eligible passages only, under a shared budget. If unavailable, try quoting the clause. |
| Cited response | Python citation validator + FastAPI | Keep only citations to evidence that was actually used, then return a structured response. |

## 5. Find the clause. Then answer.
**Point left:** “We turn approved policy PDFs and published documents into citeable clauses. We keep source, version, date and access with each clause. Selected scans rely on reviewed evidence. Locked and unreadable files stay outside policy search. Audio recordings aren’t indexed either; an authorized staff claim lookup can use facts previously verified against a specific recording.”

**Point right:** “We group questions by their job: coverage, status, payout or grievance. Rules choose a handbook. A restricted request stops, and an unclear one may get a follow-up. For an eligible open policy question, BM25 searches approved clauses, expands aliases like waterlogging to flood, and reranks by subject and authority. Then we quote the clause or let the optional model write a cited answer.”

**If asked:** The live microphone transcript is only question input. Reviewed call evidence is separate; no bulk audio transcription or general-purpose scan ingestion. RAG doesn’t require a vector database. A deciding passage is required before a model is used.

## 6. Three answer states
**Do:** Open each chat tab.
**Say:** “Here are three outcomes, not three takes on the same happy path. For the customer’s own CL-DEMO-07 fixture we show the ₹15,800 assessed total and clauses. For someone else’s claim (CL-DEMO-12) we refuse without confirming it exists. If the facts don’t support the requested figure (CL-DEMO-09), we don’t invent one. A helpful refusal or clarification is part of doing the job.”

## 7. Demo versus scale
**Say:** “The demo fits in one container: browser UI, FastAPI, SQLite and local BM25. At scale, the proposal is to put several API instances behind a load balancer, move shared data to Postgres, and index approved policy documents in the background. We’d add vector search only if testing shows it finds relevant clauses BM25 misses. The access and citation rules don’t change.”
**Don’t say:** We already run replicas, a vector database, or a live OpenTelemetry exporter. An opt-in span hook exists in code; deployed export is not verified.

## 8. Reliability and cost
**Say:** “We designed out avoidable costs: compute in code, retrieve narrowly, and use an answer model only when there’s supporting evidence and the model is enabled. The two-second p95 and 99.5% availability are targets, not measurements. The prices on this slide are published rates and an illustrative estimate, not our bill.”
**Close:** “Don’t take our word for the answer. Pick a claim or policy question, and ask us to show the clause, the math, or why ARIA stopped.”

## Judge Q&A

| They ask | Answer |
| --- | --- |
| **Where’s the RAG if there’s no ChromaDB?** | We retrieve policy text at request time and use eligible excerpts to ground a generated answer. BM25 is the retriever. If the model is off and we only quote the clause, that specific response is retrieval-only. |
| **What does “hybrid” mean here?** | Keyword scoring with synonym expansion, policy eligibility filters and evidence reranking. No embedding index or dense-vector retrieval ships in the current demo. |
| **Which models are you actually using?** | The rules planner is the default. GLM or MiniMax via OpenRouter can route otherwise unrecognized questions if explicitly configured. The repository’s default answer-model chain is Groq GPT-OSS 20B, then OpenRouter’s free router. The live deployment may override that; don’t name a live model unless the trace confirms it. |
| **What if neither model is available?** | A supported answer can fall back to quoting an approved clause. Without a deciding clause, say we couldn’t verify. No model should guess an amount or approval. |
| **How do you prevent leakage?** | The server checks role and record scope before claim tool reads; refusal doesn’t confirm the other claim exists. Policy retrieval also filters by caller scope. This is a synthetic demo, not production authentication. |
| **What about conflicting or unreadable evidence?** | Use only approved, applicable evidence. A locked or unresolved source is not proof of denial. If the remaining evidence can’t establish the answer, say so and send the person to the Claims Desk. We aren’t claiming an automated review queue is deployed. |
| **How did you evaluate it?** | In the documented local run with external models off, 43 attempted scenarios passed for **107/110 checked points**. One restricted-evidence scenario wasn’t attempted. This isn’t a live score, a generalization result, or official voice points. The four planned voice exchanges were team-reviewed on recording. |
| **Why not just add embeddings?** | Test on unseen questions and compare exact-clause recall, citation accuracy and latency. If semantic retrieval improves real misses, add it to Tier 2 without relaxing access, version or date checks. |
| **What does the model cost?** | Requests that don’t call a model have zero model fees. The slide’s paid example is about $0.41 for 1,000 calls at 2,000 input and 200 billed output tokens each, excluding retries. That’s illustrative, not usage or a bill. |
| **Can you prove it’s fast or deployed at scale?** | Not from this deck. Show a live trace only if rehearsed and distinguish a single observation from sustained p95 or uptime. Scaling and the shared telemetry exporter are proposals. |

**Repo anchors:** [PRD](https://github.com/omiiii21/fde-academy-hackathon-ragnarok/blob/main/PRD.md) · [Scorecard](https://github.com/omiiii21/fde-academy-hackathon-ragnarok/blob/main/SCORECARD.md) · [retrieval](https://github.com/omiiii21/fde-academy-hackathon-ragnarok/blob/main/app/rag_index.py) · [answer synthesis](https://github.com/omiiii21/fde-academy-hackathon-ragnarok/blob/main/app/rag_fallback.py)
