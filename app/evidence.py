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
    if chunk.extraction_method == "reviewed_media":
        if not chunk.checksum or chunk.family != "claim_file":
            return "unreadable"
    elif chunk.extraction_method in OCR_EXTRACTION:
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
    documents_dir: Path | None = None  # original files for scoped, on-demand reads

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


# Desk documents below the wording: the manual and the issued SOP (staff only, except the manual sections the desk
# reads out to customers: documents and towing), and the text-layer circulars the manifest marks trusted. Scanned or
# unreviewed circulars, the SOP copy under review, drafts and the archive are never loaded.
MANUAL = {"source_id": "16_Motor_Claims_Manual_2026.pdf", "family": "claims_manual", "version": "LS-MCM-2026 v1.2",
          "valid_from": date(2026, 4, 1), "valid_to": None, "applies_by": "none", "authority": "manual",
          "confirm": ("Motor Claims Manual 2026", "Version 1.2", "Effective 1")}
MANUAL_CUSTOMER_SECTIONS = frozenset({"section 1.14", "section 3.4", "section 7.2", "section 7.3", "section 7.4",
                                      "Annexure C"})
SOP = {"source_id": "04_Claims_Desk_SOP.docx", "family": "sop", "version": "SOP 2.3", "valid_from": None,
       "valid_to": None, "applies_by": "none", "authority": "sop", "access": "staff",
       "confirm": ("Standard Operating Procedure", "Version 2.3")}
_MANUAL_SECTION = re.compile(r"^(?P<n>\d{1,2}\.\d{1,2})  (?P<body>\S.*)$")  # two spaces: a wrapped "1.14 does." is not a heading
_SOP_HEAD = re.compile(r"^(?P<n>\d{1,2})\. (?P<title>[A-Z][A-Za-z ,'-]+)$")
_PARAGRAPH = re.compile(r"^(?P<n>\d)\. (?P<body>\S.*)$")


def split_manual(text: str) -> list[tuple[str, str]]:
    """Numbered manual sections ("section 7.3") and Annexure C, the register of endorsements. Section text ends at
    the next numbered section, heading or annexure; a repeated number makes both copies untrustworthy."""
    out: list[tuple[str, list[str]]] = []
    in_annex_c = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("LaneSure General Insurance Limited", "Insurance is not a real company")):
            continue
        if line.startswith("Annexure C: Register of endorsements"):
            in_annex_c = True
            out.append(("Annexure C", [line]))
            continue
        if in_annex_c:
            out[-1][1].append(line)
            continue
        m = _MANUAL_SECTION.match(line)
        if m and out is not None:
            out.append((f"section {m['n']}", [line]))
        elif re.match(r"^(?:\d{1,2}\. [A-Z]|Annexure [A-E]|Contents|Section Subject)", line):
            out.append(("", []))
        elif out and out[-1][0]:
            out[-1][1].append(line)
    seen: dict[str, str] = {}
    for locator, lines in (entry for entry in out if entry[0]):
        seen[locator] = "" if locator in seen else "\n".join(lines)
    return list(seen.items())


def docx_paragraphs(path: Path) -> list[str]:
    """Paragraph text of a .docx, standard library only. A document with tracked insertions or deletions is
    refused: a tracked change is a proposal (manual 2.4), so the text would be ambiguous."""
    import zipfile
    with zipfile.ZipFile(path) as zf:
        xml = zf.read("word/document.xml").decode("utf-8")
    if "<w:ins " in xml or "<w:del " in xml:
        raise ValueError("tracked changes")
    paras = re.findall(r"<w:p[ >].*?</w:p>", xml, re.S)
    texts = ("".join(re.findall(r"<w:t(?: [^>]*)?>([^<]*)</w:t>", p)) for p in paras)
    import html
    return [html.unescape(t).strip() for t in texts if t.strip()]


def split_sop(paragraphs: list[str]) -> list[tuple[str, str]]:
    out: list[tuple[str, list[str]]] = []
    for para in paragraphs:
        m = _SOP_HEAD.match(para)
        if m:
            out.append((f"section {m['n']}", [para]))
        elif out:
            out[-1][1].append(para)
    seen: dict[str, str] = {}
    for locator, lines in out:
        seen[locator] = "" if locator in seen else "\n".join(lines)
    return list(seen.items())


def split_circular(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, list[str]]] = []
    for raw in text.splitlines():
        line = raw.strip()
        m = _PARAGRAPH.match(line)
        if m:
            out.append((f"paragraph {m['n']}", [line]))
        elif line.startswith(("Head of Claims", "LaneSure General Insurance Limited", "Fictional")):
            out.append(("", []))
        elif out and out[-1][0]:
            out[-1][1].append(line)
    return [(loc, "\n".join(lines)) for loc, lines in out if loc]


def _desk_chunks(documents_dir: Path) -> list[EvidenceChunk]:
    from pypdf import PdfReader
    chunks: list[EvidenceChunk] = []

    def add(meta: dict, pairs: list[tuple[str, str]], confirmed: bool, checksum: str, access_for=None) -> None:
        for locator, body in pairs:
            chunks.append(EvidenceChunk(
                locator=locator, text=body, state="published", checksum=checksum,
                extraction_method="text" if body else "unknown",
                evidence_status="trusted" if confirmed and body else "unknown",
                access=access_for(locator) if access_for else meta.get("access", "all_roles"),
                **{k: v for k, v in meta.items() if k not in ("confirm", "access")},
            ))
    try:
        path = documents_dir / MANUAL["source_id"]
        text = "\n".join((pg.extract_text() or "") for pg in PdfReader(path).pages)
        add(MANUAL, split_manual(text), all(c in text for c in MANUAL["confirm"]),
            hashlib.sha256(path.read_bytes()).hexdigest(),
            lambda loc: "all_roles" if loc in MANUAL_CUSTOMER_SECTIONS else "staff")
    except Exception:
        pass
    try:
        path = documents_dir / SOP["source_id"]
        paras = docx_paragraphs(path)
        joined = "\n".join(paras)
        add(SOP, split_sop(paras), all(c in joined for c in SOP["confirm"]), hashlib.sha256(path.read_bytes()).hexdigest())
    except Exception:
        pass
    try:
        from data_pipeline.circular_authority import load_manifest, MANIFEST_PATH, to_evidence_chunk_kwargs
        for row in load_manifest(MANIFEST_PATH):
            if (row["extraction_method"] != "text" or row["evidence_status"] != "trusted" or row["state"] != "published"
                    or row["reviewer_status"] == "needs_human"):
                continue
            path = documents_dir / row["relpath"]
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != row["checksum"]:
                continue  # a changed circular is never loaded
            text = "\n".join((pg.extract_text() or "") for pg in PdfReader(path).pages)
            if f"Circular {row['circular_id']}" not in text:
                continue
            for locator, body in split_circular(text):
                kwargs = to_evidence_chunk_kwargs(row, body)
                kwargs["locator"] = locator
                chunks.append(EvidenceChunk(**kwargs))
    except Exception:
        pass
    chunks.extend(_printed_page_chunks(documents_dir))
    chunks.extend(_network_chunks(documents_dir))
    return chunks


NETWORK_REGISTER = {"source_id": "07_Network_Garages_as_of_2026-11-01.xlsx", "family": "garage_register",
                    "title": "LaneSure network garages as of 1 November 2026", "as_of": date(2026, 11, 1)}
_GARAGE_BULLET = re.compile(r"\bG-\d{3}\b.*\bcashless network\b|\bcashless network\b.*\bG-\d{3}\b")


def xlsx_rows(path: Path) -> list[list[str]]:
    """Cell text of the first worksheet, standard library only. Formulas without a cached value read as ''."""
    import html
    import zipfile
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            xml = zf.read("xl/sharedStrings.xml").decode("utf-8")
            shared = [html.unescape("".join(re.findall(r"<t[^>]*>([^<]*)</t>", si)))
                      for si in re.findall(r"<si>(.*?)</si>", xml, re.S)]
        xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    rows = []
    for row in re.findall(r"<row[^>]*>(.*?)</row>", xml, re.S):
        cells = []
        for attrs, inner in re.findall(r"<c ([^>]*?)(?:/>|>(.*?)</c>)", row, re.S):
            v = re.search(r"<v>([^<]*)</v>", inner or "")
            t = re.search(r"<is>.*?<t[^>]*>([^<]*)</t>", inner or "", re.S)
            value = v.group(1) if v else (t.group(1) if t else "")
            if 't="s"' in attrs and v:
                value = shared[int(value)]
            cells.append(html.unescape(value).strip())
        rows.append(cells)
    return rows


def _network_chunks(documents_dir: Path) -> list[EvidenceChunk]:
    """Manual 1.15 and 12.1: whether a garage is cashless on a date is the network register as changed by the weekly
    bulletins. One chunk per register row (locator: the garage ID) and one per bulletin line that names a garage and
    the cashless network (locator: "line N"). A register whose title or header doesn't match loads nothing."""
    chunks: list[EvidenceChunk] = []
    path = documents_dir / NETWORK_REGISTER["source_id"]
    try:
        rows = xlsx_rows(path)
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    except Exception:
        rows, checksum = [], ""
    if rows and rows[0][:1] == [NETWORK_REGISTER["title"]] \
            and rows[1][:5] == ["garage_id", "garage_name", "city", "cashless", "network_since"]:
        seen: dict[str, int] = {}
        for row in rows[2:]:
            if len(row) >= 5 and re.fullmatch(r"G-\d{3}", row[0]):
                seen[row[0]] = seen.get(row[0], 0) + 1
        for row in rows[2:]:
            if len(row) < 5 or seen.get(row[0]) != 1 or row[3] not in ("Yes", "No") \
                    or not re.fullmatch(r"\d{4}-\d{2}", row[4]):
                continue
            chunks.append(EvidenceChunk(
                source_id=NETWORK_REGISTER["source_id"], locator=row[0], family="garage_register",
                text=f"{row[0]} | {row[1]} | {row[2]} | cashless {row[3]} | network since {row[4]}",
                version="2026-11-01", authority="register", state="published", valid_from=NETWORK_REGISTER["as_of"],
                valid_to=None,
                applies_by="none", access="all_roles", extraction_method="table", evidence_status="trusted",
                checksum=checksum))
    for md in sorted((documents_dir / "11_Weekly_Bulletins").glob("bulletin_????-??-??.md")):
        try:
            issued = date.fromisoformat(md.stem.removeprefix("bulletin_"))
            text = md.read_text(encoding="utf-8")
        except (OSError, ValueError):
            continue
        if not text.startswith("# Claims Desk Weekly Bulletin"):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if line.startswith("- ") and _GARAGE_BULLET.search(line):
                chunks.append(EvidenceChunk(
                    source_id=md.name, locator=f"line {n}", family="bulletin", text=line[2:].strip(),
                    version=issued.isoformat(), authority="bulletin", state="published", valid_from=issued, valid_to=None,
                    applies_by="none", access="all_roles", extraction_method="text", evidence_status="trusted",
                    checksum=hashlib.sha256(text.encode("utf-8")).hexdigest(), topics=("cashless_network",)))
    return chunks


def _printed_page_chunks(documents_dir: Path) -> list[EvidenceChunk]:
    """A scanned circular is never read from an embedded text layer (circular 44's disagrees with its printed image)
    and an image-only scan has none. Its printed page can be used only through a reviewed transcription in the
    amount review register, pinned to the scan's checksum: the printed layer, read by OCR at or above the minimum
    confidence and checked against the rendered page. Anything that doesn't match loads nothing."""
    import json
    from data_pipeline.circular_authority import MANIFEST_PATH, load_manifest, to_evidence_chunk_kwargs
    review_path = MANIFEST_PATH.parent / "circulars.amount_review.jsonl"
    chunks: list[EvidenceChunk] = []
    try:
        manifest = {row["circular_id"]: row for row in load_manifest(MANIFEST_PATH)}
        reviews = [json.loads(line) for line in review_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except Exception:
        return []
    for review in reviews:
        printed, row = review.get("printed_page"), manifest.get(review.get("circular_id"))
        if not isinstance(printed, dict) or row is None or review.get("checksum") != row["checksum"] \
                or review.get("reviewer_status") not in ("agent_checked", "human_verified") \
                or row["state"] != "published" or row["evidence_status"] not in ("layer_conflict", "unknown") \
                or row["extraction_method"] != "ocr" or (row["confidence"] or 0) < MIN_OCR_CONFIDENCE:
            continue
        try:
            if hashlib.sha256((documents_dir / row["relpath"]).read_bytes()).hexdigest() != row["checksum"]:
                continue
        except OSError:
            continue
        for locator, body in printed.items():
            if not re.fullmatch(r"paragraph \d", locator) or not body.startswith(locator.split()[1] + ". "):
                continue
            kwargs = to_evidence_chunk_kwargs(row, body)
            kwargs.update(locator=locator, evidence_status="trusted", extraction_method="ocr",
                          flags=("printed_layer", review["reviewer_status"]))
            chunks.append(EvidenceChunk(**kwargs))
    return chunks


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
    chunks.extend(_desk_chunks(Path(documents_dir)))
    chunks.extend(_addendum_chunks(Path(documents_dir)))
    return InMemoryEvidenceStore(chunks, exceptions_indexed=False, documents_dir=Path(documents_dir))


ADDENDA_REGISTER = Path(__file__).with_name("data_pipeline") / "authority" / "rate_card_addenda.json"


def _addendum_chunks(documents_dir: Path, register: Path = ADDENDA_REGISTER) -> list[EvidenceChunk]:
    """An approved addendum whose rate table is an image: the transcribed table becomes a trusted chunk only when the
    original's checksum matches the register and its text layer confirms what it replaces and from when."""
    import json
    from pypdf import PdfReader
    out: list[EvidenceChunk] = []
    try:
        entries = json.loads(register.read_text(encoding="utf-8"))["addenda"]
    except Exception:
        return out
    for entry in entries:
        try:
            path = documents_dir / entry["relpath"]
            data = path.read_bytes()
            text = " ".join(" ".join((pg.extract_text() or "") for pg in PdfReader(path).pages).split())
        except Exception:
            continue
        ok = (hashlib.sha256(data).hexdigest() == entry["checksum"] and entry["reviewer_status"] != "needs_human"
              and all(phrase in text for phrase in entry["confirm"]))
        body = "\n".join([f"Schedule A as revised by {entry['version']}", *entry["schedule_a"]])
        out.append(EvidenceChunk(
            source_id=entry["source_id"], locator=entry["locator"], text=body, family="rate_addendum",
            version=entry["version"], authority="endorsement", state="published",
            valid_from=date.fromisoformat(entry["valid_from"]), valid_to=None, applies_by=entry["applies_by"],
            extraction_method="table", evidence_status="trusted" if ok else "unknown",
            checksum=hashlib.sha256(data).hexdigest()))
    return out
