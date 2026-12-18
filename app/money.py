"""Deterministic INR arithmetic for own-damage payouts. No model ever does this math.

Rates are parsed from the exact cited schedule text; any line the parser does not recognise makes the whole
schedule unreadable (fail closed) rather than half-parsed. Arithmetic uses Decimal on integer-rupee inputs
and rounds once, at the end, as the governing clause says (C8: nearest rupee, never less than zero).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal


class ScheduleParseError(ValueError):
    pass


class UnsupportedClaim(ValueError):
    """The claim is outside what this handbook version computes. The worker fails closed, never guesses."""


_PCT = r"(?P<rate>\d{1,3}%|Nil)"
_GROUPS: tuple[tuple[str, frozenset[str]], ...] = (
    ("fibreglass", frozenset({"fibreglass"})),
    ("plastic", frozenset({"plastic", "rubber", "nylon"})),
    ("tyre", frozenset({"tyre", "tube", "battery"})),
    ("glass", frozenset({"glass"})),
)


def _rate(token: str) -> Decimal:
    return Decimal(0) if token == "Nil" else Decimal(token.rstrip("%")) / Decimal(100)


@dataclass(frozen=True)
class DepreciationTable:
    by_material: dict[str, Decimal]
    metal_bands: tuple[tuple[int | None, Decimal], ...]  # (max completed months inclusive, rate); None = no limit

    def rate_for(self, material: str, vehicle_age_months: int | None) -> Decimal:
        material = material.lower()
        if material == "metal":
            if vehicle_age_months is None:
                raise UnsupportedClaim("metal depreciation needs the vehicle age")
            for upper, rate in self.metal_bands:
                if upper is None or vehicle_age_months <= upper:
                    return rate
            raise ScheduleParseError("metal bands do not cover this age")
        if material not in self.by_material:
            raise UnsupportedClaim(f"no Schedule A group for material '{material}'")
        return self.by_material[material]


def _months(n: str, unit: str) -> int:
    return int(n) * (12 if unit.startswith("year") else 1)


def parse_schedule_a(text: str) -> DepreciationTable:
    by_material: dict[str, Decimal] = {}
    bands: list[tuple[int | None, Decimal]] = []
    for line in (ln.strip() for ln in text.splitlines()):
        if not line or line.startswith(("Schedule A", "Part group", "Vehicle age")) or line.startswith("Metal parts"):
            continue
        m = re.fullmatch(rf"(?P<label>[A-Za-z ,]+?)\s+{_PCT}", line)
        band = re.fullmatch(r"(?:Not exceeding|Exceeding \d+ (?:months?|years?), not exceeding) (?P<n>\d+) (?P<u>months?|years?)\s+(?P<rate>\d{1,3}%)", line)
        open_band = re.fullmatch(r"Exceeding \d+ (?:months?|years?)\s+(?P<rate>\d{1,3}%)", line)
        if band:
            bands.append((_months(band["n"], band["u"]), _rate(band["rate"])))
        elif open_band:
            bands.append((None, _rate(open_band["rate"])))
        elif m:
            label = m["label"].lower()
            group = next((materials for key, materials in _GROUPS if key in label), None)
            if group is None:
                raise ScheduleParseError(f"unrecognised Schedule A group: {m['label']}")
            for material in group:
                if material in by_material:
                    raise ScheduleParseError("material listed twice")
                by_material[material] = _rate(m["rate"])
        else:
            raise ScheduleParseError(f"unrecognised Schedule A line: {line[:60]}")
    if set(by_material) != {"plastic", "rubber", "nylon", "fibreglass", "glass", "tyre", "tube", "battery"}:
        raise ScheduleParseError("Schedule A is missing a part group")
    if not bands or bands[-1][0] is not None:
        raise ScheduleParseError("Schedule A metal bands are incomplete")
    uppers = [u for u, _ in bands[:-1]]
    if uppers != sorted(uppers):
        raise ScheduleParseError("Schedule A metal bands are out of order")
    return DepreciationTable(by_material, tuple(bands))


@dataclass(frozen=True)
class DeductibleTable:
    bands: tuple[tuple[int | None, int], ...]  # (max engine cc inclusive, rupees); None = above the last limit

    def for_engine(self, engine_cc: int) -> int:
        for upper, amount in self.bands:
            if upper is None or engine_cc <= upper:
                return amount
        raise ScheduleParseError("deductible bands do not cover this engine")


def _int(s: str) -> int:
    return int(s.replace(",", ""))


def parse_schedule_b(text: str) -> DeductibleTable:
    bands: list[tuple[int | None, int]] = []
    for line in (ln.strip() for ln in text.splitlines()):
        if not line or line.startswith(("Schedule B", "Engine capacity")):
            continue
        up = re.fullmatch(r"Up to and including (?P<cc>[\d,]+) cc\s+₹(?P<amt>[\d,]+)", line)
        above = re.fullmatch(r"Above (?P<cc>[\d,]+) cc\s+₹(?P<amt>[\d,]+)", line)
        if up:
            bands.append((_int(up["cc"]), _int(up["amt"])))
        elif above:
            bands.append((None, _int(above["amt"])))
        else:
            raise ScheduleParseError(f"unrecognised Schedule B line: {line[:60]}")
    if len(bands) < 2 or bands[-1][0] is not None:
        raise ScheduleParseError("Schedule B is incomplete")
    return DeductibleTable(tuple(bands))


def completed_months(start: date, end: date) -> int:
    if end < start:
        raise UnsupportedClaim("loss date is before first registration")
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    return months


@dataclass(frozen=True)
class LineResult:
    item_id: int
    material: str
    part_cost: int
    rate: Decimal
    part_after_depreciation: Decimal
    labour: int


@dataclass(frozen=True)
class PayoutBreakdown:
    lines: tuple[LineResult, ...]
    parts_after_depreciation: Decimal
    labour: int
    compulsory_deductible: int
    voluntary_deductible: int
    payable: int  # rupees, rounded once at the end
    unrounded: Decimal = Decimal(0)  # the C8 result before rounding and the zero floor
    consumables_claimed: int = 0     # consumable lines as assessed, before any C4 / C4A rule
    consumables_paid: int = 0        # what C4 / C4A allow into the C8 sum
    nil_depreciation: bool = False   # add-on N1 applied (tyres, tubes and batteries still depreciated, N2)

    @property
    def gross_repair_cost(self) -> int:
        return sum(line.part_cost + line.labour for line in self.lines) + self.consumables_claimed

    @property
    def half_rupee_tie(self) -> bool:
        """C8 says 'rounded to the nearest rupee' but not which way an exact half goes."""
        return self.unrounded > 0 and self.unrounded % 1 == Decimal("0.5")


NIL_DEP_STILL_DEPRECIATED = frozenset({"tyre", "tube", "battery"})  # add-on wording N2
ConsumablesRule = Literal["unsupported", "excluded", "covered"]


def is_consumable(item: dict) -> bool:
    """A consumable line (B8). Material and category must agree, or the line is unreadable."""
    material = (item.get("material") or "").lower() == "consumable"
    category = (item.get("category") or "").lower() == "consumable"
    if material != category:
        raise UnsupportedClaim("a consumable line is recorded inconsistently")
    return material


def compute_repair_payout(
    items: list[dict], *, depreciation: DepreciationTable, vehicle_age_months: int,
    compulsory_deductible: int, voluntary_deductible: int, nil_depreciation: bool = False,
    consumables: ConsumablesRule = "unsupported", consumables_cap: int | None = None,
) -> PayoutBreakdown:
    """Clause C8 order: parts less depreciation; plus labour; plus consumables where C4 allows them; less the
    compulsory deductible; less the voluntary deductible; round once to the nearest rupee; never below zero.

    nil_depreciation: add-on N1 is in force for this claim (N3 already checked by the caller); N2 keeps Schedule A
      on tyres, tubes and batteries. N5: both deductibles still apply.
    consumables: "unsupported" (the default) refuses any consumable line; "excluded" applies C4 (no Consumables
      add-on: nothing paid for them); "covered" applies C4A of the governing wording, with consumables_cap the
      per-claim limit parsed from that clause (None = "in full")."""
    if not items:
        raise UnsupportedClaim("no assessed items")
    lines: list[LineResult] = []
    consumables_claimed = 0
    for item in items:
        if (item.get("action") or "").lower() != "replace":
            raise UnsupportedClaim("only replaced parts are supported")
        part_cost, labour = item.get("part_cost"), item.get("labour_cost")
        if not isinstance(part_cost, int) or not isinstance(labour, int) or part_cost < 0 or labour < 0:
            raise UnsupportedClaim("item amounts missing or invalid")
        if is_consumable(item):
            if consumables == "unsupported":
                raise UnsupportedClaim("consumables need the add-on rules")
            if labour:  # C4 / C4A speak of the consumables themselves; labour on such a line is not defined
                raise UnsupportedClaim("a consumable line carries labour")
            consumables_claimed += part_cost
            continue
        material = (item.get("material") or "").lower()
        rate = depreciation.rate_for(material, vehicle_age_months)
        if nil_depreciation and material not in NIL_DEP_STILL_DEPRECIATED:
            rate = Decimal(0)
        after = Decimal(part_cost) * (Decimal(1) - rate)
        lines.append(LineResult(int(item["item_id"]), material, part_cost, rate, after, labour))
    if consumables == "covered":
        consumables_paid = consumables_claimed if consumables_cap is None else min(consumables_claimed, consumables_cap)
    else:
        consumables_paid = 0
    parts = sum((ln.part_after_depreciation for ln in lines), Decimal(0))
    labour_total = sum(ln.labour for ln in lines)
    raw = (parts + Decimal(labour_total) + Decimal(consumables_paid)
           - Decimal(compulsory_deductible) - Decimal(voluntary_deductible))
    payable = max(int(raw.quantize(Decimal(1), rounding=ROUND_HALF_UP)), 0)
    return PayoutBreakdown(tuple(lines), parts, labour_total, compulsory_deductible, voluntary_deductible, payable,
                           raw, consumables_claimed, consumables_paid, nil_depreciation)


# ------------------------------------------------------------------------------------------------ clause parsers
def _flat(text: str) -> str:
    return " ".join(text.split())


def parse_c4a_cap(text: str) -> int | None:
    """Per-claim consumables limit from clause C4A of the governing wording: None for "in full" (v3, v4), or the
    rupee limit (v5: "up to ₹5,000 per claim"). Anything else is unreadable: never a guessed limit."""
    flat = _flat(text)
    if re.search(r"\bpays for consumables used in an admissible repair in full\.", flat):
        return None
    m = re.search(r"\bpays for consumables used in an admissible repair up to ₹(?P<amt>[\d,]+) per claim\.", flat)
    if m:
        return _int(m["amt"])
    raise ScheduleParseError("clause C4A does not state a readable consumables limit")


@dataclass(frozen=True)
class TotalLossRule:
    share: Decimal  # C7: the claim is a constructive total loss when the cost EXCEEDS this share of the IDV


def parse_c7(text: str) -> TotalLossRule:
    """Clause C7: the threshold, what is compared (all parts, consumables and labour before depreciation), the
    operator ("exceeds", so exactly the threshold stays on a repair basis) and the settlement (IDV less both
    deductibles, salvage to LaneSure). Any other wording is unreadable."""
    flat = _flat(text)
    m = re.search(
        r"\bestimated cost of repair, meaning all parts, consumables and labour before depreciation, exceeds "
        r"(?P<pct>\d{1,2})% of the IDV, the claim is settled as a constructive total loss\. LaneSure pays the IDV "
        r"less the compulsory and voluntary deductibles, and the salvage passes to LaneSure\.", flat)
    if not m:
        raise ScheduleParseError("clause C7 is not in the expected form")
    return TotalLossRule(Decimal(m["pct"]) / Decimal(100))


def exceeds_total_loss_share(cost_before_depreciation: int, idv: int, rule: TotalLossRule) -> bool:
    """Strictly greater, as C7 says "exceeds". Exact Decimal comparison, no rounding."""
    if idv <= 0:
        raise UnsupportedClaim("IDV missing or invalid")
    return Decimal(cost_before_depreciation) > rule.share * Decimal(idv)


def constructive_total_loss_payout(idv: int, compulsory_deductible: int, voluntary_deductible: int) -> int:
    """C7: the IDV less the compulsory and voluntary deductibles. Salvage passes to LaneSure, so its value is not
    deducted. Never below zero."""
    if idv <= 0:
        raise UnsupportedClaim("IDV missing or invalid")
    return max(idv - compulsory_deductible - voluntary_deductible, 0)


def format_inr(amount: int | Decimal) -> str:
    """₹ with Indian digit grouping: 150000 -> ₹1,50,000."""
    value = int(Decimal(amount).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    sign, digits = ("-", str(-value)) if value < 0 else ("", str(value))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups + [tail])
    return f"{sign}₹{digits}"


def format_pct(rate: Decimal) -> str:
    return "Nil" if rate == 0 else f"{(rate * 100).normalize():f}%"
