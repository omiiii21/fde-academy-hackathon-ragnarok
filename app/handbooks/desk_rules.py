"""Desk rules that sit below the wording: towing limits (manual 7.3 with Annexure C), the photo-assessment limit
(SOP 4 as varied by circulars, manual 4.2), approval authority (SOP 5 as varied by circulars, manual 8.1-8.3) and
the clause F1 intimation test. Each function reads its figures from the cited text it is handed and fails closed
(returns None or raises ScheduleParseError) when that text doesn't say what the code expects. No model, no guess.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from money import ScheduleParseError


def flat(text: str) -> str:
    return " ".join(text.split())


def _rupees(s: str) -> int:
    return int(s.replace(",", ""))


# ------------------------------------------------------------------------------------------------ towing
@dataclass(frozen=True)
class Endorsement:
    no: str
    scope: str            # "metro" or "non_metro"
    limit: int
    phrase: str           # the change as printed in Annexure C
    effective: date
    effective_text: str
    status: str           # "approved", "withdrawn", "proposed"
    status_text: str
    withdrawn_on: date | None = None


# Annexure C rows that amend 7.3, transcribed and re-checked against the Annexure C chunk on every use.
TOWING_ENDORSEMENTS = (
    Endorsement("E-05", "non_metro", 2000, "Towing outside a Metro City raised to ₹2,000", date(2026, 7, 1),
                "1 July 2026", "withdrawn", "Withdrawn on 20 July 2026", date(2026, 7, 20)),
    Endorsement("E-07", "non_metro", 2500, "Towing outside a Metro City: the limit is ₹2,500 per claim.",
                date(2026, 11, 1), "1 November 2026", "approved", "Approved"),
    Endorsement("E-09", "metro", 4000, "Towing within a Metro City raised to ₹4,000 per claim", date(2027, 1, 1),
                "1 January 2027", "proposed", "Proposed, not approved"),
)


def metro_cities(section_1_14: str) -> tuple[str, ...]:
    m = re.search(r"Metro City: Each of the following cities, including its municipal limits and no wider area: "
                  r"(?P<list>[A-Za-z ,]+?) and (?P<last>[A-Za-z]+)\. A city not named here is not a Metro City",
                  flat(section_1_14))
    if not m:
        raise ScheduleParseError("definition 1.14 not in the expected form")
    return tuple(c.strip() for c in m["list"].split(",")) + (m["last"],)


def base_towing_limits(section_7_3: str) -> tuple[int, int]:
    m = re.search(r"reimburses towing up to ₹(?P<metro>[\d,]+) per claim when the loss happens within a Metro City, and "
                  r"up to ₹(?P<other>[\d,]+) per claim when it happens anywhere else", flat(section_7_3))
    if not m:
        raise ScheduleParseError("section 7.3 not in the expected form")
    return _rupees(m["metro"]), _rupees(m["other"])


def verify_endorsements(annexure_c: str) -> None:
    text = flat(annexure_c).replace("E- ", "E-")
    for row in TOWING_ENDORSEMENTS:
        start = text.find(row.no)
        nxt = text.find("E-", start + len(row.no))
        segment = text[start: nxt if nxt != -1 else len(text)]
        if start < 0 or row.phrase not in segment or row.effective_text not in segment or row.status_text not in segment:
            raise ScheduleParseError(f"Annexure C row {row.no} doesn't match")


@dataclass(frozen=True)
class TowingLimit:
    limit: int
    metro: bool
    applied: tuple[str, ...]      # endorsements in force on the date
    ignored: tuple[str, ...]      # proposed, withdrawn or not yet effective


def towing_limit(city: str, on: date, *, section_1_14: str, section_7_3: str, annexure_c: str) -> TowingLimit:
    metros = metro_cities(section_1_14)
    metro_limit, other_limit = base_towing_limits(section_7_3)
    verify_endorsements(annexure_c)
    is_metro = city in metros
    limit = metro_limit if is_metro else other_limit
    applied, ignored = [], []
    for row in TOWING_ENDORSEMENTS:
        if row.scope != ("metro" if is_metro else "non_metro"):
            continue
        in_force = row.effective <= on and (row.status == "approved" or (
            row.status == "withdrawn" and row.withdrawn_on is not None and on < row.withdrawn_on))
        if in_force:
            limit = row.limit
            applied.append(row.no)
        else:
            ignored.append(row.no)
    return TowingLimit(limit, is_metro, tuple(applied), tuple(ignored))


# ------------------------------------------------------------------------------------------------ photo assessment
def sop_photo_limit(sop_4: str) -> int:
    m = re.search(r"Assign a physical survey when the garage estimate exceeds ₹(?P<amt>[\d,]+)\. A smaller estimate is "
                  r"assessed on photographs\.", flat(sop_4))
    if not m:
        raise ScheduleParseError("SOP section 4 not in the expected form")
    return _rupees(m["amt"])


def circular_43_limit(paragraph_1: str) -> tuple[date, int]:
    m = re.search(r"With effect from (?P<d>\d{1,2}) December 2026, a collision claim may be assessed on photographs when "
                  r"the garage estimate is up to ₹(?P<amt>[\d,]+)\. This replaces the limit in SOP section 4 for "
                  r"collision claims\.", flat(paragraph_1))
    if not m:
        raise ScheduleParseError("circular 43 paragraph 1 not in the expected form")
    return date(2026, 12, int(m["d"])), _rupees(m["amt"])


CIRCULAR_33_WINDOW = (date(2026, 9, 15), date(2026, 10, 19))  # manifest: survey assignment basis, needs a human


@dataclass(frozen=True)
class PhotoLimit:
    limit: int | None             # None: an unreviewed circular decides it, so no figure
    source: str                   # "sop4", "circular43", "circular33"


def collision_photo_limit(assigned: date, *, sop_4: str, c43_p1: str) -> PhotoLimit:
    """Manual 4.2: the SOP 4 limit, as varied by any circular in force on the date the survey is assigned. For
    collisions: circular 33 (15 Sep to 19 Oct 2026; a scan awaiting human review), withdrawn by 36 from 20 October;
    circular 43 from 14 December 2026."""
    base = sop_photo_limit(sop_4)
    start, c43 = circular_43_limit(c43_p1)
    if assigned >= start:
        return PhotoLimit(c43, "circular43")
    if CIRCULAR_33_WINDOW[0] <= assigned <= CIRCULAR_33_WINDOW[1]:
        return PhotoLimit(None, "circular33")
    return PhotoLimit(base, "sop4")


# ------------------------------------------------------------------------------------------------ approval authority
@dataclass(frozen=True)
class AuthorityBands:
    executive: int
    manager: int


def sop_authority(sop_5: str) -> AuthorityBands:
    m = re.search(r"A Claims Executive approves a payable amount up to ₹(?P<ex>[\d,]+)\. A Claims Manager approves up to "
                  r"₹(?P<mgr>[\d,]+)\. The Head of Claims approves anything above that, and every constructive total "
                  r"loss\.", flat(sop_5))
    if not m:
        raise ScheduleParseError("SOP section 5 not in the expected form")
    return AuthorityBands(_rupees(m["ex"]), _rupees(m["mgr"]))


# Circular 44 (West-3 flood claims intimated 1 Dec 2026 to 30 Jan 2027, approvals on or after 11 Dec 2026). Its
# embedded OCR layer reads Rs 1,60,000; the printed page, rendered and compared, reads Rs 1,00,000. The bands are
# read at run time only from the printed-page transcription (circulars.amount_review.jsonl, pinned to the scan's
# checksum); without it a West-3 flood claim that the circular could reach gets both readings and is withheld.
C44 = {"cities": ("Pune", "Kolhapur", "Satara"), "intimated": (date(2026, 12, 1), date(2027, 1, 30)),
       "approved_from": date(2026, 12, 11)}
# Memo NR-2/2026/14: North-2 flood and waterlogging claims intimated from 1 Dec 2026, executive up to Rs 2,00,000.
# A regional memo applies only in its region (manual 2.6), but 8.1 lets only circulars vary authority, so it is a
# second possible reading, never a sure one.
NR2 = {"cities": ("Delhi", "Gurugram", "Noida", "Ghaziabad"), "intimated_from": date(2026, 12, 1),
       "bands": AuthorityBands(200000, 500000)}
FLOOD = ("flood_body", "flood_engine")
_C44_UNREAD = AuthorityBands(0, 0)  # stands for "a reading we couldn't verify": always differs from SOP 5


def circular_44_bands(paragraph_2: str) -> AuthorityBands:
    m = re.search(r"a Claims Executive approves a payable amount up to ₹(?P<ex>[\d,]+)\. A payable amount above "
                  r"₹(?P=ex) and up to ₹(?P<mgr>[\d,]+) is approved by a Claims Manager\.", flat(paragraph_2))
    if not m:
        raise ScheduleParseError("circular 44 paragraph 2 not in the expected form")
    return AuthorityBands(_rupees(m["ex"]), _rupees(m["mgr"]))


def _role(amount: int, bands: AuthorityBands) -> str:
    if amount <= bands.executive:
        return "a Claims Executive"
    if amount <= bands.manager:
        return "a Claims Manager"
    return "the Head of Claims"


def circular_44_reach(cause: str, city: str | None, intimated: date | None, approval: tuple[date, date]) -> str:
    """'sure', 'maybe' or 'no': does circular 44 govern this approval? Paragraph 1 sets the cause, desks and
    intimation window; paragraph 4 (approvals on or after 11 Dec) may reach earlier intimations (review R-02)."""
    if cause not in FLOOD or city not in C44["cities"] or approval[1] < C44["approved_from"]:
        return "no"
    in_scope = intimated is not None and C44["intimated"][0] <= intimated <= C44["intimated"][1]
    before_1_dec = intimated is not None and intimated < C44["intimated"][0]
    if in_scope and approval[0] >= C44["approved_from"]:
        return "sure"
    return "maybe" if in_scope or before_1_dec or intimated is None else "no"


def approval_authorities(amount: int, *, total_loss: bool, sop: AuthorityBands, cause: str, city: str | None,
                         intimated: date | None, approval: tuple[date, date],
                         c44: AuthorityBands | None) -> set[str]:
    """Every role that could hold the authority under a reading that can't be ruled out. One role = an answer.
    ``c44`` is circular 44's printed bands when they could be read; None when they couldn't."""
    if total_loss:
        return {"the Head of Claims"}  # SOP 5, manual 8.3, circular 44 para 3 and the memo all agree
    reach = circular_44_reach(cause, city, intimated, approval)
    bands = c44 or _C44_UNREAD
    if reach == "sure":
        readings = {_role(amount, bands)} | ({_role(amount, sop)} if c44 is None else set())
    elif reach == "maybe":
        readings = {_role(amount, sop), _role(amount, bands)}
    else:
        readings = {_role(amount, sop)}
    if c44 is None and reach != "no":
        readings.add("unverified")
    if cause in FLOOD and city in NR2["cities"] and intimated is not None and intimated >= NR2["intimated_from"]:
        readings.add(_role(amount, NR2["bands"]))
    return readings


# ------------------------------------------------------------------------------------------------ intimation (F1)
def f1_limit(clause_f1: str) -> tuple[int, str]:
    m = re.search(r"must intimate an own-damage claim to LaneSure within (?P<n>\d+) (?P<u>hours|days) of the loss",
                  flat(clause_f1))
    if not m:
        raise ScheduleParseError("clause F1 not in the expected form")
    return int(m["n"]), m["u"]


def intimation_on_time(loss: date, intimated: date, n: int, unit: str) -> bool | None:
    """True, False, or None when calendar dates alone can't decide it. The records hold dates, not clock times, so
    the real gap lies strictly between (days - 1) and (days + 1): on time only if days + 1 <= limit, late only if
    days - 1 >= limit. A 48-hour limit is two days; an intimation two calendar days later is undecided."""
    days = (intimated - loss).days
    if days < 0:
        return None
    limit = Fraction(n, 24) if unit == "hours" else Fraction(n)
    if days + 1 <= limit:
        return True
    if days - 1 >= limit:
        return False
    return None


# ------------------------------------------------------------------------------------------------ cashless network
_DAY = r"\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|December) \d{4}"
_EVENT = re.compile(rf"^From (?P<d>{_DAY}), garage (?P<g>G-\d{{3}}) (?P<name>[^.]+?) (?:is (?P<off>suspended from) the "
                    rf"cashless network|is (?P<back>back in) the cashless network|has (?P<join>joined) the cashless "
                    rf"network)\b")
_CORRECTION = re.compile(rf"^Correction to last week's bulletin: garage (?P<g>G-\d{{3}}) (?P<name>.+?) returned to the "
                         rf"cashless network from (?P<new>{_DAY}), not (?P<old>{_DAY})\.$")


@dataclass(frozen=True)
class NetworkEvent:
    day: date
    cashless: bool
    source: object                # the bulletin line's evidence chunk


@dataclass(frozen=True)
class NetworkStatus:
    cashless: bool | None         # None: the register and bulletins don't settle it
    name: str
    events: tuple[NetworkEvent, ...]   # every change for this garage, in date order
    decided_by: NetworkEvent | None    # the change that sets the state on the day; None = the register row
    why: str = ""


def _day(text: str) -> date:
    from datetime import datetime
    return datetime.strptime(text, "%d %B %Y").date()


def garage_events(garage_id: str, lines: list) -> tuple[list[NetworkEvent], bool]:
    """This garage's network changes from bulletin lines (chunks), with a later correction replacing the date it
    names. The flag is False when a line names this garage and the cashless network in a form not understood."""
    events: list[NetworkEvent] = []
    understood = True
    for chunk in sorted(lines, key=lambda c: (c.valid_from, c.source_id, c.locator)):
        text = flat(chunk.text)
        m, c = _EVENT.match(text), _CORRECTION.match(text)
        if m and m["g"] == garage_id:
            events.append(NetworkEvent(_day(m["d"]), not m["off"], chunk))
        elif c and c["g"] == garage_id:
            old = _day(c["old"])
            hits = [e for e in events if e.day == old and e.cashless]
            if len(hits) != 1:
                understood = False
                continue
            events[events.index(hits[0])] = NetworkEvent(_day(c["new"]), True, chunk)
        elif not m and not c and re.search(rf"\b{garage_id}\b", text):
            understood = False
    return sorted(events, key=lambda e: e.day), understood


def cashless_on(day: date, register_text: str, register_as_of: date, events: list[NetworkEvent]) -> NetworkStatus:
    """Manual 12.1: the register as of its date, changed by the bulletins up to the day asked about. Before the
    register date the state is read back from the bulletin changes, and the replay must end where the register
    does; anything that doesn't fit is None."""
    m = re.fullmatch(r"(?P<g>G-\d{3}) \| (?P<name>[^|]+) \| (?P<city>[^|]+) \| cashless (?P<c>Yes|No) \| network "
                     r"since (?P<y>\d{4})-(?P<m>\d{2})", register_text)
    if not m:
        return NetworkStatus(None, "", tuple(events), None, "register row unreadable")
    name, listed = f"{m['name']}, {m['city']}" if m["city"] not in m["name"] else m["name"], m["c"] == "Yes"
    since = date(int(m["y"]), int(m["m"]), 1)
    before = [e for e in events if e.day <= register_as_of]
    after = [e for e in events if e.day > register_as_of]
    initial = (not before[0].cashless) if before else listed      # the state before the first recorded change
    for run, start_state, end_state in ((before, initial, listed), (after, listed, None)):
        state = start_state
        for e in run:
            if e.cashless == state:
                return NetworkStatus(None, name, tuple(events), None, "two changes in a row point the same way")
            state = e.cashless
        if end_state is not None and state != end_state:
            return NetworkStatus(None, name, tuple(events), None, "bulletins and register disagree")
    applied = [e for e in events if e.day <= day]
    if applied:
        return NetworkStatus(applied[-1].cashless, name, tuple(events), applied[-1])
    if initial and day < since:
        return NetworkStatus(False, name, tuple(events), None, "not yet in the network")
    return NetworkStatus(initial, name, tuple(events), None)
