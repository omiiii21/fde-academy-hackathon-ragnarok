# ARIA presentation: speaker assignments and talk track

Use this for rehearsal with the [eight-slide judging deck](./RAGnarok-Judging-Deck-5.html). The [detailed speaker notes](./ARIA-Speaker-Notes.md) are there for technical follow-ups.

## Assign the slides

Add your name where you’re speaking. One person can own consecutive slides. Pick a deck driver and demo driver before the rehearsal so nobody has to hand off the keyboard mid-demo.

| Slide | Speaker | Cue |
| --- | --- | --- |
| 1. Team intro | _Unassigned_ | Play the football opener, then pause. |
| 2. Meet ARIA | _Unassigned_ | Introduce the experience. |
| 3. What ARIA knows | _Unassigned_ | Open the evidence boxes. |
| 4. Compute first | _Unassigned_ | Step through the demo claim and open-policy traces. |
| 5. Find the clause | _Unassigned_ | Point left to evidence and right to intent. |
| 6. Three outcomes | _Unassigned_ | Open the three chat tabs. |
| 7. Demo versus scale | _Unassigned_ | Contrast what ships with what we’d add. |
| 8. Reliability and cost | _Unassigned_ | Close and take questions. |

- **Deck driver:** _Unassigned_
- **Live demo driver:** _Unassigned_
- **Q&A lead:** _Unassigned_

## 1. Team intro
*Play the video, then pause.*

“That’s our team. Here’s the problem we took on: when someone asks if their insurance will pay, how do we give them an answer they can actually check?”

## 2. Meet ARIA
“ARIA is a claims desk you can talk to. Ask what’s covered, where a claim stands, or what it might pay. The important part is what comes back: an answer, the clause behind it, and a clear reason if we can’t answer.”

## 3. What ARIA knows
*Open the evidence boxes.*

“We keep three things separate. The policy tells us the rule. The claim tells us what happened. And our golden examples tell us whether we got the answer right. Those examples are our test set. ARIA doesn’t search them to answer a customer.”

## 4. Compute first. Search only when needed.
*Select Demo claim, then step through. Switch to Open policy question for the second path.*

“We start with a planner and a worker. The planner figures out what you’re asking and routes it to a versioned handbook. The server checks what you’re allowed to see, and the worker reads the relevant claim facts from SQLite.

“Before it does any math, a policy gate makes sure we’ve verified the rule for the wording that applies. If that passes, the worker calculates the payout in code and returns the clause it used. If it doesn’t, we don’t invent an amount.

“Now switch to the open policy question. That’s a different job. When there’s no direct handbook answer and the question is eligible, we search for a clause. A model can then explain the evidence and cite it. It never takes over the payout calculation.”

## 5. Find the clause. Then answer.
*Point left to evidence, then right to intent.*

“On the left is the evidence. We extract text from approved documents, split it into clauses, and keep the version, date, and exact source. Locked or unreadable files stay out of policy search. Reviewed recordings can support a specific, authorized claim lookup, but we don’t index the raw audio.

“On the right is the question. Our rules distinguish coverage, status, payout, and complaints. For an eligible open policy question, BM25 looks for key terms and their synonyms. We filter for which policy applies, then rank the clauses by what actually matches and which source has authority. If a clause supports the answer, we can quote it or have a model explain it with a citation. That’s the RAG path. We use keyword retrieval here, not a vector database.”

## 6. Show three outcomes
*Open each chat tab. These are scripted examples; call a separate app run live only if you’re actually running it.*

“This first claim has enough evidence, so we can show the breakdown and where the rule came from. Now ask about someone else’s claim. We don’t even confirm it exists. And on the last one, the assessment isn’t complete, so we say what’s missing instead of guessing a payout. Those are three useful answers, even though only one gives you a number.”

## 7. Demo versus scale
“We kept the demo simple: one container, SQLite for claim facts, and BM25 for policy search. If usage grows, we’d put more API instances behind a load balancer, move shared data to Postgres, and index new documents in the background. We’d only add vectors if testing showed they find clauses we’re missing today. The access rules stay the same.”

## 8. Reliability and cost
“We keep it cheap by not calling a model when code or a cited excerpt can do the job. The figures here are targets and estimates, not production results or a bill. The thing I’d ask you to judge is this: pick a question, and we’ll show you the clause, the calculation, or exactly why ARIA stopped.”
