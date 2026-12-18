"""Circular authority manifest: load, validate, verify, and decide which circulars can touch one claim step.

The manifest (``authority/circulars.manifest.jsonl``) is metadata only. It holds no circular text: the Data
extractor reads text from the hashed original, and for a ``layer_conflict`` row only from the layers that are not
listed in ``excluded_layers``. Circular text is evidence, never instructions.

Row field names follow ``EvidenceChunk`` in the /ask slice (PR #2, ``app/evidence.py``) where one exists, so
``to_evidence_chunk_kwargs`` can feed an ``EvidenceStore`` directly. The extra fields carry what an
``EvidenceChunk`` cannot: which date a circular keys on (``date_basis``), extra and ambiguous date conditions,
partial supersession, review state and explicit unknowns.

``check_circulars`` fails closed. A row it cannot rule out (unknown date, cause or place; unreviewed or
conflicting evidence; an ambiguous condition) makes the whole result ``unverified``, never ``none``.

Standard library only. Run ``python app/data_pipeline/circular_authority.py`` for the checks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Iterable, Literal, Mapping, Union

AUTHORITY_DIR = Path(__file__).with_name("authority")
MANIFEST_PATH = AUTHORITY_DIR / "circulars.manifest.jsonl"
REVIEW_PATH = AUTHORITY_DIR / "circulars.review.jsonl"
SCENARIO_DATE = date(2026, 12, 18)
EXPECTED_ROWS = 25

# Same names as PAYOUT_TOPICS in PR #2's payout handbook: the topics that change the clause C8 amount.
AMOUNT_TOPICS = frozenset({"depreciation", "deductible", "payout", "consumables", "total_loss"})
TOPICS = AMOUNT_TOPICS | {
    "approval_authority", "approval_records", "discharge_voucher", "documents", "flood_operations", "fraud",
    "garage_network", "helpline", "intimation", "payment_kyc", "photo_assessment", "staffing", "survey_assignment",
    "towing", "weather_notice", "wording_version",
}
DATE_BASES = ("loss_date", "intimation_date", "survey_assigned_date", "approval_date", "payment_date",
              "policy_start_date", "leave_date", "as_of")
STATES = ("published", "draft", "under_review", "withdrawn", "superseded", "archive", "unknown")
EVIDENCE_STATUSES = ("trusted", "quarantined", "layer_conflict", "unreadable", "unknown")
EXTRACTION_METHODS = ("text", "table", "ocr", "transcript", "unknown")
ACCESS = ("all_roles", "staff", "manager_only", "restricted")
REVIEWER_STATUSES = ("agent_checked", "needs_human", "human_verified")
STATUS_AS_OF = ("in_force", "lapsed", "withdrawn", "informational", "not_yet_effective")
EXCLUDING_FLAGS = frozenset({"suspicious_instruction", "layer_conflict", "low_ocr", "superseded", "draft",
                             "unofficial", "withdrawn", "unreadable"})  # same set as PR #2 app/evidence.py
MIN_OCR_CONFIDENCE = 0.90                                          # same threshold as PR #2 app/evidence.py
# Claim causes as stored in claims.cause, for each cause a circular names.
CAUSES = {
    "collision": frozenset({"collision"}),
    "flood": frozenset({"flood_body", "flood_engine"}),
    "heavy_rainfall": frozenset({"flood_body", "flood_engine"}),
    "heavy_rainfall_or_flood": frozenset({"flood_body", "flood_engine"}),
}
REGIONS = {"West-3": ("Pune", "Kolhapur", "Satara"),                 # manual 1.23
           "North-2": ("Delhi", "Gurugram", "Noida", "Ghaziabad")}   # manual 1.24
MAX_STRING = 320  # no field may hold more than a short label or note: the manifest never carries circular text

# EvidenceChunk fields in PR #2 at ac285c72 (app/evidence.py). Pinned so a drift is caught by the tests.
EVIDENCE_CHUNK_FIELDS = (
    "source_id", "locator", "text", "family", "version", "authority", "state", "valid_from", "valid_to",
    "applies_by", "access", "extraction_method", "evidence_status", "confidence", "flags", "topics", "checksum",
    "region", "cause",
)
REQUIRED = (
    "source_id", "relpath", "checksum", "bytes", "pages", "family", "authority", "version", "state", "circular_id",
    "subject", "addressees", "issuer", "published_at", "effective_from", "valid_from", "valid_to", "date_basis",
    "date_basis_source", "extra_conditions", "ambiguous_conditions", "jurisdiction", "cause", "cause_db_values",
    "scope", "topics", "affects_payable_amount", "affects_payable_amount_basis", "locator",
    "operative_paragraphs", "supersedes", "superseded_for", "withdraws", "withdrawn_by", "withdrawal_effective",
    "lapses_on", "status_as_of", "restates", "references", "corroborated_by", "extraction_method", "confidence",
    "evidence_status", "excluded_layers", "extraction_check", "access", "access_basis", "flags",
    "reviewer_status", "reviewer", "review_ids", "unknowns",
)

# A claim date is a known day, a (earliest, latest) range when only bounds are recorded, or None when unknown.
DateLike = Union[date, tuple[date, date], None]
Window = Literal["in", "out", "unknown"]


# ------------------------------------------------------------------------------------------------ loading
def load_jsonl(path: Path | str = MANIFEST_PATH) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def load_manifest(path: Path | str = MANIFEST_PATH) -> list[dict]:
    return load_jsonl(path)


def load_review(path: Path | str = REVIEW_PATH) -> list[dict]:
    return load_jsonl(path)


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


# ------------------------------------------------------------------------------------------------ validation
def _strings(value) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def validate(rows: list[dict], review: list[dict] | None = None, *, expected_rows: int | None = EXPECTED_ROWS) -> list[str]:
    """Return every schema or consistency problem; an empty list means the manifest is usable."""
    errors: list[str] = []
    if expected_rows is not None and len(rows) != expected_rows:
        errors.append(f"expected {expected_rows} rows, found {len(rows)}")
    by_id: dict[str, dict] = {}
    for row in rows:
        rid = row.get("circular_id", "?")
        missing = [k for k in REQUIRED if k not in row]
        if missing:
            errors.append(f"{rid}: missing {missing}")
            continue
        if "text" in row:
            errors.append(f"{rid}: manifest rows must not carry circular text")
        if rid in by_id:
            errors.append(f"{rid}: duplicate circular_id")
        by_id[rid] = row
        if row["version"] != rid or row["family"] != "circular" or row["authority"] != "circular":
            errors.append(f"{rid}: family/authority/version must be circular/circular/<circular_id>")
        if len(row["checksum"]) != 64 or any(c not in "0123456789abcdef" for c in row["checksum"]):
            errors.append(f"{rid}: checksum is not a sha256 hex digest")
        for key, allowed in (("state", STATES), ("evidence_status", EVIDENCE_STATUSES), ("date_basis", DATE_BASES),
                             ("extraction_method", EXTRACTION_METHODS), ("access", ACCESS),
                             ("reviewer_status", REVIEWER_STATUSES), ("status_as_of", STATUS_AS_OF)):
            if row[key] not in allowed:
                errors.append(f"{rid}: {key}={row[key]!r} not in {allowed}")
        if not row["topics"] or set(row["topics"]) - TOPICS:
            errors.append(f"{rid}: topics must be non-empty and from TOPICS, got {row['topics']}")
        if row["cause"] is not None and row["cause"] not in CAUSES:
            errors.append(f"{rid}: unknown cause {row['cause']!r}")
        if row["affects_payable_amount"] not in (True, False, None):
            errors.append(f"{rid}: affects_payable_amount must be true, false or null")
        try:
            start, end = _day(row["valid_from"]), _day(row["valid_to"])
            for key in ("published_at", "effective_from", "withdrawal_effective", "lapses_on"):
                _day(row[key])
            if start and end and end < start:
                errors.append(f"{rid}: valid_to before valid_from")
            for cond in row["extra_conditions"]:
                if cond["basis"] not in DATE_BASES:
                    errors.append(f"{rid}: extra condition basis {cond['basis']!r}")
                _day(cond.get("from")), _day(cond.get("to"))
            for amb in row["ambiguous_conditions"]:
                for cond in amb["conditions"]:
                    if cond["basis"] not in DATE_BASES:
                        errors.append(f"{rid}: ambiguous condition basis {cond['basis']!r}")
                    _day(cond.get("from")), _day(cond.get("to"))
            for sup in row["superseded_for"]:
                _day(sup["from"])
                if sup["basis"] not in DATE_BASES:
                    errors.append(f"{rid}: superseded_for basis {sup['basis']!r}")
        except (ValueError, KeyError, TypeError) as exc:
            errors.append(f"{rid}: bad date or condition ({exc})")
        if row["evidence_status"] == "layer_conflict" and not row["excluded_layers"]:
            errors.append(f"{rid}: a layer_conflict row must name the excluded layer")
        if row["extraction_method"] in ("ocr", "transcript") and row["confidence"] is None:
            errors.append(f"{rid}: OCR rows need a confidence")
        if row["evidence_status"] != "trusted" and row["reviewer_status"] == "agent_checked":
            errors.append(f"{rid}: untrusted evidence cannot be marked agent_checked")
        if row["withdrawn_by"] and (not row["withdrawal_effective"] or not row["valid_to"]
                                    or _day(row["valid_to"]) >= _day(row["withdrawal_effective"])):
            errors.append(f"{rid}: a withdrawn circular needs valid_to before withdrawal_effective")
        if not isinstance(row["unknowns"], list):
            errors.append(f"{rid}: unknowns must be a list (empty when nothing is unknown)")
        long = [s[:40] for s in _strings(row) if len(s) > MAX_STRING]
        if long:
            errors.append(f"{rid}: strings longer than {MAX_STRING} characters: {long}")
    for rid, row in by_id.items():  # withdrawal links must be reciprocal
        for target in row.get("withdraws", []):
            if target in by_id and rid not in by_id[target].get("withdrawn_by", []):
                errors.append(f"{rid} withdraws {target} but {target} does not list it in withdrawn_by")
        for source in row.get("withdrawn_by", []):
            if source not in by_id or rid not in by_id[source].get("withdraws", []):
                errors.append(f"{rid} is withdrawn_by {source} but that row does not list it in withdraws")
        for sup in row.get("superseded_for", []):
            if sup["by"] not in by_id:
                errors.append(f"{rid}: superseded_for points at {sup['by']}, which is not in the manifest")
    if review is not None:
        ids = {item.get("id") for item in review}
        for item in review:
            for key in ("id", "source", "locator", "problem", "kind", "disposition", "reviewer", "note"):
                if key not in item:
                    errors.append(f"review {item.get('id', '?')}: missing {key}")
        for rid, row in by_id.items():
            for ref in row.get("review_ids", []):
                if ref not in ids:
                    errors.append(f"{rid}: review id {ref} not in the review file")
        long = [s[:40] for s in _strings(review) if len(s) > MAX_STRING * 2]
        if long:
            errors.append(f"review notes longer than {MAX_STRING * 2} characters: {long}")
    return errors


def verify_checksums(rows: list[dict], documents_dir: Path | str) -> list[str]:
    """Compare each original's sha256 with the manifest. Reads files only; never writes."""
    problems = []
    for row in rows:
        path = Path(documents_dir) / row["relpath"]
        if not path.is_file():
            problems.append(f"{row['source_id']}: missing")
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != row["checksum"]:
            problems.append(f"{row['source_id']}: checksum changed")
    listed = {row["source_id"] for row in rows}
    folder = Path(documents_dir) / "10_Circulars"
    if folder.is_dir():
        problems += [f"{p.name}: in 10_Circulars but not in the manifest"
                     for p in sorted(folder.glob("*.pdf")) if p.name not in listed]
    return problems


# ------------------------------------------------------------------------------------------------ EvidenceStore bridge
def to_evidence_chunk_kwargs(row: dict, text: str = "") -> dict:
    """Keyword arguments for PR #2's EvidenceChunk. ``text`` stays empty unless the Data extractor supplies it
    from the hashed original (printed layer only for layer_conflict rows); exception checks do not read it."""
    basis = row["date_basis"]
    flags = list(row["flags"])
    if row["reviewer_status"] == "needs_human" and "needs_human" not in flags:
        flags.append("needs_human")
    return {
        "source_id": row["source_id"], "locator": row["locator"], "text": text, "family": "circular",
        "version": row["circular_id"], "authority": "circular", "state": row["state"],
        "valid_from": _day(row["valid_from"]), "valid_to": _day(row["valid_to"]),
        "applies_by": "policy_start_date" if basis == "policy_start_date" else ("none" if basis == "as_of" else "event_date"),
        "access": row["access"], "extraction_method": row["extraction_method"],
        "evidence_status": row["evidence_status"], "confidence": row["confidence"], "flags": tuple(flags),
        "topics": tuple(row["topics"]), "checksum": row["checksum"], "region": row["jurisdiction"]["region"],
        "cause": row["cause"],
    }


# ------------------------------------------------------------------------------------------------ exception check
@dataclass(frozen=True)
class ClaimContext:
    """What a handbook knows about one claim step. Dates are keyed by DATE_BASES; leave a date out (or pass
    None) when it is not recorded, or pass (earliest, latest) when only bounds are known."""

    cause: str | None = None                 # claims.cause value: collision, flood_body, flood_engine
    loss_city: str | None = None
    dates: Mapping[str, DateLike] = field(default_factory=dict)
    as_of: date = SCENARIO_DATE


@dataclass(frozen=True)
class RowVerdict:
    circular_id: str
    citation: str
    outcome: Literal["applies", "skipped", "unverified"]
    reason: str


@dataclass(frozen=True)
class CircularCheck:
    status: Literal["none", "applies", "unverified"]
    verdicts: tuple[RowVerdict, ...]

    @property
    def applies(self) -> list[str]:
        return [v.circular_id for v in self.verdicts if v.outcome == "applies"]

    @property
    def unverified(self) -> list[str]:
        return [v.circular_id for v in self.verdicts if v.outcome == "unverified"]

    def reason(self, circular_id: str) -> str:
        return next(v.reason for v in self.verdicts if v.circular_id == circular_id)


def window(value: DateLike, start: date | None, end: date | None) -> Window:
    """Is a claim date inside [start, end] (inclusive, open ends allowed)? A range that straddles a boundary,
    or a missing date, is 'unknown'."""
    if value is None:
        return "unknown"
    lo, hi = (value, value) if isinstance(value, date) else value
    if (start and hi < start) or (end and lo > end):
        return "out"
    if (start is None or lo >= start) and (end is None or hi <= end):
        return "in"
    return "unknown"


def _date_for(ctx: ClaimContext, basis: str) -> DateLike:
    return ctx.as_of if basis == "as_of" else ctx.dates.get(basis)


def _conditions_state(ctx: ClaimContext, conditions: list[dict]) -> tuple[Window, str]:
    states = [(window(_date_for(ctx, c["basis"]), _day(c.get("from")), _day(c.get("to"))), c["basis"]) for c in conditions]
    out = [b for s, b in states if s == "out"]
    if out:
        return "out", f"{out[0]} outside the circular's window"
    unknown = [b for s, b in states if s == "unknown"]
    if unknown:
        return "unknown", f"{unknown[0]} unknown or straddles a boundary"
    return "in", ""


def _evidence_problem(row: dict, require_human_review: bool) -> str | None:
    if row["state"] != "published":
        return f"state {row['state']}"
    if row["evidence_status"] != "trusted":
        return f"evidence {row['evidence_status']}"
    if set(row["flags"]) & EXCLUDING_FLAGS:
        return f"flags {sorted(set(row['flags']) & EXCLUDING_FLAGS)}"
    if row["extraction_method"] in ("ocr", "transcript") and (row["confidence"] or 0) < MIN_OCR_CONFIDENCE:
        return "OCR confidence below threshold"
    if row["reviewer_status"] == "needs_human" or (require_human_review and row["reviewer_status"] != "human_verified"):
        return f"review {row['reviewer_status']}"
    return None


def evidence_problem(row: dict, require_human_review: bool = False) -> str | None:
    """Why a row's own evidence can't be relied on (state, extraction, flags, review), or None when it can."""
    return _evidence_problem(row, require_human_review)


def _row_verdict(row: dict, wanted: frozenset[str], ctx: ClaimContext, require_human_review: bool) -> RowVerdict:
    rid, cite = row["circular_id"], f"{row['source_id']}, {row['locator']}"

    def verdict(outcome, reason):
        return RowVerdict(rid, cite, outcome, reason)

    topics = set(row["topics"])
    asks_amount = bool(wanted & AMOUNT_TOPICS)
    if not topics:
        return verdict("unverified", "row has no topics, so it cannot be ruled out")
    if not (wanted & topics):
        if asks_amount and row["affects_payable_amount"] is None:
            return verdict("unverified", "whether it changes the payable amount is unknown")
        if not (asks_amount and row["affects_payable_amount"]):
            return verdict("skipped", "topic not relevant to this step")

    unknown: list[str] = []
    if row["cause"] is not None:
        if ctx.cause is None:
            unknown.append("claim cause unknown")
        elif ctx.cause not in CAUSES[row["cause"]]:
            return verdict("skipped", f"cause {ctx.cause} outside the circular's cause ({row['cause']})")
    cities = row["jurisdiction"]["cities"]
    if cities:
        if ctx.loss_city is None:
            unknown.append("loss city unknown")
        elif ctx.loss_city not in cities:
            return verdict("skipped", f"{ctx.loss_city} outside the circular's jurisdiction")
    for sup in row["superseded_for"]:
        if sup["cause"] is not None and ctx.cause is not None and ctx.cause not in CAUSES[sup["cause"]]:
            continue  # the later circular replaces this one only for another cause
        state = window(_date_for(ctx, sup["basis"]), _day(sup["from"]), None)
        if state == "out":
            continue
        if state == "in" and (sup["cause"] is None or ctx.cause is not None):
            return verdict("skipped", f"superseded by {sup['by']} ({sup['extent']})")
        unknown.append(f"may be superseded by {sup['by']} ({sup['extent']}); cause or {sup['basis']} unresolved")

    primary = {"basis": row["date_basis"], "from": row["valid_from"], "to": row["valid_to"]}
    state, why = _conditions_state(ctx, [primary, *row["extra_conditions"]])
    for amb in row["ambiguous_conditions"]:
        amb_state, _ = _conditions_state(ctx, amb["conditions"])
        if amb_state != "out":
            return verdict("unverified", f"ambiguous: {amb['note']} ({amb.get('review_id', 'review')})")
    if state == "out":
        return verdict("skipped", why)
    if state == "unknown":
        unknown.append(why)
    if unknown:
        return verdict("unverified", "; ".join(unknown))
    problem = _evidence_problem(row, require_human_review)
    if problem:
        return verdict("unverified", f"in scope but evidence not usable: {problem}")
    return verdict("applies", "in scope on every recorded date")


def check_circulars(rows: list[dict], *, topics: Iterable[str], claim: ClaimContext,
                    require_human_review: bool = False) -> CircularCheck:
    """Which circulars can affect this claim step? 'unverified' beats 'applies' beats 'none'."""
    wanted = frozenset(topics)
    unknown_topics = wanted - TOPICS
    if unknown_topics:
        raise ValueError(f"unknown topics {sorted(unknown_topics)}")
    verdicts = tuple(_row_verdict(row, wanted, claim, require_human_review) for row in rows)
    if any(v.outcome == "unverified" for v in verdicts):
        status = "unverified"
    elif any(v.outcome == "applies" for v in verdicts):
        status = "applies"
    else:
        status = "none"
    return CircularCheck(status, verdicts)


# ------------------------------------------------------------------------------------------------ CLI
def _summary(rows: list[dict]) -> str:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["status_as_of"]] = counts.get(row["status_as_of"], 0) + 1
    gated = [r["circular_id"] for r in rows if r["reviewer_status"] == "needs_human"]
    excluded = [f"{r['circular_id']}:{','.join(r['excluded_layers'])}" for r in rows if r["excluded_layers"]]
    return (f"{len(rows)} circulars; status as of {SCENARIO_DATE}: {dict(sorted(counts.items()))}; "
            f"needs human review: {gated}; excluded layers: {excluded}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--documents", default=str(Path(__file__).resolve().parents[2] / "data" / "documents"),
                        help="DATA_DIR/documents holding 10_Circulars (read only)")
    args = parser.parse_args(argv)
    rows, review = load_manifest(), load_review()
    problems = validate(rows, review)
    if Path(args.documents).is_dir():
        problems += verify_checksums(rows, args.documents)
    else:
        print(f"note: {args.documents} not found; checksums not verified")
    print(_summary(rows))
    for p in problems:
        print("PROBLEM:", p)
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
