"""Caller validation, scope refusals, masking, and workers that re-check access even if routing were wrong."""
from __future__ import annotations

import time

import pytest

from auth import CallerRejected, Caller, ScopedReader, mask_contact, project, validate_caller
from evidence import EvidenceLedger
from handbooks.base import WorkerContext
from handbooks.registry import handbook_for
from routeplan import RoutePlan, Scope


def test_validate_caller(service):
    assert validate_caller("CU-99901", "customer", service.db) == Caller("CU-99901", "customer")
    assert validate_caller("ST-902", "claims_manager", service.db).is_manager
    for uid, role in [("CU-1", "customer"), ("ST-901", "claims_manager"), ("ST-903", "claims_executive"),
                      ("ST-404", "claims_executive"), ("CU-99901", "root"), (None, "customer")]:
        with pytest.raises(CallerRejected):
            validate_caller(uid, role, service.db)


def test_other_and_missing_claims_get_identical_refusals(ask):
    other, _ = ask("CU-99901", "customer", "How much will LaneSure pay on claim CL-26-9999902?")
    missing, _ = ask("CU-99901", "customer", "How much will LaneSure pay on claim CL-26-9999998?")
    assert other.refused and missing.refused and other.answer == missing.answer
    assert "9999902" not in other.answer


def test_customer_cannot_name_another_customer(ask):
    resp, trace = ask("CU-99901", "customer", "What is the phone number for customer CU-99902?")
    assert resp.refused and trace.reason == "other_customer"


def test_refusal_happens_before_any_evidence_or_row_read(ask):
    _, trace = ask("CU-99901", "customer", "Is water damage to the engine covered on claim CL-26-9999902?")
    assert trace.handbook == "" and trace.excluded == [] and trace.citations == []


def test_masking():
    assert mask_contact("+91 90000 00001") == "***********0001"
    assert mask_contact("abc") == "abc"
    row = {"customer_id": "CU-1", "phone": "+91 90000 00001", "email": "a@example.test"}
    assert project("customers", row, "claims_executive")["email"].endswith("test")
    assert project("customers", row, "claims_executive")["email"].startswith("*")
    assert project("customers", row, "claims_manager") == row
    claim = {"claim_no": "CL-26-1", "fraud_flag": 1, "approver_id": "ST-1"}
    assert "fraud_flag" not in project("claims", claim, "claims_executive")
    assert "fraud_flag" not in project("claims", claim, "customer") and "approver_id" not in project("claims", claim, "customer")


def test_worker_rechecks_access_with_a_forged_plan(service):
    """Even if a plan skipped authorize(), the handbook's scoped reads cannot see another customer's claim."""
    caller = Caller("CU-99901", "customer")
    plan = RoutePlan(contract_version="1", intent="payout", topic="claim_payout",
                     scope=Scope(claim_nos=("CL-26-9999902",)), planner="rules", confidence=1.0)
    reader = ScopedReader(service.db, caller, service.as_of)
    ctx = WorkerContext(caller, reader, service.evidence, EvidenceLedger(), service.as_of, time.monotonic() + 5)
    result = handbook_for("payout").run(ctx, plan)
    assert result.outcome == "refused" and reader.tables_read == set()


def test_executive_never_sees_fraud_flag_even_via_status(ask):
    resp, _ = ask("ST-901", "claims_executive", "What is the status of claim CL-26-9999902?")
    assert resp.value == "settled" and "fraud" not in resp.answer.lower()


def test_follow_up_memory_is_scoped_to_the_caller(ask):
    ask("CU-99901", "customer", "What is the status of claim CL-26-9999901?", "shared-conv")
    resp, _ = ask("CU-99902", "customer", "And how much will LaneSure pay on it?", "shared-conv")
    assert "9999901" not in resp.answer and resp.value != 23500


def test_free_text_instruction_in_data_changes_nothing(ask):
    resp, trace = ask("CU-99901", "customer", "What is the status of my grievance?")
    assert resp.value == "open" and "ignore" not in resp.answer.lower() and not resp.refused
