"""Evidence selection fails closed: OCR layer conflicts are excluded, disagreeing copies are not resolved by guessing,
unknown OCR quality is unreadable, and only published, effective, role-visible clauses decide answers."""
from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from evidence import (
    EvidenceChunk, EvidenceLedger, EvidenceUnavailable, InMemoryEvidenceStore, check_time_bound_exceptions,
    select_clause, split_clauses,
)

BASE = EvidenceChunk(
    source_id="SYN-W4.pdf", locator="clause F1", text="F1 Report within 36 hours.", family="policy_wording",
    version="v4", authority="wording", state="published", valid_from=date(2026, 10, 1), valid_to=date(2026, 12, 14),
    applies_by="policy_start_date",
)
START = date(2026, 10, 20)


def pick(*chunks, role="customer", start=START):
    ledger = EvidenceLedger()
    chunk = select_clause(InMemoryEvidenceStore(list(chunks)), family="policy_wording", locator="clause F1",
                          role=role, policy_start=start, ledger=ledger)
    return chunk, ledger


def test_ocr_layer_conflict_is_excluded_and_never_cited():
    ocr = replace(BASE, source_id="SYN-W4_scan.pdf", text="F1 Report within 3 hours.", extraction_method="ocr",
                  confidence=0.99, evidence_status="layer_conflict", flags=("layer_conflict",))
    chunk, ledger = pick(BASE, ocr)
    assert chunk.source_id == "SYN-W4.pdf"
    assert ledger.citations() == {"SYN-W4.pdf, clause F1"}
    assert ("SYN-W4_scan.pdf, clause F1", "unreadable") in ledger.excluded


def test_confident_ocr_that_disagrees_fails_closed():
    ocr = replace(BASE, source_id="SYN-W4_scan.pdf", text="F1 Report within 3 hours.", extraction_method="ocr", confidence=0.98)
    with pytest.raises(EvidenceUnavailable) as err:
        pick(BASE, ocr)
    assert err.value.reason == "conflict"


def test_matching_ocr_copy_is_fine_and_text_layer_is_preferred():
    ocr = replace(BASE, source_id="A_scan.pdf", extraction_method="ocr", confidence=0.98)
    chunk, _ = pick(ocr, BASE)
    assert chunk.extraction_method == "text"


@pytest.mark.parametrize("confidence", [None, 0.5, 0.89])
def test_missing_or_low_ocr_confidence_is_unreadable(confidence):
    only = replace(BASE, extraction_method="ocr", confidence=confidence)
    with pytest.raises(EvidenceUnavailable) as err:
        pick(only)
    assert err.value.reason == "unreadable"


@pytest.mark.parametrize("change", [
    {"state": "draft"}, {"state": "archive"}, {"state": "withdrawn"}, {"evidence_status": "quarantined"},
    {"flags": ("suspicious_instruction",)}, {"extraction_method": "unknown"}, {"access": "manager_only"},
])
def test_untrusted_copies_never_decide(change):
    with pytest.raises(EvidenceUnavailable):
        pick(replace(BASE, **change))


def test_manager_only_clause_is_visible_to_a_manager():
    chunk, _ = pick(replace(BASE, access="manager_only"), role="claims_manager")
    assert chunk.access == "manager_only"


@pytest.mark.parametrize("start,expected", [(date(2026, 9, 30), "v3"), (date(2026, 10, 1), "v4"),
                                            (date(2026, 12, 14), "v4"), (date(2026, 12, 15), "v5")])
def test_wording_follows_policy_commencement(start, expected):
    v3 = replace(BASE, version="v3", text="F1 v3", valid_from=date(2025, 4, 1), valid_to=date(2026, 9, 30))
    v5 = replace(BASE, version="v5", text="F1 v5", valid_from=date(2026, 12, 15), valid_to=None)
    chunk, _ = pick(v3, BASE, v5, start=start)
    assert chunk.version == expected


def test_no_wording_before_the_earliest_version_is_not_substituted():
    with pytest.raises(EvidenceUnavailable) as err:
        pick(BASE, start=date(2025, 2, 1))
    assert err.value.reason == "not_effective"


def test_exception_check():
    circ = EvidenceChunk(source_id="SYN-C.pdf", locator="p1", text="plastic 20%", family="circular", version="C",
                         authority="circular", state="published", valid_from=date(2026, 11, 15),
                         valid_to=date(2026, 11, 30), applies_by="event_date", topics=("depreciation",))
    loss = date(2026, 11, 20)
    assert check_time_bound_exceptions(InMemoryEvidenceStore([circ], True), event_date=loss, topics=["depreciation"], role="customer").status == "applies"
    assert check_time_bound_exceptions(InMemoryEvidenceStore([circ], True), event_date=date(2026, 11, 2), topics=["depreciation"], role="customer").status == "none"
    assert check_time_bound_exceptions(InMemoryEvidenceStore([circ], True), event_date=loss, topics=["consumables"], role="customer").status == "none"
    bad = replace(circ, extraction_method="ocr", confidence=0.95, evidence_status="layer_conflict", flags=("layer_conflict",))
    assert check_time_bound_exceptions(InMemoryEvidenceStore([bad], True), event_date=loss, topics=["depreciation"], role="customer").status == "unverified"
    gone = replace(circ, state="withdrawn")
    assert check_time_bound_exceptions(InMemoryEvidenceStore([gone], True), event_date=loss, topics=["depreciation"], role="customer").status == "none"
    assert check_time_bound_exceptions(InMemoryEvidenceStore([], exceptions_indexed=False), event_date=loss, topics=["x"], role="customer").status == "unverified"


def test_split_clauses_on_synthetic_text():
    text = ("Header line\nA1 First clause\ncontinues here\nPart B. Something\nB1 Second\n"
            "LaneSure General Insurance Limited footer\nSchedule A: Rates\nRow 1 10%\n"
            "Example add-on (code EX)\nX1 Third\nAdd-on codes appear in the record.\n")
    parts = dict(split_clauses(text))
    assert parts == {"clause A1": "A1 First clause\ncontinues here", "clause B1": "B1 Second",
                     "Schedule A": "Schedule A: Rates\nRow 1 10%", "clause X1": "X1 Third"}


def test_duplicate_heading_is_not_trusted():
    parts = dict(split_clauses("C1 one\nC1 two\n"))
    assert parts["clause C1"] == ""


def test_date_independent_document_must_be_in_force_on_the_as_of_date():
    gr = replace(BASE, family="grievance_policy", locator="clause R2", applies_by="none",
                 valid_from=date(2027, 1, 1), valid_to=None)
    store = InMemoryEvidenceStore([gr])
    with pytest.raises(EvidenceUnavailable):
        select_clause(store, family="grievance_policy", locator="clause R2", role="customer", as_of=date(2026, 12, 18))
    assert select_clause(store, family="grievance_policy", locator="clause R2", role="customer",
                         as_of=date(2027, 1, 2)).valid_from == date(2027, 1, 1)
