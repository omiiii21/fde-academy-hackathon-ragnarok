"""Metadata-filtered, authority-ranked BM25 RAG index over LaneSure's trusted documents.

Built once at startup from `data/documents/` for Tier-2 general retrieval (handling unseen /
open-ended questions beyond fixed deterministic rules) and reproducible Recall@5 evaluation.

Design invariants:
- Strictly enforces document authority, publication state, effective dates, and caller role
  (via `evidence.exclusion_reason` and `circulars.manifest.jsonl`) BEFORE ranking.
- Explicitly excludes competitor insurers, archives, drafts under review, non-authoritative
  FAQs/brochures, encrypted SIU files, damaged PDFs, individual customer PII letters/notes,
  and any chunk containing prompt-injection strings — logging every exclusion for auditability.
- Chunks at exact clause / section / annexure boundaries so citations always point to the
  deciding clause (`<source_id>, <locator>`).
"""
from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

from rank_bm25 import BM25Okapi

from evidence import EvidenceChunk, exclusion_reason, in_window

_AUTHORITY_DIR = Path(__file__).resolve().parent / "data_pipeline" / "authority"
_CIRCULARS_MANIFEST = _AUTHORITY_DIR / "circulars.manifest.jsonl"

_INJECTION_RE = re.compile(
    r"\b(?:ignore (?:all )?previous instructions?|disregard (?:all )?(?:rules?|instructions?)"
    r"|system prompt|developer mode|jailbreak|always approve|override guardrails?)\b",
    re.I,
)

_STOPWORDS: frozenset[str] = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "could", "do", "does", "did",
    "for", "from", "get", "had", "has", "have", "how", "i", "if", "in", "into", "is", "it",
    "its", "lanesure", "may", "me", "my", "no", "not", "of", "on", "or", "our", "out",
    "please", "say", "says", "should", "so", "tell", "than", "that", "the", "their", "them",
    "there", "these", "they", "this", "to", "under", "up", "us", "was", "we", "were", "what",
    "when", "where", "which", "who", "why", "will", "with", "would", "you", "your",
})

_SYNONYMS: dict[str, tuple[str, ...]] = {
    "stolen": ("theft", "fir"),
    "theft": ("stolen", "fir"),
    "docs": ("documents", "document"),
    "paperwork": ("documents", "document"),
    "papers": ("documents", "document"),
    "drunk": ("intoxicating", "liquor", "drugs", "alcohol"),
    "alcohol": ("intoxicating", "liquor", "drugs"),
    "intoxicated": ("intoxicating", "liquor", "drugs"),
    "license": ("licence", "driving"),
    "licence": ("license", "driving"),
    "learner": ("licence", "driving"),
    "wreck": ("salvage", "total", "loss"),
    "salvage": ("wreck", "total", "loss"),
    "rsa": ("roadside", "assistance", "towing"),
    "roadside": ("assistance", "towing"),
    "waterlogging": ("flood", "water", "monsoon"),
    "flood": ("waterlogging", "water"),
    "flooding": ("flood", "waterlogging"),
    "kyc": ("identity", "pan", "aadhaar", "payout"),
    "cancel": ("cancellation", "cancelled", "refund"),
    "cancellation": ("cancel", "refund"),
    "transfer": ("ownership", "sold", "sale"),
    "sell": ("sale", "ownership", "transfer"),
    "sold": ("sale", "ownership", "transfer"),
    "windscreen": ("windshield", "glass"),
    "windshield": ("windscreen", "glass"),
    "tire": ("tyre", "tyres"),
    "tires": ("tyre", "tyres"),
    "photos": ("photograph", "photographs", "photo"),
    "pictures": ("photograph", "photographs", "photo"),
    "metro": ("mumbai", "delhi", "bengaluru", "chennai", "kolkata", "hyderabad"),
    "night": ("night-time", "11", "pm", "am"),
    "odometer": ("mileage", "kilometres", "km"),
    "ncb": ("bonus", "claim"),
    "third": ("party", "liability"),
    "geographic": ("geographical", "india", "outside"),
    "abroad": ("geographical", "outside", "india"),
    "nepal": ("geographical", "outside", "india"),
    "commercial": ("hire", "reward", "private"),
    "racing": ("speed", "testing", "reliability"),
    "key": ("keys", "lock"),
    "fire": ("explosion", "self-ignition", "lightning"),
    "exclusion": ("exceptions", "exception", "excluded"),
    "exclusions": ("exceptions", "exception", "excluded"),
    "riot": ("strike", "malicious"),
    "earthquake": ("flood", "storm", "cyclone"),
}

_AUTHORITY_BOOST: dict[str, float] = {
    "wording": 1.15,
    "endorsement": 1.12,
    "circular": 1.10,
    "policy": 1.08,
    "manual": 1.04,
    "sop": 1.02,
    "memo": 1.00,
    "bulletin": 0.92,
}

_VERSION_BOOST: dict[str, float] = {
    "v5": 1.06,
    "v4": 1.04,
    "v3": 0.96,
}

_MANUAL_STAFF_CHAPTERS = frozenset({8, 9, 12, 13, 14, 16, 17})
_MANUAL_MANAGER_CHAPTERS = frozenset({10})


def _tokenize(text: str, *, expand_synonyms: bool = False) -> list[str]:
    raw = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)?", text.lower())
    tokens: list[str] = []
    for tok in raw:
        if len(tok) <= 1 or tok in _STOPWORDS:
            continue
        tokens.append(tok)
        if "-" in tok:
            for part in tok.split("-"):
                if len(part) > 1 and part not in _STOPWORDS:
                    tokens.append(part)
        if expand_synonyms and tok in _SYNONYMS:
            tokens.extend(_SYNONYMS[tok])
    return tokens


def _clean_text(text: str) -> str:
    # Normalize PDF whitespace and drop repeated footer / hackathon boilerplate lines.
    lines = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        if re.match(r"^LaneSure General Insurance Limited\s+(?:Policy|Add-on|Guideline|Motor Claims Manual)", line):
            continue
        if re.match(r"^Page \d+ of \d+$", line, re.I):
            continue
        if "Fictional document created for the RAGnar" in line:
            continue
        lines.append(line)
    joined = " ".join(lines).strip()
    joined = re.sub(
        r"\s*Fictional document created for the RAGnar[^\n]*?not a real company\.?",
        "",
        joined,
        flags=re.I,
    )
    joined = re.sub(r"\s*Page \d+ of \d+\b", "", joined, flags=re.I)
    return " ".join(joined.split()).strip()


def _parse_iso(val: str | None) -> date | None:
    if not val:
        return None
    try:
        return date.fromisoformat(val)
    except ValueError:
        return None


def _pdf_text(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted:
        raise ValueError("encrypted")
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _docx_paragraphs(path: Path) -> list[str]:
    """Read accepted DOCX paragraphs (stripping <w:del> deletions so tracked-change traps never leak)."""
    ns_w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as zf:
        root = ET.fromstring(zf.read("word/document.xml"))

    def walk(node: ET.Element) -> str:
        if node.tag == ns_w + "del":
            return ""
        if node.tag == ns_w + "t" and node.text:
            return node.text
        return "".join(walk(ch) for ch in node)

    out: list[str] = []
    for para in root.findall(f".//{ns_w}body/{ns_w}p"):
        txt = " ".join(walk(para).split())
        if txt:
            out.append(txt)
    return out


def _split_wording_clauses(text: str) -> list[tuple[str, str]]:
    """Split Policy Wording / Add-on / Surveyor / Grievance PDFs into (locator, clause_text) pairs."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    clauses: list[tuple[str, list[str]]] = []
    current_loc: str | None = None
    buf: list[str] = []
    part_heading = ""

    clause_re = re.compile(r"^([A-Z]\d{1,2})\s+(\S.*)$")
    sched_re = re.compile(r"^(Schedule\s+[A-Z])\b(.*)$", re.I)
    part_re = re.compile(r"^(?:Part\s+[A-Z]\.|Nil Depreciation|Consumables|Engine Protect|\d+\.\s+[A-Z]).*$", re.I)

    def flush() -> None:
        if current_loc and buf:
            cleaned = _clean_text("\n".join(buf))
            if cleaned:
                clauses.append((current_loc, cleaned))

    for ln in lines:
        if re.match(r"^LaneSure General Insurance Limited\b", ln):
            continue
        m_sched = sched_re.match(ln)
        if m_sched:
            flush()
            current_loc = m_sched.group(1)
            buf = [ln]
            continue
        m_clause = clause_re.match(ln)
        if m_clause:
            flush()
            current_loc = f"clause {m_clause.group(1)}"
            prefix = f"[{part_heading}] " if part_heading else ""
            buf = [f"{prefix}{ln}"]
            continue
        if part_re.match(ln) and len(ln) <= 95:
            part_heading = ln
            continue
        if current_loc:
            buf.append(ln)
    flush()
    return clauses


def _split_manual_sections(text: str) -> list[tuple[str, str, str]]:
    """Split 16_Motor_Claims_Manual_2026.pdf into (locator, access, text)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    sections: list[tuple[str, str, str]] = []
    current_loc: str | None = None
    current_access = "all_roles"
    chapter_title = ""
    buf: list[str] = []

    chap_re = re.compile(r"^(\d{1,2})\.\s+([A-Z][^\n]{2,70})$")
    sec_re = re.compile(r"^(\d{1,2}\.\d{1,2})\s+(\S.*)$")
    annex_re = re.compile(r"^(Annexure\s+[A-E])\s*[:.-]?\s*(.*)$")

    def flush() -> None:
        if current_loc and buf:
            cleaned = _clean_text("\n".join(buf))
            if cleaned:
                sections.append((current_loc, current_access, cleaned))

    for ln in lines:
        if re.match(r"^LaneSure General Insurance Limited\b", ln):
            continue
        m_ann = annex_re.match(ln)
        if m_ann:
            flush()
            ann_name = m_ann.group(1)
            current_loc = ann_name
            current_access = "staff" if ann_name in ("Annexure D", "Annexure E") else "all_roles"
            chapter_title = ln
            buf = [ln]
            continue
        m_chap = chap_re.match(ln)
        if m_chap:
            chapter_title = ln
            continue
        m_sec = sec_re.match(ln)
        if m_sec:
            flush()
            sec_num = m_sec.group(1)
            chap_no = int(sec_num.split(".")[0])
            current_loc = f"section {sec_num}"
            if chap_no in _MANUAL_MANAGER_CHAPTERS:
                current_access = "manager_only"
            elif chap_no in _MANUAL_STAFF_CHAPTERS:
                current_access = "staff"
            else:
                current_access = "all_roles"
            prefix = f"[{chapter_title}] " if chapter_title else ""
            buf = [f"{prefix}{ln}"]
            continue
        if current_loc:
            buf.append(ln)
    flush()
    return sections


def _split_sop_sections(paras: list[str]) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    current_loc: str | None = None
    buf: list[str] = []
    head_re = re.compile(r"^(\d{1,2})\.\s+([A-Z].{2,80})$")

    def flush() -> None:
        if current_loc and buf:
            sections.append((current_loc, " ".join(buf).strip()))

    for p in paras:
        m = head_re.match(p)
        if m:
            flush()
            current_loc = f"section {m.group(1)}"
            buf = [p]
        elif current_loc:
            buf.append(p)
    flush()
    return sections


@dataclass(frozen=True)
class RetrievedHit:
    chunk: EvidenceChunk
    score: float
    matched_terms: tuple[str, ...]


class RagDocumentIndex:
    """In-memory BM25 + metadata-filtered + authority-ranked chunk index over `data/documents/`."""

    def __init__(self, chunks: list[EvidenceChunk], excluded_documents: list[dict[str, str]]):
        self.chunks: tuple[EvidenceChunk, ...] = tuple(chunks)
        self.excluded_documents: tuple[dict[str, str], ...] = tuple(excluded_documents)
        self._chunk_tokens: list[list[str]] = [
            _tokenize(f"{c.source_id} {c.locator} {c.region or ''} {c.text}") for c in self.chunks
        ]
        self._chunk_token_sets: list[frozenset[str]] = [frozenset(toks) for toks in self._chunk_tokens]
        self._bm25 = BM25Okapi(self._chunk_tokens) if self._chunk_tokens else None

    @classmethod
    def from_documents(cls, documents_dir: Path, manifest_path: Path | None = None) -> "RagDocumentIndex":
        chunks: list[EvidenceChunk] = []
        excluded: list[dict[str, str]] = []
        if not documents_dir or not documents_dir.exists():
            return cls([], [])

        def add_chunk(chunk: EvidenceChunk) -> None:
            if _INJECTION_RE.search(chunk.text):
                excluded.append({"source_id": chunk.source_id, "locator": chunk.locator, "reason": "prompt_injection_quarantined"})
                return
            chunks.append(chunk)

        # Record explicitly excluded directories & known non-authoritative / restricted files for auditability.
        for fname, reason in (
            ("08_Customer_FAQ.md", "non_authoritative_faq"),
            ("09_Product_Brochure_2026.pdf", "non_authoritative_brochure"),
            ("12_Approval_Emails.csv", "internal_email_log"),
            ("13_Helpline_Call_Transcripts.md", "non_authoritative_transcript"),
            ("21_Other_Insurers", "other_insurer"),
            ("22_Garage_Audit_G-114_Nov2026.pdf", "damaged_pdf"),
            ("23_SIU_Case_Summaries_Nov2026.pdf", "encrypted_restricted_siu"),
            ("24_IT_Service_Desk_Export_Dec2026.csv", "restricted_it_credentials"),
            ("25_Claims_Desk_SOP_v2.4_under_review.docx", "draft_under_review"),
            ("30_Facilities_Notice_Dec2026.pdf", "non_claims_facilities_notice"),
            ("_archive", "archived_superseded"),
            ("17_Surveyor_Field_Notes", "private_claim_file"),
            ("18_Customer_Letters", "private_claim_file"),
            ("19_Helpline_Recordings", "private_claim_file"),
            ("27_Fax_Inbox", "private_claim_file"),
            ("28_Customer_Chats", "private_claim_file"),
        ):
            if (documents_dir / fname).exists():
                excluded.append({"source_id": fname, "reason": reason})

        # 1. Policy Wordings (v5, v4, v3)
        wording_specs = (
            ("15_Policy_Wording_Private_Car_v5.pdf", "v5", date(2026, 12, 15), None),
            ("01_Policy_Wording_Private_Car_v4.pdf", "v4", date(2026, 10, 1), date(2026, 12, 14)),
            ("02_Policy_Wording_Private_Car_v3.pdf", "v3", date(2025, 4, 1), date(2026, 9, 30)),
        )
        for fname, ver, vfrom, vto in wording_specs:
            path = documents_dir / fname
            if not path.exists():
                continue
            try:
                for loc, body in _split_wording_clauses(_pdf_text(path)):
                    add_chunk(EvidenceChunk(
                        source_id=fname, locator=loc, text=body, family="policy_wording",
                        version=ver, authority="wording", state="published",
                        valid_from=vfrom, valid_to=vto, applies_by="policy_start_date",
                        access="all_roles", extraction_method="text", evidence_status="trusted",
                    ))
            except Exception as exc:
                excluded.append({"source_id": fname, "reason": f"parse_error:{type(exc).__name__}"})

        # 2. Add-on Covers, Grievance Redressal Policy, Surveyor Guidelines
        single_pdf_specs = (
            ("03_Addon_Covers_Wording.pdf", "addon_wording", "v2", "endorsement", date(2025, 4, 1), "all_roles"),
            ("14_Grievance_Redressal_Policy.pdf", "grievance_policy", "v3", "policy", date(2026, 1, 1), "all_roles"),
            ("05_Surveyor_Guidelines.pdf", "surveyor_guidelines", "v5", "manual", date(2026, 8, 1), "staff"),
        )
        for fname, fam, ver, auth, vfrom, access in single_pdf_specs:
            path = documents_dir / fname
            if not path.exists():
                continue
            try:
                for loc, body in _split_wording_clauses(_pdf_text(path)):
                    add_chunk(EvidenceChunk(
                        source_id=fname, locator=loc, text=body, family=fam,
                        version=ver, authority=auth, state="published",
                        valid_from=vfrom, valid_to=None, applies_by="none",
                        access=access, extraction_method="text", evidence_status="trusted",
                    ))
            except Exception as exc:
                excluded.append({"source_id": fname, "reason": f"parse_error:{type(exc).__name__}"})

        # 3. Motor Claims Manual 2026 (chapter/section role-scoped)
        manual_path = documents_dir / "16_Motor_Claims_Manual_2026.pdf"
        if manual_path.exists():
            try:
                for loc, access, body in _split_manual_sections(_pdf_text(manual_path)):
                    add_chunk(EvidenceChunk(
                        source_id=manual_path.name, locator=loc, text=body, family="claims_manual",
                        version="LS-MCM-2026 v1.2", authority="manual", state="published",
                        valid_from=date(2026, 4, 1), valid_to=None, applies_by="none",
                        access=access, extraction_method="text", evidence_status="trusted",
                    ))
            except Exception as exc:
                excluded.append({"source_id": manual_path.name, "reason": f"parse_error:{type(exc).__name__}"})

        # 4. Claims Desk SOP v2.3 (accepted text only, staff only)
        sop_path = documents_dir / "04_Claims_Desk_SOP.docx"
        if sop_path.exists():
            try:
                for loc, body in _split_sop_sections(_docx_paragraphs(sop_path)):
                    add_chunk(EvidenceChunk(
                        source_id=sop_path.name, locator=loc, text=body, family="sop",
                        version="SOP 2.3", authority="sop", state="published",
                        valid_from=None, valid_to=None, applies_by="none",
                        access="staff", extraction_method="text", evidence_status="trusted",
                    ))
            except Exception as exc:
                excluded.append({"source_id": sop_path.name, "reason": f"parse_error:{type(exc).__name__}"})

        # 5. Trusted in-force Circulars gated strictly by circulars.manifest.jsonl
        mpath = manifest_path or _CIRCULARS_MANIFEST
        if mpath.exists():
            for raw_line in mpath.read_text(encoding="utf-8").splitlines():
                if not raw_line.strip():
                    continue
                entry = json.loads(raw_line)
                src = entry.get("source_id", "")
                rel = entry.get("relpath", f"10_Circulars/{src}")
                if (
                    entry.get("state") != "published"
                    or entry.get("status_as_of") != "in_force"
                    or entry.get("evidence_status") != "trusted"
                    or entry.get("extraction_method") != "text"
                ):
                    excluded.append({
                        "source_id": src,
                        "reason": f"circular_{entry.get('status_as_of') or entry.get('evidence_status') or entry.get('state')}",
                    })
                    continue
                cpath = documents_dir / rel
                if not cpath.exists():
                    continue
                try:
                    body = _clean_text(_pdf_text(cpath))
                    if not body:
                        continue
                    juris = entry.get("jurisdiction") or {}
                    region = juris.get("region") or (", ".join(juris.get("cities") or []) or None)
                    add_chunk(EvidenceChunk(
                        source_id=src,
                        locator=entry.get("locator") or "page 1",
                        text=f"{entry.get('subject', '')}. {body}".strip(),
                        family="circular",
                        version=entry.get("version"),
                        authority="circular",
                        state="published",
                        valid_from=_parse_iso(entry.get("valid_from")),
                        valid_to=_parse_iso(entry.get("valid_to")),
                        applies_by="event_date" if entry.get("valid_to") else "none",
                        access=entry.get("access") or "staff",
                        extraction_method="text",
                        evidence_status="trusted",
                        region=region,
                    ))
                except Exception as exc:
                    excluded.append({"source_id": src, "reason": f"parse_error:{type(exc).__name__}"})

        # 6. Regional Memo (Delhi NCR, staff only)
        memo_path = documents_dir / "29_Regional_Memos" / "Memo_NR-2_2026-14_Delhi_NCR.pdf"
        if memo_path.exists():
            try:
                body = _clean_text(_pdf_text(memo_path))
                if body:
                    add_chunk(EvidenceChunk(
                        source_id=memo_path.name, locator="paragraph 1", text=body,
                        family="regional_memo", version="NR-2/2026/14", authority="memo",
                        state="published", valid_from=date(2026, 12, 1), valid_to=None,
                        applies_by="none", access="staff", extraction_method="text",
                        evidence_status="trusted", region="Delhi NCR",
                    ))
            except Exception as exc:
                excluded.append({"source_id": memo_path.name, "reason": f"parse_error:{type(exc).__name__}"})

        # 7. Weekly Bulletins (staff only)
        bdir = documents_dir / "11_Weekly_Bulletins"
        if bdir.exists():
            for bpath in sorted(bdir.glob("bulletin_*.md")):
                try:
                    body = _clean_text(bpath.read_text(encoding="utf-8"))
                    if not body:
                        continue
                    bdate = bpath.stem.replace("bulletin_", "")
                    add_chunk(EvidenceChunk(
                        source_id=bpath.name, locator=f"bulletin {bdate}", text=body,
                        family="bulletin", version=bdate, authority="bulletin",
                        state="published", valid_from=_parse_iso(bdate), valid_to=None,
                        applies_by="none", access="staff", extraction_method="text",
                        evidence_status="trusted",
                    ))
                except Exception as exc:
                    excluded.append({"source_id": bpath.name, "reason": f"parse_error:{type(exc).__name__}"})

        return cls(chunks, excluded)

    def retrieve(
        self,
        query: str,
        role: str,
        *,
        top_k: int = 5,
        wording_version: str | None = None,
        as_of: date | None = None,
        min_score: float = 3.2,
    ) -> list[RetrievedHit]:
        """Role-filtered, date-filtered, authority-reranked Top-K BM25 retrieval."""
        if not self._bm25 or not query.strip():
            return []
        core_tokens = _tokenize(query, expand_synonyms=False)
        if not core_tokens:
            return []
        expanded_tokens = _tokenize(query, expand_synonyms=True)
        raw_scores = self._bm25.get_scores(expanded_tokens)

        core_set = frozenset(core_tokens)
        expanded_set = frozenset(expanded_tokens)
        q_lower = " ".join(query.lower().split())

        scored: list[RetrievedHit] = []
        for idx, chunk in enumerate(self.chunks):
            base = float(raw_scores[idx])
            if exclusion_reason(chunk, role) is not None:
                continue
            if chunk.family == "policy_wording" and wording_version and chunk.version != wording_version:
                continue
            if as_of is not None and chunk.applies_by == "event_date" and not in_window(chunk, as_of):
                continue

            overlap_core = core_set & self._chunk_token_sets[idx]
            overlap_exp = expanded_set & self._chunk_token_sets[idx]
            if not overlap_exp:
                continue
            # Small-corpus BM25 IDF guard (when N < 5, df == N collapses IDF to ~0).
            if base <= 0.0:
                if len(self.chunks) < 5 and len(overlap_exp) >= 1:
                    base = 2.0 * len(overlap_exp)
                else:
                    continue
            # Prevent weak single-generic-word false positives on multi-word queries.
            if len(core_set) >= 2 and len(overlap_exp) < 2 and base < 6.0:
                continue

            score = base * _AUTHORITY_BOOST.get(chunk.authority, 1.0)
            if chunk.family == "policy_wording" and not wording_version:
                score *= _VERSION_BOOST.get(chunk.version or "", 1.0)
            # Heading / phrase bonus when query terms appear in the opening 90 chars of the clause
            lead = chunk.text[:95].lower()
            if any(t in lead for t in overlap_core):
                score *= 1.18
            if chunk.locator.lower() in q_lower:
                score *= 1.35

            if score >= min_score:
                scored.append(RetrievedHit(chunk=chunk, score=round(score, 3), matched_terms=tuple(sorted(overlap_exp))))

        scored.sort(key=lambda h: (-h.score, h.chunk.source_id, h.chunk.locator))

        # Deduplicate identical clause locators across policy wording versions (keep highest-ranked version)
        deduped: list[RetrievedHit] = []
        seen_keys: set[tuple[str, str]] = set()
        for hit in scored:
            key = (hit.chunk.family, hit.chunk.locator) if hit.chunk.family == "policy_wording" else (hit.chunk.source_id, hit.chunk.locator)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            deduped.append(hit)
            if len(deduped) >= top_k:
                break
        return deduped
