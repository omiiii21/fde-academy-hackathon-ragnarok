# Evaluation

## Results and scope

| Check | Evidence |
|---|---|
| Official local checked score | [PR #21](https://github.com/omiiii21/fde-academy-hackathon-ragnarok/pull/21) reports 110/110 points across 44/44 checked scenarios. |
| Measured local improvement | [PR #15](https://github.com/omiiii21/fde-academy-hackathon-ragnarok/pull/15) reports 71/110 → 110/110 after adding scoped claim-file evidence and conditional estimates. |
| Offline regression | PR #21 reports 407 app passes, one skipped, plus 17 ARIA and 119 voice JavaScript passes. |
| Hosted scorecard | Not verified. The required official SCORECARD.md must be generated against live /ask; local results are not a substitute. |
| Live voice and remote provider latency | Not measured here. No claim of meeting a hosted latency target. |

The checked score is not a blind estimate of generalization. Voice is assessed separately.

## Retrieval

The index uses authority-ranked BM25 on approved excerpts after effective-date and role filters. Deterministic lookups handle exact claim and policy facts. Scans and reviewed transcript evidence are admitted only with validation; unreadable and locked sources stay unavailable. See [coverage matrix](docs/data/PAYOUT_COVERAGE.md) and [retrieval tests](tests/test_hybrid_rag.py).

**Missing measurement:** Top-1 and top-5 exact-clause recall, by file type and before/after retrieval change, have not been measured in this report. End-answer scorer points cannot stand in for retrieval recall. To finish this check: freeze gold source/section labels for unseen questions, log the ranked eligible source locators, then report hits divided by eligible cases for text PDF, scans, images, audio, spreadsheets and Word. Report unavailable media separately rather than counting it as indexed.

## Regression tests

```bash
python -m pip install -r app/requirements-dev.txt
python -m pytest tests -q
node --test tests/test_aria_voice_ux.mjs voice/tests/*.test.mjs
```

The [synthetic fixture](eval/app/fixtures/synthetic_cases.jsonl) contains 32 development cases described in the [evaluation plan](docs/app/EVALUATION_PLAN.md). Keep panel-style holdout questions separate from both development fixtures and knowledge sources. Score exact citation, exact payout, refusal without leakage, and p95 by execution path.
