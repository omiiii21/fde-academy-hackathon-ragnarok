# Scoped payout gate: one cited payout, end to end

**Status:** wires one narrow payout slice through the existing `POST /ask` and payout worker. It builds on the evidence rules in #1, the `/ask` slice in #2 and the circular manifest in #3. `exceptions_indexed` stays `False`: no global switch is flipped. Everything outside the slice, and anything the gate can't verify, still fails closed. Nothing is deployed and no model is called.

Code: [`app/payout_gate.py`](../../app/payout_gate.py), wired in [`app/handbooks/payout.py`](../../app/handbooks/payout.py) (handbook 1.1.0). Registers: [`app/data_pipeline/authority/`](../../app/data_pipeline/authority/).

## Order on every request

1. Caller context, rules plan, `authorize()`: unchanged, and refusals still happen before any row or document is read.
2. Payout worker: scoped claim, policy and item reads; status; the governing wording by commencement date; version label; v1 limits.
3. **Gate:** the slice criteria, the claim's own dates, the parts register, the bulletin register, then each circular on its own date basis.
4. C8 arithmetic in `money.py`; citation check; contract validator.

## What clears the gate, and why

| Criterion | Source | Otherwise |
|---|---|---|
| Cause `collision`, no add-on on the policy record | C4, C4A, add-on N1–N5, P1–P2 are not applied in v1 | unsupported |
| Wording v3 or v4, chosen by policy start date | A1, A2; manual 1.11. v5 is held back: no circular announces it and bulletin 2026-12-14 calls it "being finalised" (#3 review R-11) | unsupported |
| Status `assessed`, `approved` or `settled` | SOP 8 ("do not promise … an amount before the claim is assessed"), SOP 9 | no figure |
| No fraud flag | manual 10.2–10.4: may be with the SIU, whose file is restricted and never opened | not_found, in SOP 7's wording for non-managers |
| Policy start ≤ loss ≤ policy end, loss ≤ as-of date, intimation ≥ loss, a survey on record after intimation, no payment before the survey | C1, B6; manual 4.1 | not_found |
| Every line a replaced part (C3) whose recorded material group equals the parts register, for surveys from 1 August 2026 | Surveyor Guidelines S1 (v5, issued 1 Aug 2026), manual Annexure E and 4.3. Bulletins from March to November 2026 report spoilers recorded as plastic. | not_found |
| No circular in scope, or not ruled out, that touches the amount or rests on unreviewed evidence | #3 manifest; manual 2.2, 2.3 | not_found |
| No bulletin issued by the as-of date that might change the amount or asks for a check the gate doesn't run | bulletin register; manual 1.9, 2.9 | not_found |
| C8 result is not an exact half-rupee | C8 says "nearest rupee" but not which way a tie goes | not_found |

A trusted circular that is in scope but only changes procedure (photo-survey limit, approval authority, KYC before payment, intimation) is recorded in the trace, not applied. Under manual 2.2 a circular changes the wording only when it says so expressly, and none of the 25 does (#3 finding 1). Late intimation doesn't change the amount (F1). The documents have no tax, GST or TDS term, so none is applied. Towing is paid outside the repair amount (manual 7.2). Salvage arises only on a total loss, which v1 refers.

## Date basis per document

| Document | Keyed on |
|---|---|
| Wording (v3, v4, v5) | policy start date (A1, A2), never the loss date |
| Metal depreciation | completed months from first registration to the loss date (B5, manual 5.2) |
| Circulars | each row's own basis from #3: loss, intimation, survey assignment, approval, payment or as-of date. The DB has no assignment or approval date, so the gate passes bounds (intimation to first survey; first survey to first payment), and a straddled boundary can't be ruled out (R-08, R-03) |
| Bulletins | publication date (only items issued by the as-of date count); garage changes carry their own "from" date, which affects cashless mode, not the C8 amount (F4, manual 12.1) |
| Parts register | first survey date |

Withdrawal is a window, not a state. Circular 33 (an image-only scan that still needs a human) governs surveys assigned 15 September to 19 October 2026. A claim whose assignment falls inside, or may straddle, that window is blocked; one assigned from 20 October, after 36 withdrew 33, is not. Circulars 41 and 44 are flood-only, so a collision in the West-3 rainfall window isn't blocked by them (R-06).

## Registers

All are metadata only (no document text), pinned to the sha256 of each original, and re-hashed under `DATA_DIR` when the service starts:

- `circulars.manifest.jsonl`, `circulars.review.jsonl`: from #3, read unchanged. Its `agent_checked` rows are used as reviewed; `needs_human` rows are unreviewed.
- `bulletins.review.jsonl`: all 50 bulletins and 99 items, each classified by hand (kind, topics, whether it can change the amount, what it restates, the basis, and any data check it calls for). No item changes the amount. The two material-group corrections call for the S1 check the gate runs.
- `part_materials.json`: the 23 part names in the claims data and their material group, transcribed from Annexure E (a test re-reads the manual and compares). Every row agrees with S1.

A changed, missing or unlisted circular or bulletin, or a changed manual or guideline, makes the gate `unverified` for every claim, so a new document is never silently ignored. Re-review the registers before pointing `DATA_DIR` at a different data room.

## What was verified

- **Offline tests:** `tests/test_payout_gate.py` and `tests/test_payout_ask_integration.py`. The integration tests load `app/app.py`, the module that serves the `/ask` the voice page reaches through `voice/server.py`. They use the real documents and a synthetic claims database, with the model planner pinned off. Two synthetic payouts (v4 settled, v3 assessed) are hand-calculated in the test file and return the exact `clause C8`, `Schedule A`, `Schedule B` citations of the real wording files. Negative controls cover unauthorised callers (refused before any evidence is read), an unrelated customer (refusal identical to a missing claim), flood, add-on and not-yet-assessed claims, circular 33's window, a misrecorded spoiler, a wording-label conflict, a fraud flag, a missing wording, a half-rupee tie, and a changed bulletin or unlisted circular. With the gate removed, both payouts fail, and so does every control whose reason only the gate can give. The other controls still pass, because the old global check also fails closed.
- **Real data, privately:** #3's Pune case is a synthetic fixture. A comparable real claim (v4, collision, no add-ons, early-December loss, settled) was found read-only and hand-calculated from the v4 wording and its claim rows. It returns that value and the exact v4 citations through `/ask`. Its identifiers and amount are not in this repository. `tests/test_payout_real_private.py` re-runs it when they are supplied in the environment, and skips otherwise.
- **Aggregate sweep (read-only, executive role, no identifiers recorded):** 112 of 1,150 real claims clear the gate. All 104 with a stored payable match the computed value exactly; the other 8 are assessed claims with none stored yet. The 20 approval emails that name one of these claims state the same amount, and none of them is fraud-flagged. The rest are refused, unsupported or `not_found` for the reasons above.

## Limits

- Registers are agent-checked, not human-signed (`reviewer` is null), like #3's.
- The gate doesn't read claim correspondence (approval emails, letters, chats, field notes, faxes, recordings) at runtime. For the claims it clears, the approval emails were checked privately and agree. The helpline transcripts and the file names of the letter, chat and field note name none of those claims. The unreadable fax and the untranscribed recording could not be checked.
- Labour is the assessed `labour_cost`. It is not re-derived from the 2026 labour rate card (manual 12.2), because the DB holds no labour hours and the card's rate cells are uncached formulas.
- Add-ons, consumables, flood, total loss, v5, surveys before 1 August 2026, and claims touched by an unreviewed circular are out of scope or fail closed.
