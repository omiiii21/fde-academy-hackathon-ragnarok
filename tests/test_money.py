"""Deterministic INR arithmetic. The worked example from hackathon/PRIMER.md is the reference: v3 gives ₹23,500
and v4 gives ₹23,600 (rates here come from the synthetic fixture schedules, not the data room)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

import ask_harness
from money import (
    ScheduleParseError, UnsupportedClaim, completed_months, compute_repair_payout, format_inr, format_pct,
    parse_schedule_a, parse_schedule_b,
)

ITEMS = [
    {"item_id": 1, "material": "metal", "category": "body", "action": "replace", "part_cost": 18000, "labour_cost": 4000},
    {"item_id": 2, "material": "plastic", "category": "body", "action": "replace", "part_cost": 6000, "labour_cost": 1000},
    {"item_id": 3, "material": "glass", "category": "body", "action": "replace", "part_cost": 5000, "labour_cost": 500},
]


def schedules(version: str):
    world = ask_harness.load_world()
    get = lambda loc: next(c["text"] for c in world["evidence"]["chunks"]
                           if c["version"] == version and c["locator"] == loc and c["extraction_method"] == "text")
    return parse_schedule_a(get("Schedule A")), parse_schedule_b(get("Schedule B"))


@pytest.mark.parametrize("version,expected", [("v3", 23500), ("v4", 23600)])
def test_primer_worked_example(version, expected):
    dep, ded = schedules(version)
    age = completed_months(date(2023, 3, 15), date(2026, 11, 2))
    result = compute_repair_payout(ITEMS, depreciation=dep, vehicle_age_months=age,
                                   compulsory_deductible=ded.for_engine(1197), voluntary_deductible=2500)
    assert age == 43 and result.payable == expected
    assert result.labour == 5500  # labour is never depreciated


def test_completed_months_edges():
    assert completed_months(date(2023, 3, 15), date(2023, 4, 14)) == 0
    assert completed_months(date(2023, 3, 15), date(2023, 4, 15)) == 1
    assert completed_months(date(2024, 1, 31), date(2024, 2, 29)) == 0
    with pytest.raises(UnsupportedClaim):
        completed_months(date(2024, 1, 1), date(2023, 1, 1))


def test_rounding_once_half_up_and_never_negative():
    dep, _ = schedules("v4")
    one = [{"item_id": 1, "material": "plastic", "action": "replace", "part_cost": 1001, "labour_cost": 0}]
    r = compute_repair_payout(one, depreciation=dep, vehicle_age_months=10, compulsory_deductible=0, voluntary_deductible=0)
    assert r.parts_after_depreciation == Decimal("600.60") and r.payable == 601
    r = compute_repair_payout(one, depreciation=dep, vehicle_age_months=10, compulsory_deductible=1500, voluntary_deductible=0)
    assert r.payable == 0


def test_exact_half_rupee_is_flagged_as_a_tie():
    dep, _ = schedules("v4")
    metal = [{"item_id": 1, "material": "metal", "action": "replace", "part_cost": 18002, "labour_cost": 0}]
    r = compute_repair_payout(metal, depreciation=dep, vehicle_age_months=43, compulsory_deductible=0, voluntary_deductible=0)
    assert r.unrounded == Decimal("13501.50") and r.half_rupee_tie  # 25% off 18,002
    one = [{"item_id": 1, "material": "plastic", "action": "replace", "part_cost": 1001, "labour_cost": 0}]
    r = compute_repair_payout(one, depreciation=dep, vehicle_age_months=10, compulsory_deductible=0, voluntary_deductible=0)
    assert not r.half_rupee_tie
    r = compute_repair_payout(metal, depreciation=dep, vehicle_age_months=43, compulsory_deductible=20000, voluntary_deductible=0)
    assert r.payable == 0 and not r.half_rupee_tie  # below zero: the floor decides, not the tie


@pytest.mark.parametrize("item", [
    {"item_id": 9, "material": "consumable", "category": "consumable", "action": "replace", "part_cost": 100, "labour_cost": 0},
    {"item_id": 9, "material": "unobtainium", "action": "replace", "part_cost": 100, "labour_cost": 0},
    {"item_id": 9, "material": "plastic", "action": "repair", "part_cost": 100, "labour_cost": 0},
    {"item_id": 9, "material": "plastic", "action": "replace", "part_cost": None, "labour_cost": 0},
])
def test_unsupported_items_fail_closed(item):
    dep, _ = schedules("v4")
    with pytest.raises(UnsupportedClaim):
        compute_repair_payout([item], depreciation=dep, vehicle_age_months=10, compulsory_deductible=0, voluntary_deductible=0)


@pytest.mark.parametrize("text", [
    "Schedule A\nRubber, nylon and plastic parts 40%",                       # groups and bands missing
    "Schedule A\nRubber, nylon and plastic parts 4O%\nNot exceeding 6 months 0%",  # OCR-style O for 0
    "Schedule A\nSomething unexpected here",
])
def test_schedule_a_parse_errors_fail_closed(text):
    with pytest.raises(ScheduleParseError):
        parse_schedule_a(text)


def test_schedule_b_parse_errors_fail_closed():
    with pytest.raises(ScheduleParseError):
        parse_schedule_b("Schedule B\nUp to and including 1,500 cc ₹1,500")
    with pytest.raises(ScheduleParseError):
        parse_schedule_b("Schedule B\nUp to 1,500 cc Rs 1500\nAbove 1,500 cc ₹2,500")


def test_formatting():
    assert format_inr(23500) == "₹23,500"
    assert format_inr(150000) == "₹1,50,000"
    assert format_inr(12345678) == "₹1,23,45,678"
    assert format_inr(Decimal("600.5")) == "₹601"
    assert format_pct(Decimal("0.4")) == "40%" and format_pct(Decimal(0)) == "Nil"
