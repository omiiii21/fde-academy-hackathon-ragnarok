"""Boundary rules behind the desk routes: intimation by calendar dates, approval readings, Circular 44's printed
limits and the garage network chronology. Synthetic inputs only."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from handbooks import desk_rules as dr
from money import ScheduleParseError

ROOT = Path(__file__).resolve().parents[1]
SOP = dr.AuthorityBands(150000, 500000)
PRINTED_44 = dr.AuthorityBands(100000, 500000)


@pytest.mark.parametrize("gap,n,unit,expected", [
    (0, 48, "hours", True), (1, 48, "hours", True), (2, 48, "hours", None), (3, 48, "hours", False),
    (6, 7, "days", True), (7, 7, "days", None), (8, 7, "days", False), (-1, 7, "days", None),
])
def test_intimation_is_decided_only_when_dates_alone_settle_it(gap, n, unit, expected):
    loss = date(2026, 12, 1)
    assert dr.intimation_on_time(loss, date.fromordinal(loss.toordinal() + gap), n, unit) is expected


def test_f1_limit_reads_the_clause_or_refuses():
    assert dr.f1_limit("F1 The insured must intimate an own-damage claim to LaneSure within 48 hours of the loss.") \
        == (48, "hours")
    with pytest.raises(ScheduleParseError):
        dr.f1_limit("F1 Intimate promptly.")


def roles(amount, **kw):
    base = dict(total_loss=False, sop=SOP, cause="collision", city="Pune", intimated=date(2026, 12, 12),
                approval=(date(2026, 12, 18), date(2026, 12, 18)), c44=PRINTED_44)
    base.update(kw)
    return dr.approval_authorities(amount, **base)


def test_sop_bands_are_inclusive_at_the_limit():
    assert roles(150000) == {"a Claims Executive"}
    assert roles(150001) == {"a Claims Manager"}
    assert roles(500001) == {"the Head of Claims"}
    assert roles(1000, total_loss=True) == {"the Head of Claims"}


def test_circular_44_decides_a_west3_flood_claim_it_surely_reaches():
    assert roles(120000, cause="flood_body") == {"a Claims Manager"}
    assert roles(90000, cause="flood_engine") == {"a Claims Executive"}


@pytest.mark.parametrize("kw", [
    dict(intimated=date(2026, 11, 25)),                                    # paragraph 4 vs 1 (review R-02)
    dict(approval=(date(2026, 12, 6), date(2026, 12, 18))),                # approved before or after 11 Dec
    dict(c44=None),                                                        # printed page couldn't be read
])
def test_circular_44_doubt_gives_two_readings(kw):
    assert len(roles(120000, cause="flood_body", **kw)) > 1


def test_outside_west3_or_not_flood_circular_44_is_ignored():
    assert roles(120000, cause="collision") == {"a Claims Executive"}
    assert roles(120000, cause="flood_body", city="Mumbai") == {"a Claims Executive"}


def test_north2_memo_is_a_possible_reading_never_a_sure_one():
    assert roles(180000, cause="flood_body", city="Delhi") == {"a Claims Manager", "a Claims Executive"}


def test_circular_44_bands_come_from_the_printed_page_transcription():
    reviews = [json.loads(line) for line in
               (ROOT / "app/data_pipeline/authority/circulars.amount_review.jsonl").read_text().splitlines()]
    printed = next(r for r in reviews if r["circular_id"] == "LS/CL/2026/44")["printed_page"]
    assert dr.circular_44_bands(printed["paragraph 2"]) == PRINTED_44


def line(day: str, text: str, n: int = 5):
    issued = date.fromisoformat(day)
    return SimpleNamespace(text=text, valid_from=issued, source_id=f"bulletin_{day}.md", locator=f"line {n}")


REGISTER = "G-900 | Synthetic Motors | Pune | cashless {c} | network since 2020-01"
AS_OF = date(2026, 11, 1)


def status(day, register="Yes", lines=()):
    events, understood = dr.garage_events("G-900", list(lines))
    return dr.cashless_on(day, REGISTER.format(c=register), AS_OF, events), understood


def test_chronology_reads_back_from_the_register():
    lines = [line("2026-03-09", "From 6 March 2026, garage G-900 Synthetic Motors is suspended from the cashless "
                                "network pending an audit."),
             line("2026-05-18", "From 15 May 2026, garage G-900 Synthetic Motors is back in the cashless network.")]
    assert status(date(2026, 3, 5), lines=lines)[0].cashless is True
    assert status(date(2026, 4, 1), lines=lines)[0].cashless is False
    assert status(date(2026, 5, 15), lines=lines)[0].cashless is True


def test_a_correction_moves_the_date_it_names():
    lines = [line("2026-04-20", "From 20 April 2026, garage G-900 Synthetic Motors is suspended from the cashless "
                                "network."),
             line("2026-06-15", "From 8 June 2026, garage G-900 Synthetic Motors is back in the cashless network."),
             line("2026-06-22", "Correction to last week's bulletin: garage G-900 Synthetic Motors returned to the "
                                "cashless network from 15 June 2026, not 8 June 2026.")]
    assert status(date(2026, 6, 10), lines=lines)[0].cashless is False
    assert status(date(2026, 6, 15), lines=lines)[0].cashless is True


def test_a_chronology_that_doesnt_end_at_the_register_is_refused():
    lines = [line("2026-03-09", "From 6 March 2026, garage G-900 Synthetic Motors is suspended from the cashless "
                                "network.")]
    assert status(date(2026, 4, 1), lines=lines)[0].cashless is None            # register says Yes on 1 Nov
    assert status(date(2026, 4, 1), register="No", lines=lines)[0].cashless is False


def test_a_line_naming_the_garage_in_an_unknown_form_is_not_understood():
    lines = [line("2026-07-01", "Garage G-900 Synthetic Motors may leave the cashless network soon.")]
    assert status(date(2026, 7, 2), lines=lines)[1] is False


def test_a_mention_inside_another_garages_line_is_not_an_event():
    lines = [line("2026-08-03", "From 3 August 2026, garage G-901 Other Motors is suspended from the cashless "
                                "network. Do not confuse it with G-900 in Pune.")]
    events, understood = dr.garage_events("G-900", lines)
    assert events == [] and understood is True


def test_before_joining_the_network_a_garage_is_not_cashless():
    assert status(date(2019, 6, 1))[0].cashless is False
