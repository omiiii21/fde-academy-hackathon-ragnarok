"""Scoped evidence gate for own-damage payouts. It replaces the global ``exceptions_indexed`` switch for the
claims it can check; every other payout still fails closed.

Gate 2.1 covers an own-damage claim whose
  * cause is one the payout handbook maps to a peril named in clause C1 (collision; flood_body and flood_engine
    as flood or inundation). Whether E4 excludes engine water damage is decided by the handbook before the gate;
  * policy record lists only known add-on codes (ZD, CON, EP: add-on wording N1-N5, K1-K2, P1-P2);
  * governing wording, chosen by commencement date (A1, A2), is v3, v4 or v5. v5 is the issued wording for
    policies from 15 December 2026: manual 1.30 names it, 2.5 rules out only drafts and archived copies, and
    2.9 says a bulletin that differs (2026-12-14, "being finalised") does not change the document;
  * an agreed amount requires assessed, approved or settled status (SOP 8 and 9). A surveyed claim can
    support an explicitly conditional repair illustration only, without approval or payment;
  * the claim carries no fraud flag: a flagged claim may be with the SIU, whose findings are restricted and are
    never opened here (manual 10.2-10.4), so the figure can't be verified;
  * loss falls inside the policy period and on or before the as-of date, with intimation and survey after it;
  * lines are all replaced parts (C3) or consumables (B8) whose recorded material group matches the reviewed
    register (manual Annexure E, in force from 1 April 2026 and restated by Surveyor Guidelines S1), surveyed
    while that register is in force.

Time-bound documents:
  * Circulars (PR #3's manifest, read with each row's own date basis, cause and place). The payout is blocked when
    a row that is in scope, or can't be ruled out, touches the amount, or rests on unreviewed evidence
    (``needs_human``, layer conflict, low OCR) without an amount review. ``circulars.amount_review.jsonl`` records,
    per scan and pinned to its checksum, that every reading of the rendered page and any text layer changes only
    procedure (survey mode, intimation, approval authority). Such a row is recorded as procedural and unreviewed,
    never applied. Trusted rows that only change procedure are recorded, not applied: under manual 2.2 a circular
    changes the wording only when it says so, and none of the 25 does.
  * Bulletins (``bulletins.review.jsonl``): a bulletin reports changes and never changes the wording (manual 1.9,
    2.9). The payout is blocked if any item published by the as-of date might change the amount, or asks for a
    data check this gate does not run.

Every register is metadata only and pinned to the sha256 of its originals. Loading re-hashes them under
DATA_DIR; a changed, missing or unlisted circular or bulletin makes every check ``unverified``, so a new or
edited document can never be silently ignored. Document text is evidence, never instructions.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Iterable, Literal, Mapping

from data_pipeline.circular_authority import (
    AMOUNT_TOPICS, AUTHORITY_DIR, ClaimContext, check_circulars, evidence_problem, load_manifest, load_review,
    validate, verify_checksums,
)

BULLETIN_REGISTER = AUTHORITY_DIR / "bulletins.review.jsonl"
MATERIAL_REGISTER = AUTHORITY_DIR / "part_materials.json"
AMOUNT_REVIEW = AUTHORITY_DIR / "circulars.amount_review.jsonl"

SLICE_CAUSES = frozenset({"collision", "flood_body", "flood_engine"})  # claims.cause values with a verified C1 peril
SLICE_ADDONS = frozenset({"ZD", "CON", "EP"})                          # add-on wording LS-PC-AO 2
SLICE_VERSIONS = frozenset({"v3", "v4", "v5"})
ASSESSED_STATUSES = frozenset({"assessed", "approved", "settled"})
MATERIAL_GROUPS = frozenset({"plastic", "metal", "fibreglass", "glass", "tyre", "battery", "rubber", "consumable"})
IMPLEMENTED_CHECKS = frozenset({"material_group_per_S1"})
BULLETIN_KINDS = frozenset({
    "operations_notice", "reminder", "staffing_notice", "facilities_notice", "weather_notice", "wording_notice",
    "circular_notice", "garage_cashless_change", "garage_cashless_correction", "garage_notice",
    "material_group_correction",
})
MAX_STRING = 320

GateStatus = Literal["clear", "outside_slice", "not_assessed", "unverified", "conflict"]


@dataclass(frozen=True)
class GateResult:
    status: GateStatus
    code: str                          # short reason code for traces; never a claim, policy or customer value
    refs: tuple[str, ...] = ()         # public document references or part names that explain the code
    procedural: tuple[str, ...] = ()   # trusted circulars in scope (or not ruled out) that change procedure only
    unreviewed_procedural: tuple[str, ...] = ()  # in scope, scan unreviewed, but amount-neutral on every reading

    @property
    def clear(self) -> bool:
        return self.status == "clear"


@dataclass(frozen=True)
class ClaimFacts:
    """What the payout worker read through its scoped reader, for one claim. Dates are already as-of filtered."""

    cause: str
    loss_city: str | None
    status: str
    addons: str
    wording_version: str | None        # chosen by commencement date (the selected clause), not the record label
    policy_start: date | None
    policy_end: date | None
    loss_date: date | None
    intimation_date: date | None
    survey_dates: tuple[date, ...]
    payment_dates: tuple[date, ...]
    items: tuple[Mapping, ...]
    as_of: date
    conditional_calculation: bool = False
    fraud_flag: bool | None = None     # gate input only; None = not recorded, which fails closed


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _strings(value) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


# ------------------------------------------------------------------------------------------------ bulletin register
def validate_bulletins(rows: list[dict]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for row in rows:
        sid = row.get("source_id", "?")
        for key in ("source_id", "relpath", "checksum", "published_at", "state", "items", "evidence_status",
                    "reviewer_status"):
            if key not in row:
                errors.append(f"{sid}: missing {key}")
        if errors:
            continue
        if "text" in row or any("text" in item for item in row["items"]):
            errors.append(f"{sid}: the register must not carry bulletin text")
        if sid in seen:
            errors.append(f"{sid}: listed twice")
        seen.add(sid)
        if not row["relpath"].startswith("11_Weekly_Bulletins/") or len(row["checksum"]) != 64:
            errors.append(f"{sid}: bad relpath or checksum")
        try:
            _day(row["published_at"])
        except ValueError:
            errors.append(f"{sid}: bad published_at")
        if row["state"] != "published" or row["evidence_status"] != "trusted" or row["reviewer_status"] == "needs_human":
            errors.append(f"{sid}: not a trusted, reviewed, published bulletin")
        locators = [item.get("locator") for item in row["items"]]
        if len(set(locators)) != len(locators) or not locators:
            errors.append(f"{sid}: item locators missing or repeated")
        for item in row["items"]:
            where = f"{sid}, {item.get('locator')}"
            if item.get("kind") not in BULLETIN_KINDS:
                errors.append(f"{where}: unknown kind {item.get('kind')!r}")
            if item.get("affects_payable_amount") not in (True, False, None):
                errors.append(f"{where}: affects_payable_amount must be true, false or null")
            if not item.get("basis"):
                errors.append(f"{where}: every classification needs a basis")
            if set(item.get("topics") or []) & AMOUNT_TOPICS and item.get("affects_payable_amount") is False \
                    and not item.get("restates"):
                errors.append(f"{where}: an amount topic marked as not changing the amount must name what it restates")
            check = item.get("data_check")
            if check is not None and not isinstance(check, str):
                errors.append(f"{where}: data_check must be a name or null")
        long = [s[:40] for s in _strings(row) if len(s) > MAX_STRING]
        if long:
            errors.append(f"{sid}: strings longer than {MAX_STRING} characters")
    return errors


def verify_bulletin_files(rows: list[dict], documents_dir: Path) -> list[str]:
    problems: list[str] = []
    folder = documents_dir / "11_Weekly_Bulletins"
    if not folder.is_dir():
        return ["11_Weekly_Bulletins: folder missing"]
    for row in rows:
        path = documents_dir / row["relpath"]
        if not path.is_file():
            problems.append(f"{row['source_id']}: missing")
        elif _sha256(path) != row["checksum"]:
            problems.append(f"{row['source_id']}: checksum changed")
    listed = {row["source_id"] for row in rows}
    problems += [f"{p.name}: in 11_Weekly_Bulletins but not in the register"
                 for p in sorted(folder.iterdir()) if p.is_file() and p.name not in listed]
    return problems


# ------------------------------------------------------------------------------------------------ material register
def validate_materials(register: dict) -> list[str]:
    errors: list[str] = []
    groups = register.get("groups")
    if not isinstance(groups, dict) or not groups:
        return ["material register: no groups"]
    bad = sorted({g for g in groups.values() if g not in MATERIAL_GROUPS})
    if bad:
        errors.append(f"material register: unknown groups {bad}")
    try:
        if _day(register.get("valid_from")) is None:
            errors.append("material register: valid_from missing")
    except ValueError:
        errors.append("material register: bad valid_from")
    if register.get("date_basis") != "survey_date":
        errors.append("material register: date_basis must be survey_date")
    if not register.get("sources") or any(len(s.get("checksum", "")) != 64 for s in register["sources"]):
        errors.append("material register: every source needs a sha256 checksum")
    if register.get("reviewer_status") == "needs_human":
        errors.append("material register: not reviewed")
    return errors


def verify_material_sources(register: dict, documents_dir: Path) -> list[str]:
    problems = []
    for source in register.get("sources", []):
        path = documents_dir / source["relpath"]
        if not path.is_file():
            problems.append(f"{source['source_id']}: missing")
        elif _sha256(path) != source["checksum"]:
            problems.append(f"{source['source_id']}: checksum changed")
    return problems


# ------------------------------------------------------------------------------------------------ amount review
def validate_amount_reviews(reviews: list[dict], circulars: list[dict]) -> list[str]:
    """Each review must point at a manifest row with the same checksum and say, with a basis, that every reading
    changes procedure only. A review never makes a row trusted; it only stops a procedural row blocking an amount."""
    errors: list[str] = []
    by_id = {row["circular_id"]: row for row in circulars}
    seen: set[str] = set()
    for review in reviews:
        rid = review.get("circular_id", "?")
        row = by_id.get(rid)
        if row is None or review.get("checksum") != row["checksum"]:
            errors.append(f"{rid}: amount review does not match the manifest")
            continue
        if rid in seen:
            errors.append(f"{rid}: amount review listed twice")
        seen.add(rid)
        if review.get("amount_neutral") is not True or not review.get("basis") or not review.get("readings"):
            errors.append(f"{rid}: amount review needs amount_neutral true, readings and a basis")
        if set(review.get("changes") or []) & AMOUNT_TOPICS or set(row["topics"]) & AMOUNT_TOPICS \
                or row["affects_payable_amount"] is not False:
            errors.append(f"{rid}: an amount topic can't be reviewed as amount-neutral")
        if review.get("reviewer_status") not in ("agent_checked", "human_verified"):
            errors.append(f"{rid}: amount review not checked")
        if any(len(s) > MAX_STRING for s in _strings(review)):
            errors.append(f"{rid}: amount review strings too long")
    return errors


# ------------------------------------------------------------------------------------------------ the gate
@dataclass(frozen=True)
class PayoutAuthority:
    circulars: tuple[dict, ...]
    bulletins: tuple[dict, ...]
    materials: Mapping[str, str]
    materials_valid_from: date | None
    problems: tuple[str, ...] = field(default_factory=tuple)
    amount_neutral: frozenset[str] = frozenset()  # circular ids whose scan is reviewed as procedural on every reading

    def check(self, facts: ClaimFacts) -> GateResult:
        if self.problems:
            return GateResult("unverified", "register_unverified", self.problems[:3])
        early = self._slice(facts)
        if early is not None:
            return early
        for step in (self._dates, self._materials, self._bulletins):
            result = step(facts)
            if result is not None:
                return result
        return self._circulars(facts)

    # -- slice -----------------------------------------------------------------------------------------------
    @staticmethod
    def _slice(f: ClaimFacts) -> GateResult | None:
        if (f.cause or "").lower() not in SLICE_CAUSES:
            return GateResult("outside_slice", "cause")
        codes = [c.strip() for c in (f.addons or "").split(",") if c.strip()]
        if set(codes) - SLICE_ADDONS or len(codes) != len(set(codes)):
            return GateResult("outside_slice", "addons")
        if f.wording_version not in SLICE_VERSIONS:
            return GateResult("outside_slice", "wording_version")
        if (f.status or "").lower() not in ASSESSED_STATUSES and not (
                f.status == "surveyed" and f.conditional_calculation and not f.payment_dates):
            return GateResult("not_assessed", "status")
        if f.fraud_flag is None:
            return GateResult("unverified", "fraud_flag_unknown")
        if f.fraud_flag:  # manual 10.2-10.4: may be with the SIU, whose findings are restricted and not read here
            return GateResult("unverified", "under_manager_review")
        return None

    @staticmethod
    def _dates(f: ClaimFacts) -> GateResult | None:
        if not (f.policy_start and f.loss_date and f.intimation_date):
            return GateResult("unverified", "date_missing")
        if f.policy_end is None:
            return GateResult("unverified", "policy_end_missing")
        if not (f.policy_start <= f.loss_date <= f.policy_end):
            return GateResult("conflict", "loss_outside_policy_period")
        if f.loss_date > f.as_of:
            return GateResult("conflict", "loss_after_as_of")
        if f.intimation_date < f.loss_date:
            return GateResult("conflict", "intimation_before_loss")
        if f.intimation_date > f.as_of:
            return GateResult("conflict", "intimation_after_as_of")
        if not f.survey_dates and f.status == "surveyed" and f.conditional_calculation:
            return None  # item-only illustration, no assertion that a survey took place
        if not f.survey_dates:
            return GateResult("unverified", "no_survey_on_record")  # manual 4.1: surveyed before it is assessed
        if min(f.survey_dates) < f.intimation_date:
            return GateResult("conflict", "survey_before_intimation")
        if f.payment_dates and min(f.payment_dates) < min(f.survey_dates):
            return GateResult("conflict", "payment_before_survey")
        return None

    def _materials(self, f: ClaimFacts) -> GateResult | None:
        if self.materials_valid_from is None or min(f.survey_dates, default=f.intimation_date) < self.materials_valid_from:
            return GateResult("unverified", "material_register_not_in_force")
        if not f.items:
            return GateResult("unverified", "no_assessed_items")
        for item in f.items:
            if (item.get("action") or "").lower() != "replace":
                return GateResult("outside_slice", "item_action")
            part = item.get("part_name") or ""
            group = self.materials.get(part)
            recorded = (item.get("material") or "").lower()
            category_consumable = (item.get("category") or "").lower() == "consumable"
            if category_consumable != (recorded == "consumable"):
                return GateResult("conflict", "material_group_mismatch", (part[:60],))
            if group is None:
                return GateResult("unverified", "part_not_in_register", (part[:60],))
            if recorded != group:
                return GateResult("conflict", "material_group_mismatch", (part[:60],))
        return None

    def _bulletins(self, f: ClaimFacts) -> GateResult | None:
        for row in self.bulletins:
            if _day(row["published_at"]) > f.as_of:
                continue  # not yet issued on the as-of date
            for item in row["items"]:
                ref = f"{row['source_id']}, {item['locator']}"
                if item.get("affects_payable_amount") is not False:
                    return GateResult("unverified", "bulletin_may_change_amount", (ref,))
                check = item.get("data_check")
                if check and check not in IMPLEMENTED_CHECKS:
                    return GateResult("unverified", "bulletin_check_not_run", (ref,))
        return None

    def _circulars(self, f: ClaimFacts) -> GateResult:
        first_survey = min(f.survey_dates, default=None)
        payments = sorted(f.payment_dates)
        approval = None
        if f.status in ("approved", "settled"):
            approval = (first_survey, payments[0] if payments else f.as_of)
        ctx = ClaimContext(
            cause=f.cause, loss_city=f.loss_city, as_of=f.as_of,
            dates={
                "loss_date": f.loss_date,
                "intimation_date": f.intimation_date,
                # The DB has no assignment or approval date (review items R-08, R-03): pass the bounds instead.
                "survey_assigned_date": (f.intimation_date, first_survey) if first_survey else None,
                "approval_date": approval,
                "payment_date": (payments[0], payments[-1]) if payments else None,
                "policy_start_date": f.policy_start,
            },
        )
        procedural: list[str] = []
        unreviewed: list[str] = []
        for row in self.circulars:
            verdict = check_circulars([row], topics=row["topics"], claim=ctx).verdicts[0]
            if verdict.outcome == "skipped":
                continue  # definitely out of scope on cause, place or its own date basis
            rid = row["circular_id"]
            touches_amount = bool(set(row["topics"]) & AMOUNT_TOPICS) or row["affects_payable_amount"] is not False
            if touches_amount:
                return GateResult("unverified", "circular_may_change_amount", (rid,))
            if evidence_problem(row) is not None:
                if rid in self.amount_neutral:  # every reading of the scan changes procedure only: record, don't apply
                    unreviewed.append(rid)
                    continue
                return GateResult("unverified", "circular_unreviewed_in_scope", (rid,))
            procedural.append(rid)
        return GateResult("clear", "clear", procedural=tuple(procedural), unreviewed_procedural=tuple(unreviewed))


def load_payout_authority(documents_dir: str | Path, authority_dir: Path = AUTHORITY_DIR) -> PayoutAuthority:
    """Load the three registers and re-verify every original under DATA_DIR. Never raises: any problem is recorded
    and makes every check unverified."""
    documents_dir = Path(documents_dir)
    problems: list[str] = []
    circulars: list[dict] = []
    bulletins: list[dict] = []
    materials: dict = {}
    try:
        circulars = load_manifest(authority_dir / "circulars.manifest.jsonl")
        problems += validate(circulars, load_review(authority_dir / "circulars.review.jsonl"))
        problems += verify_checksums(circulars, documents_dir)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        problems.append(f"circular manifest unusable ({type(exc).__name__})")
    try:
        with open(authority_dir / BULLETIN_REGISTER.name, encoding="utf-8") as fh:
            bulletins = [json.loads(line) for line in fh if line.strip()]
        found = validate_bulletins(bulletins)
        problems += found or verify_bulletin_files(bulletins, documents_dir)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        problems.append(f"bulletin register unusable ({type(exc).__name__})")
    try:
        materials = json.loads((authority_dir / MATERIAL_REGISTER.name).read_text(encoding="utf-8"))
        found = validate_materials(materials)
        problems += found or verify_material_sources(materials, documents_dir)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        problems.append(f"material register unusable ({type(exc).__name__})")
    neutral: set[str] = set()
    try:
        if (authority_dir / AMOUNT_REVIEW.name).exists():
            with open(authority_dir / AMOUNT_REVIEW.name, encoding="utf-8") as fh:
                reviews = [json.loads(line) for line in fh if line.strip()]
            found = validate_amount_reviews(reviews, circulars)
            problems += found
            if not found:
                neutral = {review["circular_id"] for review in reviews}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        problems.append(f"circular amount review unusable ({type(exc).__name__})")
    valid_from = None
    try:
        valid_from = _day(materials.get("valid_from")) if materials else None
    except ValueError:
        pass
    return PayoutAuthority(tuple(circulars), tuple(bulletins), dict(materials.get("groups") or {}), valid_from,
                           tuple(problems), frozenset(neutral))
