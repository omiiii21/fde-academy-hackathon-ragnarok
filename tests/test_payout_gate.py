"""The scoped payout gate: registers verified against the data room, slice criteria, circular and bulletin scope,
and fail-closed handling of anything changed, missing, unlisted, unreviewed or conflicting.

Claim facts here are synthetic. The registers and the documents they pin are the real ones in data/documents,
read only (hashed, and the manual parsed once to check the parts register). No database, model or network.
"""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from data_pipeline.circular_authority import AUTHORITY_DIR, load_manifest
from payout_gate import (
    BULLETIN_REGISTER, MATERIAL_REGISTER, ClaimFacts, load_payout_authority, validate_bulletins,
)

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "data" / "documents"
D = date

ITEMS = (
    {"part_name": "Front bumper", "material": "plastic", "category": "body", "action": "replace"},
    {"part_name": "Fender", "material": "metal", "category": "body", "action": "replace"},
    {"part_name": "Rear spoiler", "material": "fibreglass", "category": "body", "action": "replace"},
)
# Synthetic: a v4 collision in Pune, loss and intimation 5 Dec 2026, surveyed 6 Dec, paid 12 Dec.
CLEAN = ClaimFacts(
    cause="collision", loss_city="Pune", status="settled", addons="", wording_version="v4",
    policy_start=D(2026, 10, 20), policy_end=D(2027, 10, 19), loss_date=D(2026, 12, 5),
    intimation_date=D(2026, 12, 5), survey_dates=(D(2026, 12, 6),), payment_dates=(D(2026, 12, 12),),
    items=ITEMS, as_of=D(2026, 12, 18), fraud_flag=False,
)


@pytest.fixture(scope="module")
def authority():
    return load_payout_authority(DOCS)


def mirror(tmp_path: Path, skip: set[str] = frozenset()) -> Path:
    """A documents folder of per-file symlinks to the real originals, so one file can be changed or dropped."""
    out = tmp_path / "documents"
    for src in DOCS.rglob("*"):
        rel = src.relative_to(DOCS)
        if src.is_file() and str(rel) not in skip:
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            (out / rel).symlink_to(src)
    return out


# ------------------------------------------------------------------------------------------------ registers
def test_real_registers_verify_against_the_data_room(authority):
    assert authority.problems == ()
    assert len(authority.circulars) == 25 and len(authority.bulletins) == 50


def test_bulletin_register_covers_every_item_and_carries_no_text():
    rows = [json.loads(line) for line in BULLETIN_REGISTER.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert validate_bulletins(rows) == []
    for row in rows:
        lines = (DOCS / row["relpath"]).read_text(encoding="utf-8").splitlines()
        assert len(row["items"]) == sum(1 for ln in lines if ln.startswith("- "))
        assert row["published_at"] in row["source_id"]
    items = [item for row in rows for item in row["items"]]
    assert all(item["affects_payable_amount"] is False for item in items)
    assert {i["data_check"] for i in items} == {None, "material_group_per_S1"}


def test_parts_register_matches_the_manual_annexure_e():
    from pypdf import PdfReader

    register = json.loads(MATERIAL_REGISTER.read_text(encoding="utf-8"))
    text = "\n".join(p.extract_text() or "" for p in PdfReader(DOCS / "16_Motor_Claims_Manual_2026.pdf").pages)
    start = text.index("Part Material group (Surveyor Guidelines)")
    table = text[start:text.index("Annexure C: Register of endorsements", start)]
    parsed = {}
    for line in table.splitlines():
        m = re.fullmatch(r"(.+) (Plastic|Metal|Fibreglass|Glass|Tyre|Battery|Rubber|Consumable)", line.strip())
        if m and not line.startswith("Part "):
            parsed[m.group(1)] = m.group(2).lower()
    assert parsed == register["groups"]


def test_registers_hold_no_record_identifiers_and_production_code_names_no_claim():
    ids = re.compile(r"\b(?:CL-\d{2}-\d{7}|CU-\d{4,8}|LS-PC-\d{2}-\d{6}|SV-\d{2}-\d{7}|PY-\d+)\b")
    files = [BULLETIN_REGISTER, MATERIAL_REGISTER, *sorted((ROOT / "app").rglob("*.py"))]
    assert [f.name for f in files if ids.search(f.read_text(encoding="utf-8"))] == []


# ------------------------------------------------------------------------------------------------ slice
def test_clean_collision_clears_and_records_procedural_circulars(authority):
    result = authority.check(CLEAN)
    assert result.status == "clear"
    assert "LS/CL/2026/36" in result.procedural   # survey assigned 5-6 Dec: before 43 takes over on 14 Dec
    assert not {"LS/CL/2026/33", "LS/CL/2026/41", "LS/CL/2026/43", "LS/CL/2026/44"} & set(result.procedural)


@pytest.mark.parametrize("change,status,code", [
    ({"cause": "theft"}, "outside_slice", "cause"),               # not a peril in clause C1
    ({"addons": "ZD,XX"}, "outside_slice", "addons"),             # unknown add-on code
    ({"addons": "ZD,ZD"}, "outside_slice", "addons"),             # a code listed twice: the record is malformed
    ({"wording_version": "v6"}, "outside_slice", "wording_version"),  # the archived draft is never a wording
    ({"status": "surveyed"}, "not_assessed", "status"),
    ({"status": "referred"}, "not_assessed", "status"),
    ({"fraud_flag": True}, "unverified", "under_manager_review"),
    ({"fraud_flag": None}, "unverified", "fraud_flag_unknown"),
    ({"loss_date": D(2026, 10, 19)}, "conflict", "loss_outside_policy_period"),
    ({"policy_end": None}, "unverified", "policy_end_missing"),
    ({"intimation_date": D(2026, 12, 4)}, "conflict", "intimation_before_loss"),
    ({"survey_dates": ()}, "unverified", "no_survey_on_record"),
    ({"survey_dates": (D(2026, 12, 4),)}, "conflict", "survey_before_intimation"),
    ({"payment_dates": (D(2026, 12, 5),)}, "conflict", "payment_before_survey"),
    ({"items": ()}, "unverified", "no_assessed_items"),
])
def test_slice_and_record_checks_fail_closed(authority, change, status, code):
    result = authority.check(replace(CLEAN, **change))
    assert (result.status, result.code) == (status, code)


@pytest.mark.parametrize("change", [
    {"wording_version": "v5"},                         # issued wording from 15 Dec 2026 (manual 1.30, 2.5, 2.9)
    {"addons": "ZD"}, {"addons": "CON,EP,ZD"},         # add-on wording LS-PC-AO 2: the handbook applies N, K, P
    {"cause": "flood_body"}, {"cause": "flood_engine"},  # C1 flood; E4 / Engine Protect is decided by the handbook
])
def test_gate_2_covers_v5_addons_and_flood(authority, change):
    assert authority.check(replace(CLEAN, **change)).status == "clear"


def test_loss_after_the_as_of_date_is_a_conflict(authority):
    late = replace(CLEAN, loss_date=D(2026, 12, 20), intimation_date=D(2026, 12, 20), survey_dates=(D(2026, 12, 20),),
                   payment_dates=(), as_of=D(2026, 12, 18))
    assert authority.check(late).code == "loss_after_as_of"


@pytest.mark.parametrize("item,status,code", [
    ({"part_name": "Rear spoiler", "material": "plastic"}, "conflict", "material_group_mismatch"),   # the bulletins' error
    ({"part_name": "Roof rack", "material": "metal"}, "unverified", "part_not_in_register"),
    ({"part_name": "Engine oil and coolant", "material": "consumable", "category": "consumable"}, "clear", "clear"),
    ({"part_name": "Engine oil and coolant", "material": "consumable", "category": "body"}, "conflict",
     "material_group_mismatch"),                                                                   # B8 line half-recorded
    ({"part_name": "Fender", "material": "metal", "category": "consumable"}, "conflict", "material_group_mismatch"),
    ({"part_name": "Fender", "material": "metal", "action": "repair"}, "outside_slice", "item_action"),
])
def test_every_line_is_checked_against_the_parts_register(authority, item, status, code):
    line = {"category": "body", "action": "replace", **item}
    result = authority.check(replace(CLEAN, items=(*ITEMS, line)))
    assert (result.status, result.code) == (status, code)


def test_parts_register_runs_from_the_manual_annexure_e_date(authority):
    """Annexure E of the manual (effective 1 April 2026, not amended by any endorsement) restates S1 row for row, so
    a July 2026 survey is checked against it; a survey before 1 April 2026 still fails closed."""
    def early(day):
        return replace(CLEAN, policy_start=D(2025, 5, 1), policy_end=D(2026, 4, 30), wording_version="v3",
                       loss_date=day, intimation_date=day, survey_dates=(day,), payment_dates=())
    assert authority.materials_valid_from == D(2026, 4, 1)
    assert authority.check(early(D(2026, 3, 31))).code == "material_register_not_in_force"
    assert authority.check(early(D(2026, 4, 1))).status == "clear"
    misrecorded = replace(early(D(2026, 4, 1)), items=(*ITEMS[:2], {**ITEMS[2], "material": "plastic"}))
    assert authority.check(misrecorded).code == "material_group_mismatch"


# ------------------------------------------------------------------------------------------------ circulars
def v3_collision(intimated: date, surveyed: date) -> ClaimFacts:
    return replace(CLEAN, wording_version="v3", policy_start=D(2026, 5, 1), policy_end=D(2027, 4, 30),
                   loss_date=intimated, intimation_date=intimated, survey_dates=(surveyed,), payment_dates=())


@pytest.mark.parametrize("intimated,surveyed,in_window", [
    (D(2026, 9, 20), D(2026, 9, 21), True),     # inside 33's window: its scan is still unreviewed
    (D(2026, 10, 18), D(2026, 10, 21), True),   # assignment may straddle 33's end: can't be ruled out
    (D(2026, 10, 20), D(2026, 10, 21), False),  # 36 has withdrawn 33 from 20 October
    (D(2026, 9, 10), D(2026, 9, 12), False),    # before 33 started
])
def test_withdrawn_scan_is_recorded_not_applied_inside_its_window(authority, intimated, surveyed, in_window):
    """Circular 33 changes the photo-assessment limit only (survey mode). Its rendered page and every reading of it
    are reviewed as amount-neutral, so inside its window it is recorded as unreviewed procedure, not a blocker."""
    result = authority.check(v3_collision(intimated, surveyed))
    assert result.status == "clear"
    assert ("LS/CL/2026/33" in result.unreviewed_procedural) is in_window
    assert "LS/CL/2026/33" not in result.procedural


def test_without_the_amount_review_the_unreviewed_scan_blocks_again(tmp_path):
    authority_dir = tmp_path / "authority"
    shutil.copytree(AUTHORITY_DIR, authority_dir)
    (authority_dir / "circulars.amount_review.jsonl").unlink()
    gated = load_payout_authority(DOCS, authority_dir)
    assert gated.problems == ()
    result = gated.check(v3_collision(D(2026, 9, 20), D(2026, 9, 21)))
    assert (result.code, result.refs) == ("circular_unreviewed_in_scope", ("LS/CL/2026/33",))


@pytest.mark.parametrize("edit,problem", [
    ({"checksum": "0" * 64}, "amount review does not match the manifest"),
    ({"changes": ["depreciation"]}, "an amount topic can't be reviewed as amount-neutral"),
    ({"amount_neutral": False}, "amount review needs amount_neutral true"),
])
def test_a_bad_amount_review_makes_the_gate_unverified(tmp_path, edit, problem):
    authority_dir = tmp_path / "authority"
    shutil.copytree(AUTHORITY_DIR, authority_dir)
    path = authority_dir / "circulars.amount_review.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows[0].update(edit)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    gated = load_payout_authority(DOCS, authority_dir)
    assert any(problem in p for p in gated.problems)
    assert gated.check(CLEAN).code == "register_unverified"


def test_amount_review_covers_exactly_the_unreviewed_scans(authority):
    unreviewed = {r["circular_id"] for r in authority.circulars if r["reviewer_status"] == "needs_human"}
    assert authority.amount_neutral == unreviewed == {"LS/CL/2026/33", "LS/CL/2026/41", "LS/CL/2026/44"}


def test_circular_44_printed_limit_is_recorded_against_its_ocr_layer():
    """The rendered page of 44 reads Rs 1,00,000 for the executive limit; its embedded OCR layer reads Rs 1,60,000.
    The review records both and treats the circular as approval authority only, never as an amount."""
    from pypdf import PdfReader
    text = PdfReader(DOCS / "10_Circulars" / "Circular_LS-CL-2026-44_scanned.pdf").pages[0].extract_text()
    assert "Rs 1,60,000" in text and "1,00,000" not in text          # the embedded layer the index must not trust
    review = next(json.loads(line) for line in (AUTHORITY_DIR / "circulars.amount_review.jsonl").open(encoding="utf-8")
                  if '"LS/CL/2026/44"' in line)
    joined = " ".join(review["readings"])
    assert "Rs 1,00,000" in joined and "Rs 1,60,000" in joined and review["changes"] == ["approval_authority"]


def test_flood_in_the_west3_windows_records_41_and_44_as_unreviewed_procedure(authority):
    rain = replace(CLEAN, cause="flood_body", policy_start=D(2026, 10, 2), policy_end=D(2027, 10, 1),
                   loss_date=D(2026, 11, 25), intimation_date=D(2026, 11, 25), survey_dates=(D(2026, 11, 26),),
                   payment_dates=())
    result = authority.check(rain)
    assert result.status == "clear" and "LS/CL/2026/41" in result.unreviewed_procedural
    december = replace(rain, loss_date=D(2026, 12, 5), intimation_date=D(2026, 12, 5), survey_dates=(D(2026, 12, 6),))
    result = authority.check(december)
    assert result.status == "clear" and "LS/CL/2026/44" in result.unreviewed_procedural
    assert "LS/CL/2026/41" not in result.unreviewed_procedural  # loss after 30 November
    elsewhere = replace(december, loss_city="Mumbai")
    assert not authority.check(elsewhere).unreviewed_procedural


def test_collision_in_the_west3_rainfall_window_is_not_blocked_by_flood_circulars(authority):
    rain = replace(CLEAN, policy_start=D(2026, 10, 2), policy_end=D(2027, 10, 1), loss_date=D(2026, 11, 25),
                   intimation_date=D(2026, 11, 25), survey_dates=(D(2026, 11, 26),), payment_dates=())
    result = authority.check(rain)
    assert result.status == "clear" and "LS/CL/2026/41" not in result.procedural


def test_an_amount_circular_in_scope_blocks_the_payout(authority):
    rows = [dict(r) for r in authority.circulars]
    rows.append({**rows[-2], "circular_id": "SYN/CL/1", "topics": ["depreciation"], "affects_payable_amount": True,
                 "cause": None, "date_basis": "loss_date", "valid_from": "2026-12-01", "valid_to": "2026-12-31",
                 "superseded_for": [], "extra_conditions": [], "ambiguous_conditions": []})
    gated = replace(authority, circulars=tuple(rows))
    assert gated.check(CLEAN).code == "circular_may_change_amount"
    assert gated.check(replace(CLEAN, loss_date=D(2026, 11, 30), intimation_date=D(2026, 11, 30))).status == "clear"


# ------------------------------------------------------------------------------------------------ bulletins
def with_bulletin_item(authority, **item):
    rows = [dict(r) for r in authority.bulletins]
    rows[-1] = {**rows[-1], "items": [*rows[-1]["items"], {"locator": "item 99", "kind": "reminder", "topics": ["payout"],
                                                           "basis": "synthetic", "restates": None, **item}]}
    return replace(authority, bulletins=tuple(rows))


def test_a_bulletin_item_that_may_change_the_amount_blocks(authority):
    assert with_bulletin_item(authority, affects_payable_amount=None).check(CLEAN).code == "bulletin_may_change_amount"


def test_a_bulletin_check_the_gate_does_not_run_blocks(authority):
    gated = with_bulletin_item(authority, affects_payable_amount=False, data_check="labour_rate_card")
    assert gated.check(CLEAN).code == "bulletin_check_not_run"


def test_a_bulletin_published_after_the_as_of_date_is_not_yet_in_force(authority):
    gated = with_bulletin_item(authority, affects_payable_amount=None)
    assert gated.check(replace(CLEAN, as_of=D(2026, 12, 13))).status == "clear"


# ------------------------------------------------------------------------------------------------ tamper, coverage
def test_a_changed_bulletin_makes_every_check_unverified(tmp_path):
    docs = mirror(tmp_path, skip={"11_Weekly_Bulletins/bulletin_2026-11-09.md"})
    edited = DOCS / "11_Weekly_Bulletins" / "bulletin_2026-11-09.md"
    (docs / "11_Weekly_Bulletins" / edited.name).write_text(edited.read_text(encoding="utf-8") + "- Extra item.\n",
                                                            encoding="utf-8")
    gated = load_payout_authority(docs)
    assert gated.problems == ("bulletin_2026-11-09.md: checksum changed",)
    assert gated.check(CLEAN).code == "register_unverified"


def test_unlisted_bulletin_or_circular_is_never_silently_ignored(tmp_path):
    docs = mirror(tmp_path)
    (docs / "11_Weekly_Bulletins" / "bulletin_2026-12-21.md").write_text("# new\n", encoding="utf-8")
    shutil.copy(DOCS / "10_Circulars" / "Circular_LS-CL-2026-43.pdf", docs / "10_Circulars" / "Circular_LS-CL-2026-45.pdf")
    problems = load_payout_authority(docs).problems
    assert "bulletin_2026-12-21.md: in 11_Weekly_Bulletins but not in the register" in problems
    assert "Circular_LS-CL-2026-45.pdf: in 10_Circulars but not in the manifest" in problems


@pytest.mark.parametrize("missing", ["10_Circulars/Circular_LS-CL-2026-36.pdf", "16_Motor_Claims_Manual_2026.pdf",
                                     "05_Surveyor_Guidelines.pdf"])
def test_a_missing_original_makes_the_gate_unverified(tmp_path, missing):
    gated = load_payout_authority(mirror(tmp_path, skip={missing}))
    assert gated.problems and gated.check(CLEAN).code == "register_unverified"


def test_a_broken_register_is_recorded_not_raised(tmp_path):
    authority_dir = tmp_path / "authority"
    shutil.copytree(AUTHORITY_DIR, authority_dir)
    (authority_dir / "bulletins.review.jsonl").write_text("{not json\n", encoding="utf-8")
    gated = load_payout_authority(DOCS, authority_dir)
    assert gated.problems == ("bulletin register unusable (JSONDecodeError)",)
    assert gated.check(CLEAN).status == "unverified"


def test_circular_manifest_rows_are_untouched_by_the_gate():
    assert len(load_manifest()) == 25  # the gate reads #3's manifest as is; it adds no rows and edits none
