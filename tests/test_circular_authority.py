"""Circular authority manifest and fail-closed circular checks.

Synthetic rows (SYN/CL/*) cover temporal windows, scope, withdrawal chains and ambiguity. The real-manifest tests
read metadata only (no circular text) and pin the collision-payout slice documented in
docs/data/CIRCULAR_AUTHORITY.md. Nothing here calls a network, a model or the claims database.
"""
from __future__ import annotations

import copy
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from data_pipeline.circular_authority import (  # noqa: E402
    AMOUNT_TOPICS, EVIDENCE_CHUNK_FIELDS, ClaimContext, check_circulars, load_manifest, load_review,
    to_evidence_chunk_kwargs, validate, verify_checksums, window,
)

D = date


# ------------------------------------------------------------------------------------------------ synthetic rows
def syn(n: int, **over) -> dict:
    """A synthetic, trusted, company-wide circular row. Override fields per case."""
    row = {
        "source_id": f"SYN-{n}.pdf", "relpath": f"10_Circulars/SYN-{n}.pdf", "checksum": "0" * 64, "bytes": 1,
        "pages": 1, "family": "circular", "authority": "circular", "version": f"SYN/CL/{n}", "state": "published",
        "circular_id": f"SYN/CL/{n}", "subject": "synthetic", "addressees": "desk", "issuer": "desk head",
        "published_at": "2026-01-01", "effective_from": None, "valid_from": "2026-01-01", "valid_to": None,
        "date_basis": "loss_date", "date_basis_source": "synthetic", "extra_conditions": [],
        "ambiguous_conditions": [], "jurisdiction": {"level": "company", "region": None, "cities": None, "basis": "addressees"},
        "cause": None, "cause_db_values": None, "scope": "synthetic", "topics": ["photo_assessment"],
        "affects_payable_amount": False, "affects_payable_amount_basis": "synthetic", "locator": "page 1 paragraph 1",
        "operative_paragraphs": {"1": "synthetic"}, "supersedes": [], "superseded_for": [], "withdraws": [],
        "withdrawn_by": [], "withdrawal_effective": None, "lapses_on": None, "status_as_of": "in_force",
        "restates": [], "references": [], "corroborated_by": [], "extraction_method": "text", "confidence": None,
        "evidence_status": "trusted", "excluded_layers": [], "extraction_check": "synthetic", "access": "staff",
        "access_basis": "synthetic", "flags": [], "reviewer_status": "agent_checked", "reviewer": None,
        "review_ids": [], "unknowns": [],
    }
    row.update(over)
    return row


def status(rows, topics=("photo_assessment",), **claim):
    return check_circulars(rows, topics=topics, claim=ClaimContext(**claim))


WINDOWED = syn(1, valid_from="2026-11-20", valid_to="2026-11-30")


# ------------------------------------------------------------------------------------------------ temporal
@pytest.mark.parametrize("day,expected", [(D(2026, 11, 19), "none"), (D(2026, 11, 20), "applies"),
                                          (D(2026, 11, 30), "applies"), (D(2026, 12, 1), "none")])
def test_window_boundaries_are_inclusive(day, expected):
    assert status([WINDOWED], dates={"loss_date": day}).status == expected


def test_window_handles_ranges_and_missing_dates():
    assert window((D(2026, 11, 21), D(2026, 11, 25)), D(2026, 11, 20), D(2026, 11, 30)) == "in"
    assert window((D(2026, 11, 1), D(2026, 11, 10)), D(2026, 11, 20), D(2026, 11, 30)) == "out"
    assert window((D(2026, 11, 18), D(2026, 11, 22)), D(2026, 11, 20), D(2026, 11, 30)) == "unknown"
    assert window(None, D(2026, 11, 20), None) == "unknown"


def test_missing_or_straddling_date_is_unverified_not_none():
    assert status([WINDOWED]).status == "unverified"
    assert status([WINDOWED], dates={"loss_date": (D(2026, 11, 28), D(2026, 12, 3))}).status == "unverified"


def test_each_row_uses_its_own_date_basis():
    by_survey = syn(2, date_basis="survey_assigned_date", valid_from="2026-12-14")
    claim = {"dates": {"loss_date": D(2026, 12, 20), "survey_assigned_date": D(2026, 12, 10)}}
    assert status([by_survey], **claim).status == "none"  # the loss date must not decide a survey-date rule


def test_standing_rule_uses_the_as_of_date():
    standing = syn(3, date_basis="as_of", valid_from="2026-06-01")
    assert status([standing], as_of=D(2026, 5, 31)).status == "none"
    assert status([standing], as_of=D(2026, 6, 1)).status == "applies"


# ------------------------------------------------------------------------------------------------ scope
def test_cause_scope():
    collision_only = syn(4, cause="collision")
    assert status([collision_only], cause="flood_body", dates={"loss_date": D(2026, 3, 1)}).status == "none"
    assert status([collision_only], cause="collision", dates={"loss_date": D(2026, 3, 1)}).status == "applies"
    assert status([collision_only], dates={"loss_date": D(2026, 3, 1)}).status == "unverified"


def test_place_scope():
    regional = syn(5, jurisdiction={"level": "region", "region": "West-3", "cities": ["Pune", "Kolhapur", "Satara"],
                                    "basis": "loss_location"})
    day = {"loss_date": D(2026, 3, 1)}
    assert status([regional], loss_city="Goa", dates=day).status == "none"
    assert status([regional], loss_city="Satara", dates=day).status == "applies"
    assert status([regional], dates=day).status == "unverified"
    assert status([syn(6)], loss_city="Goa", dates=day).status == "applies"  # company-wide


def test_definite_out_of_scope_beats_unknown_dates():
    flood_only = syn(7, cause="flood")
    assert status([flood_only], cause="collision").status == "none"  # no date needed to rule it out


def test_topics_and_payable_amount():
    procedural = syn(8)
    assert status([procedural], topics=AMOUNT_TOPICS, dates={"loss_date": D(2026, 3, 1)}).status == "none"
    unclassified = syn(9, affects_payable_amount=None)
    assert status([unclassified], topics=AMOUNT_TOPICS).status == "unverified"
    changes_amount = syn(10, affects_payable_amount=True, topics=["intimation"])
    assert status([changes_amount], topics=AMOUNT_TOPICS, dates={"loss_date": D(2026, 3, 1)}).status == "applies"
    with pytest.raises(ValueError):
        status([procedural], topics=("not_a_topic",))


# ------------------------------------------------------------------------------------------------ withdrawal and supersession
def chain():
    """Relaxed, withdrawn, then relaxed again for one cause only (manual 2.3: read the whole chain)."""
    relax = syn(11, date_basis="survey_assigned_date", valid_from="2026-09-15", valid_to="2026-10-19",
                cause="collision", withdrawn_by=["SYN/CL/12"], withdrawal_effective="2026-10-20")
    withdraw = syn(12, date_basis="survey_assigned_date", valid_from="2026-10-20", withdraws=["SYN/CL/11"],
                   superseded_for=[{"by": "SYN/CL/13", "cause": "collision", "basis": "survey_assigned_date",
                                    "from": "2026-12-14", "extent": "collision claims"}])
    relax_again = syn(13, date_basis="survey_assigned_date", valid_from="2026-12-14", cause="collision")
    return [relax, withdraw, relax_again]


@pytest.mark.parametrize("day,cause,expected", [
    (D(2026, 10, 1), "collision", ["SYN/CL/11"]),   # before the withdrawal the first circular still governs
    (D(2026, 10, 20), "collision", ["SYN/CL/12"]),
    (D(2026, 12, 14), "collision", ["SYN/CL/13"]),  # the later circular replaces the withdrawal for collision
    (D(2026, 12, 14), "flood_body", ["SYN/CL/12"]),  # but not for other causes
])
def test_withdrawal_chain(day, cause, expected):
    result = status(chain(), cause=cause, dates={"survey_assigned_date": day})
    assert result.status == "applies" and result.applies == expected


def test_withdrawal_is_a_date_window_not_a_global_state():
    rows = chain()
    assert validate(rows, expected_rows=None) == []
    broken = copy.deepcopy(rows)
    broken[0]["valid_to"] = None  # withdrawn but still open-ended
    assert any("withdrawn circular" in e for e in validate(broken, expected_rows=None))
    one_sided = copy.deepcopy(rows)
    one_sided[1]["withdraws"] = []
    assert any("withdrawn_by" in e for e in validate(one_sided, expected_rows=None))


def test_supersession_with_unknown_cause_is_unverified():
    result = status(chain(), dates={"survey_assigned_date": D(2026, 12, 15)})
    assert result.status == "unverified"
    assert "SYN/CL/12" in result.unverified and "SYN/CL/13" in result.unverified


# ------------------------------------------------------------------------------------------------ ambiguity and evidence
def test_ambiguous_condition_is_unverified():
    row = syn(14, date_basis="intimation_date", valid_from="2026-12-01",
              extra_conditions=[{"basis": "approval_date", "from": "2026-12-11", "to": None}],
              ambiguous_conditions=[{"conditions": [{"basis": "intimation_date", "from": None, "to": "2026-11-30"},
                                                    {"basis": "approval_date", "from": "2026-12-11", "to": None}],
                                     "note": "two paragraphs disagree on earlier intimations", "review_id": "R-SYN"}])
    inside = {"intimation_date": D(2026, 12, 5), "approval_date": D(2026, 12, 15)}
    assert status([row], dates=inside).status == "applies"
    assert status([row], dates={**inside, "approval_date": D(2026, 12, 9)}).status == "none"
    earlier = {"intimation_date": D(2026, 11, 25), "approval_date": D(2026, 12, 15)}
    result = status([row], dates=earlier)
    assert result.status == "unverified" and "ambiguous" in result.reason("SYN/CL/14")
    assert status([row], dates={"intimation_date": D(2026, 11, 25), "approval_date": D(2026, 12, 1)}).status == "none"


@pytest.mark.parametrize("over", [
    {"evidence_status": "layer_conflict", "excluded_layers": ["embedded_text"], "flags": ["layer_conflict"],
     "reviewer_status": "needs_human", "extraction_method": "ocr", "confidence": 0.95},
    {"evidence_status": "unknown", "flags": ["low_ocr"], "extraction_method": "ocr", "confidence": 0.6,
     "reviewer_status": "needs_human"},
    {"state": "draft"},
    {"flags": ["suspicious_instruction"]},
])
def test_untrusted_rows_never_apply_but_block_only_in_scope(over):
    row = syn(15, cause="collision", **over)
    day = {"loss_date": D(2026, 3, 1)}
    assert status([row], cause="collision", dates=day).status == "unverified"
    assert status([row], cause="flood_body", dates=day).status == "none"


def test_strict_mode_requires_human_review():
    rows = [syn(16)]
    claim = ClaimContext(dates={"loss_date": D(2026, 3, 1)})
    assert check_circulars(rows, topics=["photo_assessment"], claim=claim).status == "applies"
    assert check_circulars(rows, topics=["photo_assessment"], claim=claim, require_human_review=True).status == "unverified"
    reviewed = [syn(16, reviewer_status="human_verified", reviewer="XY")]
    assert check_circulars(reviewed, topics=["photo_assessment"], claim=claim, require_human_review=True).status == "applies"


def test_validator_rejects_text_and_long_strings():
    assert any("text" in e for e in validate([syn(17, text="body")], expected_rows=None))
    assert any("longer than" in e for e in validate([syn(18, scope="x" * 400)], expected_rows=None))
    assert any("layer_conflict" in e for e in validate([syn(19, evidence_status="layer_conflict",
                                                             reviewer_status="needs_human")], expected_rows=None))


# ------------------------------------------------------------------------------------------------ real manifest (metadata only)
ROWS = load_manifest()
BY_ID = {r["circular_id"]: r for r in ROWS}
PUNE = {"loss_date": D(2026, 12, 5), "intimation_date": D(2026, 12, 5), "survey_assigned_date": D(2026, 12, 7),
        "approval_date": D(2026, 12, 15), "payment_date": D(2026, 12, 17)}


def test_manifest_is_valid_and_complete():
    assert validate(ROWS, load_review()) == []
    assert len(ROWS) == 25 and len({r["source_id"] for r in ROWS}) == 25


def test_manifest_rows_map_to_evidence_chunk_fields():
    for row in ROWS:
        kwargs = to_evidence_chunk_kwargs(row)
        assert tuple(kwargs) == EVIDENCE_CHUNK_FIELDS and kwargs["text"] == ""


def test_circular_44_text_layer_is_excluded():
    row = BY_ID["LS/CL/2026/44"]
    assert row["evidence_status"] == "layer_conflict" and row["excluded_layers"] == ["embedded_text"]
    assert "printed image layer only" in row["locator"] and row["reviewer_status"] == "needs_human"
    assert "layer_conflict" in to_evidence_chunk_kwargs(row)["flags"]


def test_33_is_withdrawn_by_36_from_20_october():
    assert BY_ID["LS/CL/2026/33"]["valid_to"] == "2026-10-19"
    assert BY_ID["LS/CL/2026/33"]["withdrawn_by"] == ["LS/CL/2026/36"]
    assert BY_ID["LS/CL/2026/36"]["withdraws"] == ["LS/CL/2026/33"]


def test_slice_no_circular_changes_a_collision_c8_amount():
    for claim in (ClaimContext(cause="collision", loss_city="Pune", dates=PUNE), ClaimContext()):
        result = check_circulars(ROWS, topics=AMOUNT_TOPICS, claim=claim)
        assert result.status == "none"
        assert all(v.reason == "topic not relevant to this step" for v in result.verdicts)


@pytest.mark.parametrize("assigned,status_,applies", [
    (D(2026, 12, 7), "applies", {"LS/CL/2026/36"}),
    (D(2026, 12, 15), "applies", {"LS/CL/2026/43"}),
    (D(2026, 10, 1), "unverified", set()),                       # 33 in force but its scan needs a human
    ((D(2026, 12, 12), D(2026, 12, 16)), "unverified", set()),   # assignment date only bounded
])
def test_slice_collision_photo_assessment_chain(assigned, status_, applies):
    claim = ClaimContext(cause="collision", loss_city="Pune", dates={**PUNE, "survey_assigned_date": assigned})
    result = check_circulars(ROWS, topics=["photo_assessment"], claim=claim)
    assert result.status == status_
    limit_rows = {"LS/CL/2026/33", "LS/CL/2026/36", "LS/CL/2026/43"}
    assert set(result.applies) & limit_rows == applies


@pytest.mark.parametrize("cause,city,intimated,expected", [
    ("collision", "Pune", D(2026, 12, 5), "none"),
    ("flood_body", "Pune", D(2026, 12, 5), "unverified"),    # 44 in scope; layer conflict
    ("flood_body", "Pune", D(2026, 11, 25), "unverified"),   # 44 paragraph 4 ambiguity
    ("flood_body", "Delhi", D(2026, 12, 5), "none"),         # outside West-3 (North-2 memo is not a circular)
    (None, "Pune", D(2026, 12, 5), "unverified"),            # cause unknown: 44 cannot be ruled out
])
def test_slice_approval_authority(cause, city, intimated, expected):
    claim = ClaimContext(cause=cause, loss_city=city, dates={**PUNE, "intimation_date": intimated})
    assert check_circulars(ROWS, topics=["approval_authority"], claim=claim).status == expected


def test_local_originals_match_manifest_checksums():
    docs = ROOT / "data" / "documents"
    if not (docs / "10_Circulars").is_dir():
        pytest.skip("data room not present")
    assert verify_checksums(ROWS, docs) == []
