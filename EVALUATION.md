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

### Text-PDF exact-clause sample

On code revision `6cc046f`, we hand-labelled 12 synthetic queries against their deciding source and clause. Both rankers used the same eligible corpus, customer role, explicit v5 wording and event-date scope (19 Dec 2026). The comparison uses per-clause exact matches; the denominator is 12, not all benchmark questions.

| Ranker | Recall@1 | Recall@5 |
|---|---:|---:|
| Filtered Jaccard token overlap | 9/12 (75.0%) | 11/12 (91.7%) |
| Current filtered and authority-ranked BM25 | 10/12 (83.3%) | 11/12 (91.7%) |

A paraphrase about a pre-existing dent missed the deciding clause entirely; a paid-taxi question found its clause at rank 3. These were text-PDF examples only. Scan, image, audio, spreadsheet and Word retrieval recall remain unmeasured.

Reproduce locally with `PYTHONPATH=app python eval/app/retrieval_recall.py data/documents`. This runs retrieval only, without calling a model.

### Local reproduction

A fresh local run on `c1da1c2`, with model calls disabled and the pinned bulletin copies from main, scored **97/110 checked points (40/44)**. The payable-evidence startup gate passed. The run did not reproduce the earlier team-reported 110/110; four media/record scenarios failed. Neither run is the organizer-required live scorecard.


A follow-up [local run](SCORECARD.md) with the declared image and spreadsheet dependencies installed scored **107/110 (43/44)**. All attempted cases passed; one restricted-evidence case was not attempted. No live score or voice points are claimed.

## Regression tests

```bash
python -m pip install -r app/requirements-dev.txt
python -m pytest tests -q
node --test tests/test_aria_voice_ux.mjs voice/tests/*.test.mjs
```

The [synthetic fixture](eval/app/fixtures/synthetic_cases.jsonl) contains 32 development cases described in the [evaluation plan](docs/app/EVALUATION_PLAN.md). Keep panel-style holdout questions separate from both development fixtures and knowledge sources. Score exact citation, exact payout, refusal without leakage, and p95 by execution path.
