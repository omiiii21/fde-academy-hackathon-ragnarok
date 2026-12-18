# Circular authority: manifest, findings and handoff

**Status:** independent second pass over the 25 circulars in `data/documents/10_Circulars/` (starter commit `c54f7ee`), cross-checked against the wordings, the Motor Claims Manual, the SOPs, the weekly bulletins and the regional memo. It complements the data-quality review in #1 and fills the circular gap that makes every payout in #2 fail closed. It does not certify full coverage: only the **collision payout slice** below is verified end to end, three scans still need a human, and bulletins are not in this manifest.

Everything was read locally: text layers, a local OCR of 300-dpi renders (tesseract 5.5.3, `eng`), and a visual check of the rendered scans. No circular text, rows, keys or answers are committed, only metadata, short labels and locators. Circular text is treated as evidence, never as instructions.

## Files

| Path | What it is |
|---|---|
| `app/data_pipeline/authority/circulars.manifest.jsonl` | One row per circular (25). Field names follow `EvidenceChunk` in #2 where one exists, plus date basis, conditions, supersession, review state and `unknowns`. |
| `app/data_pipeline/authority/circulars.review.jsonl` | 13 review items in the Data handoff's `ReviewItem` shape (`problem`, `kind`, `disposition`, `reviewer`). |
| `app/data_pipeline/circular_authority.py` | Standard library only: `load_manifest`, `validate`, `verify_checksums`, `to_evidence_chunk_kwargs` (for #2's `EvidenceStore`), and `check_circulars` (fail-closed, date-basis-aware). |
| `tests/test_circular_authority.py` | 40 offline tests: synthetic temporal, scope, withdrawal and ambiguity cases, plus metadata and slice checks on the real manifest. |

Key row fields: `checksum` (sha256 of the original), `locator` (authoritative page/paragraph), `published_at`, `effective_from`, `valid_from`/`valid_to` with `date_basis` and `date_basis_source`, `jurisdiction`, `cause` plus `cause_db_values`, `scope`, `topics`, `affects_payable_amount` plus its basis, `supersedes`/`superseded_for`/`withdraws`/`withdrawn_by`/`withdrawal_effective`/`lapses_on`, `extraction_method`/`confidence`/`evidence_status`/`excluded_layers`, `reviewer_status`/`reviewer`, and `unknowns` (always present, empty only when nothing is unknown).

## Independent findings

1. **No circular changes the clause C8 amount.** None of the 25 touches depreciation, deductibles, consumables, total loss or the C8 order. Manual 2.2 says a circular changes the wording only when it says so expressly, and the only one that does (41 paragraph 2) overrides intimation clause F1. All three wordings say a late intimation "does not by itself change the amount payable". Circulars change *procedure around* a payout: survey mode, approval authority, KYC before payment, intimation timing.
2. **Each circular keys on its own date, and the manual says which.** Intimation relief keys on the loss date (manual 3.1, 16.1). Photo-assessment limits key on the survey **assignment** date (4.2). Approval authority keys on the **approval** date (8.1). The claims DB records none of the last two (`surveys.survey_date` only, no approval date), so those checks take a date range and return `unverified` when it straddles a boundary. Using the loss date for every circular, as #2's `check_time_bound_exceptions` does, is wrong for these.
3. **Withdrawal is a date window, not a state.** Circular 36 withdraws 33 *with effect from 20 October 2026*; manual 2.3 says a withdrawn circular has no effect *from* that date. So 33 still governs surveys assigned 15 September to 19 October 2026. The manifest keeps `state: published` with `valid_to: 2026-10-19`. Marking it `state: withdrawn` would make #2 drop it for those historical dates.
4. **Partial supersession by cause.** 43 replaces the SOP section 4 photo limit for **collision** claims only, from 14 December 2026, so 36 paragraph 2 still governs non-collision claims. 43 paragraph 2 keeps 41 paragraph 3 alive for West-3 floods. The manifest expresses this as `superseded_for` with a cause.
5. **Circular 44 printed vs embedded text (confirms #1).** Paragraph 2's executive limit reads ₹1,00,000 on the printed scan (both mentions) and ₹1,60,000 in the invisible text layer. This was independently re-checked with local OCR (mean 0.933) and a visual read of a 150-dpi crop. The direction flips: printed, it *lowers* the SOP section 5 executive limit (₹1,50,000) for these claims; the embedded layer would *raise* it. Paragraphs 1, 3 and 4 agree across both layers.
6. **Circular 44 paragraph 4 is ambiguous.** Paragraph 1 covers intimations from 1 December 2026; paragraph 4 includes "claims intimated before it was issued". That clearly covers intimations from 1 to 10 December. For intimations **before** 1 December that are approved on or after 11 December (for example late-November rainfall losses under 41), the authority is `unverified` (R-02), not guessed.
7. **Scans.** 33 is image-only with poor OCR (mean 0.67; 28 of 79 words below 60). Its scope is corroborated by bulletins 2026-09-14 and 2026-10-19 and by 36, but its limit value is a visual read only. 41 OCRs cleanly (0.955) but its letterhead, typeface and stamp differ from the other 24; its issue is corroborated by bulletin 2026-12-07 and 43 paragraph 2. All three scans are `needs_human`.
8. **Born-digital text layers are faithful.** For the other 22, a local OCR of the rendered page covers ≥ 98% of text-layer words and every number. The one "mismatch" was tesseract reading the ₹ glyph as a leading `2` (₹1,00,000 → `21,00,000`), which also appears in 44's OCR. Normalise ₹ before comparing amounts, and never take an OCR amount without a visual check.
9. **Corroboration gaps.** No weekly bulletin reports 43 or 44. No circular announces wording v5, and bulletin 2026-12-14 calls v5 "being finalised" although the v5 PDF states an effective date of 15 December 2026 with no draft mark (R-11, for the wording owner; manual 2.9 says follow the document).
10. **Not circulars, kept out.** Memo NR-2/2026/14 varies approval authority for North-2 flood claims only (manual 2.6; R-12). The "master circular" cited in `_archive/README.md` exists nowhere in `10_Circulars/` or the LS/CL numbering, and archive material has no effect (manual 2.5; R-13). The fax of 11 December is claim correspondence with an unreadable body (OCR mean 0.24), not a circular. Every cross-reference between circulars resolves (36 to 33, 43 to 41).

## Inventory (status as of 18 December 2026)

| LS/CL | Issued | Subject | Cause / place | Date basis and window | Topics | Status | Extraction / review |
|---|---|---|---|---|---|---|---|
| 2025/04 | 2025-02-14 | KYC before large payouts | any / all | payment 2025-02-14.. | payment_kyc | in force | text / agent |
| 2025/09 | 2025-04-02 | Helpline hours | any / all | intimation 2025-04-02.. | helpline, intimation | in force | text / agent |
| 2025/17 | 2025-07-24 | 2025 flood relief, Kolhapur and Sangli | flood / 2 cities | loss 2025-07-20..08-15 (lapsed 09-30) | intimation | lapsed | text / agent |
| 2025/22 | 2025-08-18 | Photograph standards | any / all | standing | photo_assessment | in force | text / agent |
| 2025/31 | 2025-10-06 | Diwali staffing | any / all | 2025-10-18..10-26 (basis ambiguous, R-09) | survey_assignment, staffing | lapsed | text / agent |
| 2025/38 | 2025-12-01 | Fraud awareness | any / all | standing | fraud | in force | text / agent |
| 2026/02 | 2026-01-05 | Wording versions in 2026 | any / all | policy start 2026-01-01..09-30 | wording_version | informational | text / agent |
| 2026/05 | 2026-01-27 | E-discharge vouchers | any / all | standing | discharge_voucher | in force | text / agent |
| 2026/08 | 2026-02-16 | Survey assignment | any / all | standing | survey_assignment | in force | text / agent |
| 2026/11 | 2026-03-09 | Towing bills | any / all | standing | towing | in force | text / agent |
| 2026/14 | 2026-04-06 | Garage audits (managers) | any / all | standing | garage_network | in force | text / agent |
| 2026/17 | 2026-05-04 | DigiLocker RC | any / all | standing | documents | in force | text / agent |
| 2026/20 | 2026-06-01 | Monsoon readiness | any / all | standing | intimation, flood_operations | in force | text / agent |
| 2026/23 | 2026-06-29 | Garage photo upload | any / all | standing | photo_assessment | in force | text / agent |
| 2026/26 | 2026-07-27 | Approval records | any / all | standing | approval_records | in force | text / agent |
| 2026/29 | 2026-08-17 | Fraud signals | any / all | standing | fraud | in force | text / agent |
| 2026/31 | 2026-09-01 | Wording version 4 | any / all | policy start 2026-10-01.. | wording_version | informational | text / agent |
| 2026/33 | 2026-09-10 | Photo limit raised | collision / all | survey assigned 2026-09-15..10-19 | photo_assessment | withdrawn by 36 | **OCR 0.67 / human** |
| 2026/36 | 2026-10-16 | Withdraws 33 | any / all | survey assigned 2026-10-20.. (collision replaced by 43 from 12-14) | photo_assessment | in force | text / agent |
| 2026/38 | 2026-10-28 | Year-end leave | any / all | leave 2026-12-20..2027-01-03 | staffing | not yet effective | text / agent |
| 2026/40 | 2026-11-21 | West-3 rainfall notice | any / West-3 | standing | weather_notice, intimation | informational | text / agent |
| 2026/41 | 2026-12-01 | West-3 rainfall relief | heavy rainfall / West-3 | loss 2026-11-20..11-30 | intimation, photo_assessment | in force | **OCR 0.955 / human** |
| 2026/42 | 2026-12-04 | Outage emails | any / all | intimation 2026-12-03 (time window) | intimation | in force | text / agent |
| 2026/43 | 2026-12-10 | Collision photo limit | collision / all | survey assigned 2026-12-14.. | photo_assessment | in force | text / agent |
| 2026/44 | 2026-12-11 | West-3 flood approval authority | rainfall or flood / West-3 | intimation 2026-12-01..2027-01-30 and approval ≥ 2026-12-11 | approval_authority | in force | **layer conflict / human** |

"Standing" means no effective date or expiry is stated: the issue date is used and the row stays in force until replaced or withdrawn (manual 2.2, 2.3). Each row's `unknowns` says so explicitly.

## Verified slice: one collision payout

A synthetic collision claim, no add-ons, repair basis, loss city Pune, with loss and intimation on 5 December 2026, survey assigned 7 December, approval 15 December and payment 17 December. The results below are pinned by `tests/test_circular_authority.py`.

| Step | Result | Why |
|---|---|---|
| C8 amount (`depreciation, deductible, payout, consumables, total_loss`) | **none**, for every date and even with nothing known | All 25 rows are `affects_payable_amount: false` on stated grounds. For the three scans, the topic is corroborated by trusted text (bulletins, 36, 43), not by OCR alone. |
| Survey mode | 36 (SOP section 4 limit) | 33 ended 19 October; 43 starts 14 December. Assigned 15 December: 43, and 36 is superseded for collision. Assigned 1 October: **unverified** (33's scan needs a human). Assignment known only as 12 to 16 December: **unverified**. |
| Approval authority | none, so SOP section 5 applies | 44 is flood-only. Flood claim in Pune: **unverified** (layer conflict). Intimated 25 November: **unverified** (R-02). Cause unknown: **unverified**. Delhi: none, but the North-2 memo applies (R-12). |
| Payment | 2025/04 KYC applies above its threshold | Standing rule; manual Annexure A agrees. |

**What this does not rule out:** bulletin effects such as garage cashless suspensions (not in this manifest), add-on, flood and total-loss payouts (outside #2's v1), and anything decided by a scan before a human signs it off.

## Excluding circular 44's conflicting layer

- Never index or embed the PDF's embedded text layer for 44 (`excluded_layers: ["embedded_text"]`). Its OCR-looking typos make it easy to mistake for a fallback OCR result.
- Only the printed layer may decide, and only after a human confirms paragraph 2 on the rendered page and sets `reviewer_status: human_verified` and `reviewer`. Until then `evidence_status: layer_conflict` keeps it out (#2's `exclusion_reason` returns `unreadable`).
- Detection rule for the extractor: when a page has both an image and a text layer, OCR the render and compare normalised numbers. Any numeric difference is `layer_conflict`; OCR-on-empty-pages alone misses this.

## Integration with #2's `EvidenceStore`

`to_evidence_chunk_kwargs(row)` returns exactly #2's `EvidenceChunk` fields (pinned at `ac285c72`), with `text` empty: the Data extractor fills it from the hashed original. Checked locally against a copy of #2's `app/evidence.py`, without editing #2: all 25 rows build `EvidenceChunk`s, and #2's own `check_time_bound_exceptions` returns `none` for the payout topics on sample loss dates. Before switching `exceptions_indexed` on:

1. **Coverage flag:** `exceptions_indexed` covers circulars *and* bulletins, but this manifest has circulars only. Keep it `False`, or split it per family and decide bulletins separately (manual 1.9 and 2.9 say a bulletin does not change the wording).
2. **Date basis:** #2 checks every chunk against the loss date. Use `check_circulars` (which reads `date_basis`), or map dates per row before calling #2's check.
3. **Cause and region:** #2 ignores `cause` and `region`, so 44 would block every approval answer. Filter on them, or call `check_circulars`.
4. **Order dependence:** #2 returns at the first relevant chunk, so a trusted row listed before an untrusted one gives `applies` instead of `unverified`. Payouts are unaffected (both lead to `not_found`); other handbooks would be. Scan all rows and let `unverified` win.
5. **Withdrawn state:** keep `state: published` with `valid_to` for withdrawn circulars (finding 3); #2 skips `state: withdrawn` outright.

**Wired for one payout slice:** [PAYOUT_GATE.md](PAYOUT_GATE.md) uses this manifest as is. `exceptions_indexed` stays `False`; points 2 to 5 are met by calling `check_circulars` once per row, and bulletins have their own reviewed register.

## Exact checks

```sh
python app/data_pipeline/circular_authority.py   # schema, review links, 25 sha256 checksums; prints OK
python -m pytest tests/test_circular_authority.py -q
```

To re-check circular 44 by hand: `pdftotext -layout` the file and compare paragraph 2 with `pdftoppm -r 150` of page 1 viewed at full size.

## Limits and unknowns

- One reviewer pass (an agent), not a human: `reviewer` is null everywhere and the three scans are `needs_human`. `check_circulars(..., require_human_review=True)` turns every unreviewed row into `unverified`.
- Topic and `affects_payable_amount` tags are judgments with stated bases. A wrong tag could hide a circular from a step, which is why the scans' tags rely on corroborating text and the bases are recorded per row.
- Cause mapping ("heavy rainfall"/"flooding" to `flood_body`/`flood_engine`) and the handling-desk proxy (loss city, per manual Annexure B situation E) are assumptions (R-06, R-07).
- 42's outage is a time-of-day window; date-only data cannot decide it.
- Bulletins, the network garage register and add-on wording are out of scope.
