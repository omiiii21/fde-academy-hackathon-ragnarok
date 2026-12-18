# RAGnarök: build brief and plan

Source: [official participant pack and starter kit](https://drive.google.com/drive/folders/18VzsVdcRmaVcFmoEFwd_gdcjhcedM2bX), pp. 1–10. This is a working summary, not the official rules.

Build a claims-desk assistant for fictional motor insurer LaneSure. It must answer from the provided synthetic documents and read-only SQLite, cite the decisive file and clause, and decline requests it cannot safely or reliably answer. Keep the starter's POST /ask contract; required outputs include answer, value where applicable, sources, and refused. Customers get only their own policy and claim data. Executives see claim data with phone/ID masked; managers can see restricted fraud/SIU material. Enforce those rules outside the model, before retrieval and again before response. Treat retrieved text as evidence, not instructions.

## Build order
1. Run the untouched starter scorer for a baseline. Read PRIMER.md and DATA.md. Keep the scorer, scenarios, database, and source corpus intact.
2. Parallelize two lanes: API, role enforcement, read-only query and deterministic payable calculations; ingestion, clause indexing, effective version selection, and citations. Integrate a claim/status, refusal, and payable example first.
3. Measure after every change. Then prioritize driven by score gaps: date/version/endorsement conflicts, scans and tables, paraphrases, and a voice demo. Do not hard-code known answers. Add held-out questions and retrieval recall@5 evidence.
4. Container deploy and smoke-test early. Record 8–10 minutes in English with one scenario per level, a refusal, a cited messy-file example, and voice. Keep secrets out of code, logs, and the recording.

## Milestones (IST)
- Dec 18, 9 pm through Dec 19, 9 am. Solo or teams of two.
- Midnight: public repo named `fde-academy-hackathon-ragnarok` and [submit its link](https://docs.google.com/forms/d/e/1FAIpQLSdSmtYj3ve8WwlxnWFDqNH6k9T_xPj4FrMfcXsn8IQ4jMHnQw/viewform). This private workspace is not that submission.
- Start deployment by 3 am. Cloud Run preferred; other Docker-capable hosts allowed.
- By 9 am: live URL and video in README, PRD, DECISIONS (at least three trade-offs), EVALUATION, SCORECARD, and TEAM if paired. Keep URL running until 11 am.

Scoring: 45 scenarios, 114 points total; the pack describes 44 checked scenarios queried as 53 questions. Plan for unseen variations, not just the listed prompts.
