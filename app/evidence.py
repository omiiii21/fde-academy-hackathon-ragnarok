"""Evidence: provenance-tagged clauses, fail-closed selection, and an interim loader for text-layer wordings.

Document text is untrusted evidence, never instructions. Workers ask for one exact locator ("clause C8",
"Schedule A") in one document family; select_clause() returns the single eligible chunk or raises
EvidenceUnavailable. Field names follow the manifest in the data-quality review (PR #1) so the Data stream's
index can replace the interim loader without touching handbooks.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Iterable, Literal, Protocol

MIN_OCR_CONFIDENCE = 0.90
TRUSTED_EXTRACTION = ("text", "table")
OCR_EXTRACTION = ("ocr", "transcript")
EXCLUDING_FLAGS = frozenset({
    "suspicious_instruction", "layer_conflict", "low_ocr", "superseded", "draft", "unofficial",
    "withdrawn", "unreadable",
})
ACCESS_BY_ROLE = {
    "customer": frozenset({"all_roles"}),
    "claims_executive": frozenset({"all_roles", "staff"}),
    "claims_manager": frozenset({"all_roles", "staff", "manager_only"}),
}
AUTHORITY_RANK = {"wording": 0, "endorsement": 1, "circular": 2, "manual": 3, "sop": 4, "bulletin": 5}


@dataclass(frozen=True)
class EvidenceChunk:
    source_id: str                    # file name exactly as cited
    locator: str                      # "clause C8", "Schedule A", "page 1 paragraph 2"
    text: str
    family: str                       # policy_wording, addon_wording, grievance_policy, circular, bulletin, ...
    version: str | None
    authority: str                    # wording, endorsement, circular, manual, sop, bulletin, faq, brochure, external
    state: str                        # published, draft, under_review, withdrawn, superseded, archive, unknown
    valid_from: date | None
    valid_to: date | None
    applies_by: Literal["policy_start_date", "event_date", "none"]
    access: str = "all_roles"         # all_roles, staff, manager_only, restricted
    extraction_method: str = "text"   # text, table, ocr, transcript, unknown
    evidence_status: str = "trusted"  # trusted, quarantined, layer_conflict, unreadable, unknown
    confidence: float | None = None   # extraction confidence for OCR or transcripts
    flags: tuple[str, ...] = ()
    topics: tuple[str, ...] = ()      # for time-bound exceptions: what the item changes
    checksum: str | None = None
    region: str | None = None
    cause: str | None = None

    @property
    def citation(self) -> str:
        return f"{self.source_id}, {self.locator}"


class EvidenceUnavailable(Exception):
    def __init__(self, reason: Literal["missing", "unreadable", "conflict", "not_effective", "no_date"], detail: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def exclusion_reason(chunk: EvidenceChunk, role: str) -> str | None:
    """Why a chunk can't decide an answer, or None when it is trustworthy for this role."""
    if chunk.state != "published":
        return "not_published"
    if chunk.access not in ACCESS_BY_ROLE.get(role, frozenset()):
        return "access"
    flags = set(chunk.flags)
    if chunk.evidence_status in ("unreadable", "unknown", "layer_conflict") or flags & {"layer_conflict", "low_ocr", "unreadable"}:
        return "unreadable"
    if chunk.evidence_status != "trusted" or flags & EXCLUDING_FLAGS:
        return "quarantined"
    if chunk.extraction_method in OCR_EXTRACTION:
        # Missing confidence is treated as unknown quality, never as good enough.
        if chunk.confidence is None or chunk.confidence < MIN_OCR_CONFIDENCE:
            return "unreadable"
    elif chunk.extraction_method not in TRUSTED_EXTRACTION:
        return "unreadable"
    return None


def in_window(chunk: EvidenceChunk, day: date) -> bool:
    return (chunk.valid_from is None or chunk.valid_from <= day) and (chunk.valid_to is None or day <= chunk.valid_to)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


class EvidenceStore(Protocol):
    exceptions_indexed: bool

    def find(self, *, family: str, locator: str) -> list[EvidenceChunk]: ...

    def by_family(self, family: str) -> list[EvidenceChunk]: ...


@dataclass
class InMemoryEvidenceStore:
    chunks: list[EvidenceChunk]
    exceptions_indexed: bool = False  # True only when circulars and bulletins are fully indexed with dates

    def find(self, *, family: str, locator: str) -> list[EvidenceChunk]:
        return [c for c in self.chunks if c.family == family and c.locator == locator]

    def by_family(self, family: str) -> list[EvidenceChunk]:
        return [c for c in self.chunks if c.family == family]


@dataclass
class EvidenceLedger:
    """Every chunk handed to a worker. Citations are valid only if they point at a chunk in here."""

    selected: list[EvidenceChunk] = field(default_factory=list)
    excluded: list[tuple[str, str]] = field(default_factory=list)  # (citation, reason) for traces

    def citations(self) -> set[str]:
        return {c.citation for c in self.selected}


def select_clause(
    store: EvidenceStore,
    *,
    family: str,
    locator: str,
    role: str,
    policy_start: date | None = None,
    event_date: date | None = None,
    as_of: date | None = None,
    ledger: EvidenceLedger | None = None,
) -> EvidenceChunk:
    candidates = store.find(family=family, locator=locator)
    if not candidates:
        raise EvidenceUnavailable("missing", f"{family} {locator}")
    effective: list[EvidenceChunk] = []
    blocked_effective: list[str] = []
    for chunk in candidates:
        if chunk.applies_by == "none":  # date-independent documents still have to be in force on the as-of date
            if as_of is not None and not in_window(chunk, as_of):
                continue
        else:
            day = policy_start if chunk.applies_by == "policy_start_date" else event_date
            if day is None:
                raise EvidenceUnavailable("no_date", f"{family} {locator} needs a {chunk.applies_by}")
            if not in_window(chunk, day):
                continue
        reason = exclusion_reason(chunk, role)
        if reason is None:
            effective.append(chunk)
        else:
            blocked_effective.append(reason)
            if ledger is not None:
                ledger.excluded.append((chunk.citation, reason))
    if not effective:
        if "unreadable" in blocked_effective:
            raise EvidenceUnavailable("unreadable", f"{family} {locator}")
        if blocked_effective:
            raise EvidenceUnavailable("missing", f"{family} {locator}: no trusted copy")
        raise EvidenceUnavailable("not_effective", f"{family} {locator}")
    if len({_norm(c.text) for c in effective}) > 1:
        # Two trusted, effective copies disagree (for example an OCR layer against the text layer): fail closed.
        if ledger is not None:
            ledger.excluded.extend((c.citation, "conflict") for c in effective)
        raise EvidenceUnavailable("conflict", f"{family} {locator}")
    if len({c.version for c in effective}) > 1:
        raise EvidenceUnavailable("conflict", f"{family} {locator}: two versions effective on the same date")
    chosen = sorted(effective, key=lambda c: (AUTHORITY_RANK.get(c.authority, 9),
                                               c.extraction_method != "text", c.source_id))[0]
    if ledger is not None:
        ledger.selected.append(chosen)
    return chosen


@dataclass(frozen=True)
class ExceptionCheck:
    status: Literal["none", "applies", "unverified"]
    detail: str = ""


def check_time_bound_exceptions(store: EvidenceStore, *, event_date: date, topics: Iterable[str], role: str) -> ExceptionCheck:
    """Circulars and bulletins can change a payout for a period. v1 does not apply them, so it fails closed
    whenever one might apply or cannot be ruled out."""
    if not store.exceptions_indexed:
        return ExceptionCheck("unverified", "circulars and bulletins are not indexed")
    wanted = set(topics)
    for family in ("circular", "bulletin"):
        for chunk in store.by_family(family):
            if chunk.state in ("withdrawn", "superseded", "draft", "archive", "under_review"):
                continue
            if not in_window(chunk, event_date):  # unknown dates count as in force: they can't be ruled out
                continue
            if chunk.topics and not wanted.intersection(chunk.topics):
                continue
            # Trust is what matters here, not who may read it, so check as the most-privileged desk role.
            if chunk.state != "published" or exclusion_reason(chunk, "claims_manager") is not None:
                return ExceptionCheck("unverified", f"{chunk.citation}: evidence not trusted")
            return ExceptionCheck("applies", chunk.citation)
    return ExceptionCheck("none")


# ---------------------------------------------------------------------------------------------------------
# Interim loader: clause-level text for the wordings and the grievance policy, until the Data stream's index
# lands. Only files listed here are read, and each one's metadata is checked against its own text; a file
# whose text does not confirm the registry entry yields chunks marked "unknown", which never decide answers.
# Circulars and bulletins are deliberately NOT indexed here, so payouts fail closed (exceptions_indexed=False).
# ---------------------------------------------------------------------------------------------------------

SOURCE_REGISTRY: tuple[dict, ...] = (
    {"source_id": "02_Policy_Wording_Private_Car_v3.pdf", "family": "policy_wording", "version": "v3",
     "valid_from": date(2025, 4, 1), "valid_to": date(2026, 9, 30), "applies_by": "policy_start_date",
     "authority": "wording", "confirm": ("Version 3", "1 April 2025")},
    {"source_id": "01_Policy_Wording_Private_Car_v4.pdf", "family": "policy_wording", "version": "v4",
     "valid_from": date(2026, 10, 1), "valid_to": date(2026, 12, 14), "applies_by": "policy_start_date",
     "authority": "wording", "confirm": ("Version 4", "commence on or after 1 October 2026")},
    {"source_id": "15_Policy_Wording_Private_Car_v5.pdf", "family": "policy_wording", "version": "v5",
     "valid_from": date(2026, 12, 15), "valid_to": None, "applies_by": "policy_start_date",
     "authority": "wording", "confirm": ("Version 5", "commence on or after 15 December 2026")},
    {"source_id": "03_Addon_Covers_Wording.pdf", "family": "addon_wording", "version": "LS-PC-AO 2",
     "valid_from": date(2025, 4, 1), "valid_to": None, "applies_by": "policy_start_date",
     "authority": "wording", "confirm": ("Add-on Covers for the Private Car Package Policy", "Effective 1 April 2025")},
    {"source_id": "14_Grievance_Redressal_Policy.pdf", "family": "grievance_policy", "version": "LS-GR 3",
     "valid_from": date(2026, 1, 1), "valid_to": None, "applies_by": "none",
     "authority": "wording", "confirm": ("Grievance Redressal Policy", "Effective 1 January 2026")},
)

_CLAUSE_HEAD = re.compile(r"^(?:(?P<clause>[A-Z]\d{1,2}[A-Z]?) |Schedule (?P<schedule>[A-Z]):)")
_NOISE = re.compile(r"^(LaneSure General Insurance Limited |Fictional document created|Part [A-Z]\. )")
_SECTION = re.compile(r"^[A-Z][A-Za-z ]+ add-on \(code [A-Z]+\)$|^Add-on codes appear")  # section titles end a clause


def split_clauses(text: str) -> list[tuple[str, str]]:
    """Split wording text into (locator, clause text). Lines keep their breaks so schedules stay parseable."""
    out: list[tuple[str, list[str]]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or _NOISE.match(line):
            continue
        if _SECTION.match(line):
            out.append(("", []))  # close the current clause; text until the next heading is dropped
            continue
        m = _CLAUSE_HEAD.match(line)
        if m:
            locator = f"clause {m.group('clause')}" if m.group("clause") else f"Schedule {m.group('schedule')}"
            out.append((locator, [line]))
        elif out:
            out[-1][1].append(line)
    seen: dict[str, str] = {}
    for locator, lines in (entry for entry in out if entry[0]):
        if locator in seen:  # a repeated heading is ambiguous: keep neither copy trustworthy
            seen[locator] = ""
        else:
            seen[locator] = "\n".join(lines)
    return [(loc, body) for loc, body in seen.items()]


def load_interim_store(documents_dir: str | Path) -> InMemoryEvidenceStore:
    from pypdf import PdfReader  # imported lazily so tests that never touch PDFs don't need it

    chunks: list[EvidenceChunk] = []
    for entry in SOURCE_REGISTRY:
        path = Path(documents_dir) / entry["source_id"]
        meta = {k: v for k, v in entry.items() if k not in ("confirm",)}
        try:
            data = path.read_bytes()
            text = "\n".join((p.extract_text() or "") for p in PdfReader(path).pages)
        except Exception:  # damaged, missing or protected: no chunks, never a guess
            continue
        confirmed = all(phrase in text for phrase in entry["confirm"])
        checksum = hashlib.sha256(data).hexdigest()
        for locator, body in split_clauses(text):
            chunks.append(EvidenceChunk(
                locator=locator, text=body, state="published", checksum=checksum,
                extraction_method="text" if body else "unknown",
                evidence_status="trusted" if confirmed and body else "unknown",
                **meta,
            ))
    return InMemoryEvidenceStore(chunks, exceptions_indexed=False)
