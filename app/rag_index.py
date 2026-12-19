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
import difflib
import math
import xml.etree.ElementTree as ET

import snowballstemmer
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
    "injured": ("injury", "bodily"),
    "injury": ("bodily",),
    "injuries": ("injury", "bodily"),
    "pedestrian": ("third", "party", "person"),
    "passenger": ("person",),
    "cyclist": ("third", "party", "person"),
    "taxi": ("hire", "reward"),
    "cab": ("hire", "reward"),
    "uber": ("hire", "reward"),
    "ola": ("hire", "reward"),
    "rideshare": ("hire", "reward"),
    "write-off": ("total", "loss", "salvage", "constructive"),
    "totalled": ("total", "loss", "constructive"),
    "drive": ("driver", "driven", "driving"),
    "driving": ("driver", "driven", "drive"),
    "driver": ("driving", "driven", "drive"),
    "crash": ("collision", "accident"),
    "crashed": ("collision", "accident"),
    "hurt": ("injury", "bodily"),
    "steal": ("theft", "stolen"),
    "steals": ("theft", "stolen"),
    "stole": ("theft", "stolen"),
}

# Words that appear in almost every motor-insurance question and therefore say nothing about its
# subject ("is X covered under my car policy?"). They still help ranking, but a chunk that matches
# only these words never counts as evidence for an answer.
GENERIC_QUERY_TERMS: frozenset[str] = frozenset({
    "about", "all", "and", "any", "anything", "applies", "apply", "are", "benefit", "benefits",
    "can", "car", "cars", "claim", "claims", "clause", "clauses", "could", "cover", "coverage",
    "covered", "covers", "damage", "damaged", "damages", "detail", "details", "did", "does",
    "everything", "excluded", "exclusion", "exclusions", "explain", "for", "from", "general",
    "get", "have", "help", "how", "include", "included", "includes", "insurance", "insured",
    "into", "lanesure", "loss", "losses", "may", "mean", "means", "mine", "motor", "not", "option",
    "options", "our", "own", "package", "part", "parts", "plan", "please", "policies", "policy",
    "private", "rule", "rules", "say", "says", "section", "should", "something", "tell", "that",
    "the", "their", "them", "these", "they", "this", "type", "types", "under", "vehicle",
    "vehicles", "version", "what", "when", "where", "which", "who", "why", "will", "with",
    "wording", "work", "works", "would", "you", "your", "pay", "pays", "paid", "payable",
    "happen", "happens", "happened", "regarding", "towards", "applicable", "allowed", "possible",
    "also", "still", "just", "really", "actually", "want", "know", "need", "okay", "ok", "yes",
    "lanesures", "insurer", "company", "case", "situation", "able", "per", "accident", "accidents",
    "incident", "incidents",
    # everyday filler that carries no subject ("if someone ... happened ... is it worth it")
    "someone", "somebody", "anyone", "anybody", "everyone", "everybody", "thing", "things", "stuff",
    "kind", "sort", "much", "many", "some", "every", "each", "other", "another", "such", "very",
    "happening", "worth", "make", "makes", "made", "take", "takes", "took", "give", "given", "gets",
    "got", "going", "goes", "went", "come", "comes", "came", "like", "now", "then", "here", "while",
    "being", "been", "having", "doing", "done", "also", "only", "even", "ever", "any", "whether",
    "exactly", "basically", "generally", "usually", "normally", "currently", "regard", "respect",
    "case", "cases", "situation", "situations", "scenario", "example", "eg", "etc", "kindly", "pls",
    "plz", "without", "hi", "hello", "hey", "thanks", "thank", "sir", "madam", "dear", "guys", "team", "bro",
})
# Common English function words and light verbs (the standard English stopword list plus everyday
# verbs). They never name what a question is about, so they are kept out of the subject.
_COMMON_ENGLISH: frozenset[str] = frozenset("""
i me my myself we our ours ourselves you your yours yourself yourselves he him his himself she her hers
herself it its itself they them their theirs themselves what which who whom this that these those am is
are was were be been being have has had having do does did doing a an the and but if or because as until
while of at by for with about against between into through during before after above below to from up
down in out on off over under again further then once here there when where why how all both each few
more most other some such no nor not only own same so than too very can will just don should now
would could might must shall may also ever even still yet already really quite rather almost
whatever whenever wherever whoever however anyway alright nope wait sorry uh um umm uhh er erm ah hmm
list lists listed listing check checks checked find found view display provide mention name names
existing current active recent
consider considered considering count counts counted catch catches caught
decide decides decided mean meant happen happened happens happening
use uses using need needs needed want wants wanted know knows think thinks see seen look looks say said
tell told ask asked work worked seem seems feel try tried keep kept let lets put puts show shown
understand understood explain explained apply applied applicable allow allowed possible actually
basically generally usually normally currently kindly please pls plz thanks thank okay ok yes
""".split())
# A term present in more than this share of chunks is treated as boilerplate for this corpus.
_GENERIC_DF_SHARE = 0.12
_MIN_SUBJECT_COVERAGE = 0.5
_SYNONYM_ONLY_FACTOR = 0.65  # match only via synonyms while the literal word exists elsewhere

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


_STEMMER = snowballstemmer.stemmer("english")


def _stem(tok: str) -> str:
    """Fold inflections so injuries/injury, tyres/tyre, damaged/damage and covered/cover meet.

    Only alphabetic tokens of 4+ letters are stemmed (clause codes, amounts and versions are kept).
    Plural "-ings" nouns keep their noun form ("belongings" -> "belonging"), so they never collide
    with an unrelated verb ("belongs" -> "belong"), and "-al" adjectives keep theirs.
    """
    if len(tok) < 4 or not tok.isalpha():
        return tok
    if tok.endswith("ings") and len(tok) > 6:
        return tok[:-1]
    # Adjectives in "-al" keep their form: "personal" is not "person", "accidental" not "accident".
    if tok.endswith("als") and len(tok) > 6:
        return tok[:-1]
    if tok.endswith("al") and len(tok) > 5:
        return tok
    return _STEMMER.stemWord(tok)


# Generic words that never name a topic, even in a question that has no other subject.
_NON_TOPIC: frozenset[str] = frozenset(_stem(w) for w in (
    "policy", "policies", "claim", "claims", "car", "cars", "vehicle", "vehicles", "insurance", "insured",
    "lanesure", "wording", "rule", "rules", "section", "clause", "clauses", "part", "parts", "motor",
    "private", "package", "plan", "detail", "details", "general", "type", "types", "option", "options",
    "cover", "covers", "covered", "coverage",
))
_DEFINITION_Q = re.compile(r"\b(?:what (?:is|are|does)|meaning of|define|definition|considered|counts? as|stand for)\b", re.I)

def _heading_text(text: str) -> str:
    """The part/chapter heading in brackets plus the defined term of a definition clause."""
    head = ""
    m = re.match(r"^\[([^\]]+)\]\s*", text)
    if m:
        head, text = m.group(1), text[m.end():]
    body = re.sub(r"^(?:[A-Z]\d{1,2}|\d{1,2}\.\d{1,2})\s+", "", text)
    d = re.match(r"^([A-Za-z][A-Za-z ()'-]{1,60}?)(?::|\s+means\b)", body)
    return f"{head} {d.group(1) if d else ''}".strip()


def _raw_terms(text: str) -> list[str]:
    raw = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)?", text.lower())
    out: list[str] = []
    for tok in raw:
        if len(tok) <= 1 or tok in _STOPWORDS:
            continue
        out.append(tok)
        if "-" in tok:
            out.extend(p for p in tok.split("-") if len(p) > 1 and p not in _STOPWORDS)
    return out


def _min_span(seq: tuple[str, ...], groups: list[frozenset[str]]) -> int:
    """Length of the shortest window of `seq` containing one token from every group."""
    if len(groups) < 2:
        return 0
    best = len(seq) + 1
    last: dict[int, int] = {}
    for pos, tok in enumerate(seq):
        for gi, g in enumerate(groups):
            if tok in g:
                last[gi] = pos
        if len(last) == len(groups):
            best = min(best, pos - min(last.values()) + 1)
    return best if best <= len(seq) else len(seq)


def _tokenize(text: str, *, expand_synonyms: bool = False) -> list[str]:
    tokens: list[str] = []
    for tok in _raw_terms(text):
        tokens.append(_stem(tok))
        if expand_synonyms and tok in _SYNONYMS:
            tokens.extend(_stem(s) for s in _SYNONYMS[tok])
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
    # Reranker evidence: IDF share of the question's subject terms this chunk matches (1.0 when the
    # question has no subject terms), and which subject terms it missed.
    subject_coverage: float = 1.0
    missing_subject: tuple[str, ...] = ()
    seen_subject_missing: tuple[str, ...] = ()
    # Smallest run of chunk tokens that holds every matched subject term (0 when fewer than two match).
    subject_span: int = 0


@dataclass(frozen=True)
class QueryProfile:
    """Stemmed view of a question, split into subject terms and insurance boilerplate."""
    core: tuple[str, ...]
    subject: tuple[str, ...]
    generic: tuple[str, ...]
    expansions: dict[str, frozenset[str]]
    bigrams: tuple[tuple[str, str], ...]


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
        self._chunk_leads: list[frozenset[str]] = [frozenset(_tokenize(c.text[:95])) for c in self.chunks]
        self._chunk_seqs: list[tuple[str, ...]] = [tuple(_tokenize(c.text)) for c in self.chunks]
        self._chunk_headings: list[tuple[str, ...]] = [tuple(_tokenize(_heading_text(c.text))) for c in self.chunks]
        df: dict[str, int] = {}
        for toks in self._chunk_token_sets:
            for t in toks:
                df[t] = df.get(t, 0) + 1
        self._df = df
        n = len(self.chunks)
        self._idf_unseen = math.log((n + 1) / 0.5) if n else 1.0
        generic = {_stem(t) for t in GENERIC_QUERY_TERMS} | set(GENERIC_QUERY_TERMS)
        if n >= 50:  # corpus-level boilerplate only means something on a real corpus
            generic |= {t for t, c in df.items() if c / n > _GENERIC_DF_SHARE}
        self._generic = frozenset(generic)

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

    def idf(self, term: str) -> float:
        c = self._df.get(term, 0)
        if c == 0:
            return self._idf_unseen
        return math.log((len(self.chunks) + 1) / (c + 0.5))

    def _term_seen(self, term: str, expansions: frozenset[str]) -> bool:
        return self._df.get(term, 0) > 0 or any(self._df.get(e, 0) > 0 for e in expansions)

    def looks_like_typo(self, term: str) -> bool:
        """True when an unseen term is one small edit away from a word the documents use."""
        if len(term) < 5:  # short words ("seed", "pipe") are too close to real words to call typos
            return False
        return bool(difflib.get_close_matches(term, self._df.keys(), n=1, cutoff=0.88))

    def _term_idf(self, term: str, expansions: frozenset[str]) -> float:
        """IDF of a subject term, using its rarest synonym present in the corpus when it is absent itself."""
        if self._df.get(term, 0) > 0:
            return self.idf(term)
        present = [self.idf(e) for e in expansions if self._df.get(e, 0) > 0]
        return min(present) if present else self._idf_unseen

    def profile(self, query: str) -> QueryProfile:
        """Split a question into subject terms (what it is about) and generic insurance words."""
        core: list[str] = []
        subject: list[str] = []
        generic: list[str] = []
        expansions: dict[str, frozenset[str]] = {}
        compound_parts: set[str] = set()
        for raw in re.findall(r"[a-z0-9]+-[a-z0-9]+", query.lower()):
            compound_parts.update(raw.split("-"))
        for raw in _raw_terms(query):
            st = _stem(raw)
            core.append(st)
            # A hyphenated compound ("write-off", "night-time") is one subject; its parts are only
            # ranking hints, so "write" or "off" alone can never stand in for it.
            if (raw in GENERIC_QUERY_TERMS or raw in _COMMON_ENGLISH or st in self._generic
                    or ("-" not in raw and raw in compound_parts)):
                if st not in generic:
                    generic.append(st)
                continue
            if any(ch.isdigit() for ch in st) and self._df.get(st, 0) == 0:
                continue  # IDs, amounts and dates the documents never contain are not a subject
            if st not in subject:
                subject.append(st)
            syn = frozenset(_stem(x) for x in _SYNONYMS.get(raw, ()))
            expansions[st] = expansions.get(st, frozenset()) | syn
        bigrams = tuple(zip(core, core[1:]))
        return QueryProfile(tuple(core), tuple(subject), tuple(generic), expansions, bigrams)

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
        """Role/date-filtered BM25 candidates, reranked by subject-term evidence and authority.

        Stage 1 scores every chunk with BM25 over subject terms (plus synonyms) and, at a quarter of
        the weight, over generic insurance words. Stage 2 reranks the candidates on how much of the
        question's subject they actually contain (IDF-weighted), adjacent-phrase matches, subject
        words in the clause heading, document authority and the caller's role. A chunk that matches
        under half of the subject (by IDF) is dropped, so boilerplate overlap ("cover", "damage",
        "claim") or a homonym ("Head of Claims" for "head injuries") is never evidence on its own.
        """
        if not self._bm25 or not query.strip():
            return []
        prof = self.profile(query)
        if not prof.core:
            return []
        subj_terms = list(prof.subject)
        for st in prof.subject:
            subj_terms.extend(prof.expansions.get(st, ()))
        subj_scores = self._bm25.get_scores(subj_terms) if subj_terms else None
        gen_terms = list(prof.generic)
        if not prof.subject:
            for raw in _raw_terms(query):
                gen_terms.extend(_stem(x) for x in _SYNONYMS.get(raw, ()))
        gen_scores = self._bm25.get_scores(gen_terms) if gen_terms else None
        subj_idf = {t: self._term_idf(t, prof.expansions.get(t, frozenset())) for t in prof.subject}
        seen_subject = [t for t in prof.subject if self._term_seen(t, prof.expansions.get(t, frozenset()))]
        subj_mass = sum(subj_idf.values())
        seen_mass = sum(subj_idf[t] for t in seen_subject)
        q_lower = " ".join(query.lower().split())
        core_set = frozenset(prof.core)
        is_definition_q = bool(_DEFINITION_Q.search(query))
        topic_terms: set[str] = set()
        if not prof.subject:
            for raw in _raw_terms(query):
                st = _stem(raw)
                if st in _NON_TOPIC or raw in _COMMON_ENGLISH:
                    continue
                topic_terms.add(st)
                topic_terms.update(_stem(x) for x in _SYNONYMS.get(raw, ()))

        scored: list[RetrievedHit] = []
        for idx, chunk in enumerate(self.chunks):
            if exclusion_reason(chunk, role) is not None:
                continue
            if chunk.family == "policy_wording" and wording_version and chunk.version != wording_version:
                continue
            if as_of is not None and chunk.applies_by == "event_date" and not in_window(chunk, as_of):
                continue
            toks = self._chunk_token_sets[idx]
            overlap = core_set & toks
            matched_subject = [
                t for t in prof.subject if t in toks or (prof.expansions.get(t, frozenset()) & toks)
            ]
            if prof.subject:
                # Stage-2 gate: the chunk must carry at least half of the subject the corpus knows about.
                # Words the corpus never uses cannot be matched by any chunk, so they do not block
                # retrieval here; they are reported in `subject_coverage` for the answer stage.
                if not matched_subject or not seen_mass:
                    continue
                matched_mass = sum(subj_idf[t] for t in matched_subject)
                ratio = matched_mass / seen_mass
                # Long questions spread their subject over many words; three or more shared subject
                # words are strong evidence even when they are under half the IDF mass.
                if ratio < _MIN_SUBJECT_COVERAGE and not (len(matched_subject) >= 3 and ratio >= 0.35):
                    continue
                coverage = matched_mass / subj_mass
            else:
                # Only boilerplate words in the question ("what does own damage mean?", "what are the
                # exclusions?"): accept a chunk only when its heading opens with that topic, either an
                # adjacent word pair of the question or a topic word (or its synonym).
                coverage = 1.0
                head = self._chunk_headings[idx]
                head_pairs = set(zip(head, head[1:]))
                if not (any(bg in head_pairs for bg in prof.bigrams) or (topic_terms & set(head))):
                    continue
            gen = float(gen_scores[idx]) if gen_scores is not None else 0.0
            base = (float(subj_scores[idx]) + 0.25 * gen) if subj_scores is not None else gen
            if base <= 0.0:
                if len(self.chunks) < 5 and overlap:
                    base = 2.0 * len(overlap)  # tiny-corpus IDF guard (df == N collapses IDF)
                else:
                    continue
            score = base * (0.4 + 0.6 * coverage)
            score *= _AUTHORITY_BOOST.get(chunk.authority, 1.0)
            if role == "customer" and chunk.family == "claims_manual":
                score *= 0.92  # customers: the governing wording outranks the desk manual on equal evidence
            if chunk.family == "policy_wording" and not wording_version:
                score *= _VERSION_BOOST.get(chunk.version or "", 1.0)
            # A clause that uses the caller's own word beats one reached only through a synonym, when
            # the documents do use that word ("flood" in C1 outranks "water" in an engine exclusion).
            if matched_subject and all(
                t not in toks and self._df.get(t, 0) > 0 for t in matched_subject
            ):
                score *= _SYNONYM_ONLY_FACTOR
            lead = self._chunk_leads[idx]
            if matched_subject and any(t in lead for t in matched_subject):
                score *= 1.18
            if is_definition_q and matched_subject and set(matched_subject) & set(self._chunk_headings[idx]):
                score *= 1.3  # "what is X?" prefers the clause that defines X
            seq = self._chunk_seqs[idx]
            pairs = set(zip(seq, seq[1:]))
            if any(bg in pairs for bg in prof.bigrams if bg[0] != bg[1]):
                score *= 1.12
            if chunk.locator.lower() in q_lower:
                score *= 1.35

            # Boilerplate words now count at a quarter weight, so a chunk that carries the subject
            # needs a lower raw floor than one matched on boilerplate alone.
            if score >= (min_score * 0.6 if matched_subject else min_score):
                missing = tuple(t for t in prof.subject if t not in matched_subject)
                seen_missing = tuple(t for t in missing if t in seen_subject)
                span = _min_span(seq, [frozenset({t}) | prof.expansions.get(t, frozenset()) for t in matched_subject])
                scored.append(RetrievedHit(
                    chunk=chunk,
                    score=round(score, 3),
                    matched_terms=tuple(sorted(overlap | set(matched_subject))),
                    subject_coverage=round(coverage, 3),
                    missing_subject=missing,
                    seen_subject_missing=seen_missing,
                    subject_span=span,
                ))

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
