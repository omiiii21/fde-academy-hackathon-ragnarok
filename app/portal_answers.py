"""Session-bound portal record, portfolio & conversational assistant lookups.

Handles:
1. Self-service portal records (`IN-26-*` claims, `LS-SELF-*` vehicles) stored in PortalStore.
2. Natural customer portfolio listings ("what vehicles/policies/claims do I have?"), with
   typo-tolerant normalization ("vehciles", "cliams", "poilcy", "deductable", "expriy", etc.).
3. Seeded (`LS-PC-*`) and self-added (`LS-SELF-*`) vehicle/policy lookups by policy number,
   vehicle make/model/registration number (including minor typos), or multi-turn follow-up
   ("for this vehicle how idv do i have", "when does it expire?", "what add-ons/NCB/wording?").
4. Bare seeded claim IDs (`CL-*`) delegated cleanly to AskService's status workflow.
5. Natural conversational chatbot intents (greetings, "how are you", "what can you do for me",
   profile/account details, portal how-to guidance, thanks & goodbyes) — always strictly AFTER
   safety refusals (action_request, restricted, out_of_scope, legal_advice) and never polluting
   POST /ask or Citation Grounding Integrity SLO metrics.

Never touches POST /ask benchmark routing, never leaks another customer's records, and never
passes portal-private identifiers to any remote model.
"""
from __future__ import annotations

import difflib
import logging
import re
import threading
import time
import uuid
from datetime import date
from typing import Any

log = logging.getLogger("claimsdesk")

from contract import AskRequest, AskResponse, User, validate_response
from evidence import EvidenceUnavailable, select_clause
from handbooks.base import REFUSAL_ACTION, REFUSAL_OTHERS, REFUSAL_RESTRICTED, REFUSAL_SCOPE
from handbooks.desk_rules import f1_limit
from money import ScheduleParseError, format_inr
from service import Trace

_REF = re.compile(r"\b(?:IN-\d{2}|LS-SELF)-[A-F0-9]{6}\b", re.I)
_PREFIX = re.compile(r"\b(?:IN-\d|LS-SELF-)", re.I)
_SEEDED_POLICY = re.compile(r"\bLS-PC-\d{2}-\d{6}\b", re.I)
_SEEDED_CLAIM = re.compile(r"\bCL-\d{2}-\d{7}\b", re.I)
_SEEDED = re.compile(r"\b(?:CL|CU|LS-PC|SV|PY|GR|ST)-\d", re.I)
_FOLLOWUP = re.compile(
    r"\b(?:it|its|that|this|vehicle|car|status|payout|pay|surveyed|estimate|idv|insured declared"
    r"|expir\w*|end date|valid|start date|add[ -]?ons?|premium|voluntary|deductible|ncb|no claim bonus"
    r"|wording|version|registration|reg ?no|plate|engine|cc)\b",
    re.I,
)
_HANDBOOK_RULES = re.compile(
    r"\b(?:depreciat\w*|towing|flatbed|flood|hydrostatic|total loss|constructive|cashless|network garage"
    r"|lost rc|registration certificate|settlement time|how long|how many days|clause|section|circular"
    r"|manual|faq|endorsement|grievance|complaint|ombudsman|escalat\w*|legal|lawyer|court|sue|fraud|siu"
    r"|payable|payout|what will lanesure pay|how much will lanesure pay|survey|intimat\w* deadline"
    r"|compulsory deductible|cover(?:ed|age|s)?\b|exclusion|excluded|after a claim|third claim)\b",
    re.I,
)
_POLICY_ATTR = re.compile(
    r"\b(?:idv|insured declared|insured value|expir\w*|end date|valid until|valid till|validity|renewal"
    r"|start date|commenc\w*|inception|premium|voluntary|deductible|ncb|no claim bonus|add[ -]?ons?"
    r"|zero[ -]?dep|nil[ -]?dep|consumables?|engine protect|wording|version|registration(?: no| number| date)?"
    r"|reg(?:istration)? ?no|number plate|plate|engine ?cc|engine capacity|cc|details|summary|info)\b",
    re.I,
)
_LIST_VEHICLES = re.compile(
    r"\b(?:what(?:ever)?|which|list|show|see|all|tell me(?: about)?|how many)\b.{0,36}\b(?:vehicles?|cars?|polic(?:y|ies))\b"
    r"|\bmy (?:insured |active |motor |auto |car |vehicle |existing |current )*(?:vehicles?|cars?|polic(?:y|ies))\b"
    r"|\b(?:active|insured|registered|current|motor|existing)\s+(?:vehicles?|cars?|polic(?:y|ies))\b"
    r"|\b(?:vehicles?|cars?|polic(?:y|ies))\s+(?:that\s+)?(?:do\s+)?i\s+(?:have|own|hold)\b"
    r"|\bdo i (?:have|own) (?:any )?(?:active |insured |motor )*(?:vehicles?|cars?|polic(?:y|ies))\b",
    re.I,
)
_LIST_CLAIMS = re.compile(
    r"\b(?:what(?:ever)?|which|list|show|see|all|tell me(?: about)?|how many)\b.{0,32}\bclaims?\b|\bmy (?:open |active |recent |motor )?claims?\b"
    r"|\b(?:open|active|recent|all|settled|pending)\s+claims?\b"
    r"|\bclaims?\s+(?:that\s+)?(?:do\s+)?i\s+(?:have|filed|raised)\b"
    r"|\bdo i have (?:any )?(?:open |active |recent )?claims?\b",
    re.I,
)
_LIST_PAYMENTS = re.compile(
    r"\b(?:recent|my|all|list|show|see|what(?:ever)?|which|check)\b.{0,26}\b(?:settlement\s+)?(?:payouts?|payments?|settlements?)\b"
    r"|\b(?:settlement\s+payouts?|payout\s+history|payment\s+history|settled\s+payouts?)\b",
    re.I,
)
_LIST_GRIEVANCES = re.compile(
    r"\b(?:my|recent|open|active|all|what(?:ever)?|which|list|show|see|do i have(?: any)?)\b.{0,22}\b(?:grievances?|complaints?)\b",
    re.I,
)
# A portfolio listing asks about the caller's own records ("what vehicles do I have", "show my
# policies"), so after removing the listing words nothing else may be left. Any remaining content word
# ("the claim policy on tyres", "if my car is stolen", "does my NCB transfer") makes it a rule question.
_LISTING_FILLER = frozenset("""
what whatever which list listed listing show see view display check get find all tell me about how many
do does did i have has own owned hold held got filed raised received my mine the a an of are is were was
there that currently current existing now active valid registered insured linked attached on file with
you lanesure aria please pls kindly can could would will give any number numbers count total in under
right vehicles vehicle cars car motor auto insurance private package comprehensive policies policy
claims claim details summary its their ones one account open recent settled pending history status
payouts payout payments payment settlements settlement grievances grievance complaints complaint
uh um umm uhh er erm ah ahh hmm hey hi hello ok okay alright well so just also and or no nope wait
actually sorry name names
""".split())
_SPOKEN_FILLER_RE = re.compile(r"\b(?:uh+|um+|uhh+|er+|erm+|ah+|hmm+)\b[,.\s]*", re.I)
_LEADING_SPOKEN_NOISE_RE = re.compile(
    r"^\s*(?:(?:hey|hi|hello|ok|okay|alright|well|so|oh|no|nope|wait|actually|sorry)\b[,:\s]*|(?:hey\s+)?aria\b[,:\s]*)+",
    re.I,
)
_SPOKEN_CORRECTION_RE = re.compile(
    r"(?:[?!.,]\s*|\s+)(?:no|nope|wait|actually|sorry|i mean|meant)\b[,:\s]+(.+)$",
    re.I,
)
_RULE_QUESTION = re.compile(
    r"\b(?:rules?|polic(?:y|ies)\s+(?:on|for|about|regarding|towards?|around)|claim polic(?:y|ies)"
    r"|if|whether|what happens|how (?:does|do|is|are|will)|how long|sla|timeline|time|days|hours"
    r"|in case|transfer\w*|sell|sold|sale|stolen|theft|resolve|escalat\w*|ombudsman"
    r"|documents?|papers?|need(?:ed)?|required?|allowed|apply|applies|eligib\w*|work|works)\b",
    re.I,
)


def _strip_spoken_noise(question: str) -> str:
    """Remove spoken hesitation fillers ('uh', 'um'), leading self-corrections ('no ...'), and mid-utterance pivots."""
    cleaned = _SPOKEN_FILLER_RE.sub(" ", question or "")
    cleaned = _LEADING_SPOKEN_NOISE_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    m = _SPOKEN_CORRECTION_RE.search(cleaned)
    if m and not _RULE_QUESTION.search(cleaned):
        tail = m.group(1).strip()
        if re.search(r"\b(?:vehicles?|cars?|polic(?:y|ies)|claims?|payouts?|payments?|settlements?|grievances?|complaints?)\b", tail, re.I):
            return tail
    return cleaned


def _is_portfolio_listing(question: str, pattern: re.Pattern[str]) -> bool:
    """True only when the question is purely a request to list the caller's own records."""
    normalized = _strip_spoken_noise(question)
    if not pattern.search(normalized) or _RULE_QUESTION.search(normalized):
        return False
    words = re.findall(r"[a-z]+", normalized.lower())
    return bool(words) and all(w in _LISTING_FILLER for w in words)


_SELF_POSSESSIVE = re.compile(
    r"\b(?:this|that|the|my)\s+(?:vehicle|car|policy)\b|\bdo i have\b|\b(?:for|is|does|has|on)\s+(?:it|this|that)\b|\bits\b",
    re.I,
)
_BARE_SEEDED_POLICY = re.compile(
    r"^\s*(?:(?:show|tell me about|details(?: of| for)?|info(?: on| for)?|check|view|policy)\s+)*"
    r"(LS-PC-\d{2}-\d{6})\s*[?.!]*\s*$",
    re.I,
)
_BARE_SEEDED_CLAIM = re.compile(
    r"^\s*(?:(?:show|tell me about|details(?: of| for)?|info(?: on| for)?|check|view|claim)\s+)*"
    r"(CL-\d{2}-\d{7})\s*[?.!]*\s*$",
    re.I,
)

# --- Conversational patterns ---
_GREETING = re.compile(
    r"^(?:hi+|hello+|hey+|heyy+|hola|namaste|yo|sup|greetings|good (?:morning|afternoon|evening|day))"
    r"(?:[\s,!?.]+(?:there|bot|assistant|lanesure|team|buddy|friend))*"
    r"[\s,!?.]*$",
    re.I,
)
_GREETING_LEAD = re.compile(
    r"\b(?:hi+|hello+|hey+|hola|namaste|good (?:morning|afternoon|evening))\b",
    re.I,
)
_HOW_ARE_YOU = re.compile(
    r"\b(?:how (?:are|r) (?:you|u)|how'?s it going|how (?:you|u) doing|how do (?:you|u) do"
    r"|what'?s up|wassup|all good)\b",
    re.I,
)
_CAPABILITIES = re.compile(
    r"\b(?:what can (?:you|u) do|what do (?:you|u) do|how can (?:you|u) help|what can i ask"
    r"|who are (?:you|u)|what are (?:you|u)|help me|show (?:me )?(?:help|menu|options|commands)"
    r"|^(?:help|menu|options|commands)\??$)\b",
    re.I,
)
_THANKS = re.compile(
    r"^(?:thanks?(?: a lot| so much| very much)?|thank (?:you|u)(?: so much| very much)?|thx|ty|tysm"
    r"|appreciate it|cheers|awesome|great|nice|perfect|cool|ok(?:ay)?|got it|sounds good|understood|alright)"
    r"[\s!?.]*$",
    re.I,
)
_GOODBYE = re.compile(
    r"^(?:bye+|goodbye|good night|see (?:you|ya|u)(?: later)?|take care|cya|exit|quit)[\s!?.]*$",
    re.I,
)
_WHO_AM_I = re.compile(
    r"\b(?:who am i|my (?:profile|account|details|customer id|email|phone)|what is my (?:name|id|customer id|account|role))\b",
    re.I,
)
_HOW_TO_ADD_VEHICLE = re.compile(
    r"\b(?:how (?:do i|can i|to) (?:add|register) (?:a |my |new )?(?:vehicle|car|policy))\b",
    re.I,
)
_HOW_TO_RAISE_CLAIM = re.compile(
    r"\b(?:how (?:do i|can i|should i|to) (?:raise|file|submit|open|intimate|start|make) (?:a |my |new )?(?:motor |car |own[- ]damage )?claim)\b",
    re.I,
)
_CONTACT_HELPLINE = re.compile(
    r"\b(?:helpline|customer care|support (?:email|hours|number|desk)|contact (?:lanesure|support|claims desk))\b",
    re.I,
)
_TALK_TO_HUMAN = re.compile(
    r"\b(?:(?:talk|speak|chat|connect|transfer)\s+(?:me\s+)?(?:to|with)\s+(?:a\s+|an\s+)?(?:human|person|agent|specialist|representative|someone|support|claims desk)"
    r"|(?:human|live)\s+(?:agent|person|support|representative|specialist|help)"
    r"|(?:real|actual)\s+(?:human|person)"
    r"|(?:i\s+(?:want|need)\s+(?:a\s+|to\s+(?:talk|speak)\s+to\s+(?:a\s+|an\s+)?)?human))\b",
    re.I,
)
_AFFIRMATIVE_HUMAN = re.compile(
    r"^\s*(?:yes+|yeah+|yep+|yup+|sure|please|yes\s+please|ok(?:ay)?|alright|go\s+ahead"
    r"|connect\s+me|transfer\s+me|please\s+do|i\s+would|yes\s+i\s+(?:would|want\s+to|do)"
    r"|yes[\s,]+(?:connect|transfer|talk|speak).*)\s*[!.?]*\s*$",
    re.I,
)
_DECLINE_HUMAN = re.compile(
    r"^\s*(?:no+|nope|nah|no\s+thanks?|no\s+thank\s+you|not\s+now|never\s*mind|cancel"
    r"|no\s+need|it'?s\s+ok(?:ay)?|i'?m\s+good)\s*[!.?]*\s*$",
    re.I,
)
_DAMAGE_ACTION_CUE = re.compile(
    r"\b(?:what (?:can|should|do) i do|what (?:are )?(?:my |the )?next steps?"
    r"|how (?:do|can|should) i (?:proceed|claim|handle|go about|start)"
    r"|what (?:are )?my options|what now|what happens next|how to proceed)\b",
    re.I,
)
_DAMAGE_SUBJECT_CUE = re.compile(
    r"\b(?:dent(?:s|ed|ing)?|scratch(?:es|ed|ing)?|bumper|doors?|fender|bonnet|hood|boot|trunk"
    r"|panel|mirrors?|windshield|windscreen|glass|headlights?|tail ?lights?"
    r"|hit|crash(?:ed)?|collision|accident|damage(?:d|s)?|smash(?:ed)?|bent|broken|scuffed)\b",
    re.I,
)
_DAMAGE_COVERAGE_GUARD = re.compile(
    r"\b(?:covered|coverage|cover|excluded|exclusion|exclusions|pay|pays|paid|payable|payout"
    r"|already there|pre-?existing|before my|wear and tear|depreciat\w*|deductible|idv|total loss)\b",
    re.I,
)

# Ephemeral per-session tracker so saying "yes" right after ARIA asks "Would you like to talk to a
# human?" connects directly to the Claims Desk handoff card (stores no PII, bounded & TTL-expired).
_HUMAN_OFFER_LOCK = threading.Lock()
_HUMAN_OFFERS: dict[tuple[str, str], float] = {}
_HUMAN_OFFER_TTL_S = 600.0
_HUMAN_OFFER_CAP = 512


def _human_offer_key(profile_id: str, conversation_id: str | None) -> tuple[str, str]:
    return (str(profile_id or ""), str(conversation_id or "default"))


def record_human_offer_state(profile_id: str, conversation_id: str | None, resp: AskResponse, trace: Trace) -> None:
    key = _human_offer_key(profile_id, conversation_id)
    now = time.monotonic()
    offered = (not resp.refused) and (
        trace.outcome == "not_found" or "talk to a human" in (resp.answer or "").lower()
    )
    with _HUMAN_OFFER_LOCK:
        if offered:
            _HUMAN_OFFERS[key] = now
            if len(_HUMAN_OFFERS) > _HUMAN_OFFER_CAP:
                cutoff = now - _HUMAN_OFFER_TTL_S
                stale = [k for k, ts in _HUMAN_OFFERS.items() if ts < cutoff]
                for k in stale:
                    _HUMAN_OFFERS.pop(k, None)
                while len(_HUMAN_OFFERS) > _HUMAN_OFFER_CAP:
                    _HUMAN_OFFERS.pop(next(iter(_HUMAN_OFFERS)))
        else:
            _HUMAN_OFFERS.pop(key, None)


def has_pending_human_offer(profile_id: str, conversation_id: str | None) -> bool:
    key = _human_offer_key(profile_id, conversation_id)
    now = time.monotonic()
    with _HUMAN_OFFER_LOCK:
        ts = _HUMAN_OFFERS.get(key)
        if ts is None:
            return False
        if now - ts > _HUMAN_OFFER_TTL_S:
            _HUMAN_OFFERS.pop(key, None)
            return False
        return True


def clear_human_offer_state(profile_id: str, conversation_id: str | None) -> None:
    key = _human_offer_key(profile_id, conversation_id)
    with _HUMAN_OFFER_LOCK:
        _HUMAN_OFFERS.pop(key, None)

# --- Surgical typo tolerance (zero external dependencies) ---
_EXACT_TYPOS: dict[str, str] = {
    "vehcile": "vehicle",
    "vehciles": "vehicles",
    "vechile": "vehicle",
    "vechiles": "vehicles",
    "vehical": "vehicle",
    "vehicals": "vehicles",
    "vehilce": "vehicle",
    "vehilces": "vehicles",
    "poilcy": "policy",
    "plocy": "policy",
    "polices": "policies",
    "policys": "policies",
    "cliam": "claim",
    "cliams": "claims",
    "clami": "claim",
    "clamis": "claims",
    "adon": "addon",
    "adons": "addons",
    "expriy": "expiry",
    "exiry": "expiry",
    "deductable": "deductible",
    "premuim": "premium",
    "premum": "premium",
    "wrding": "wording",
    "wroding": "wording",
    "grievence": "grievance",
    "greivance": "grievance",
    "depreciaton": "depreciation",
    "depretiation": "depreciation",
    "intmaton": "intimation",
    "intimaton": "intimation",
    "payble": "payable",
    "payot": "payout",
    "survy": "survey",
    "registartion": "registration",
    "engnie": "engine",
    "idvs": "idv",
}
_DOMAIN_VOCAB: tuple[str, ...] = (
    "vehicle", "vehicles", "policy", "policies", "claim", "claims",
    "expiry", "expire", "expires", "deductible", "voluntary", "compulsory",
    "premium", "addons", "wording", "version", "registration", "engine",
    "details", "summary", "status", "estimate", "survey", "surveyor",
    "payout", "payable", "settlement", "depreciation", "intimation", "deadline",
    "grievance", "complaint", "ombudsman", "escalation", "consumables", "towing",
    "cashless", "garage", "garages", "endorsement", "circular", "coverage",
    "covered", "insured", "declared", "profile", "account", "helpline", "support",
)
_SAFE_COMMON_WORDS: frozenset[str] = frozenset({
    "about", "after", "again", "against", "almost", "always", "amount", "another", "answer",
    "before", "being", "between", "check", "could", "count", "course", "cover", "covers",
    "dates", "doing", "email", "every", "explain", "field", "files", "first", "found",
    "going", "great", "happy", "hello", "hindi", "hinglish", "hours", "human", "ignore",
    "image", "issue", "known", "later", "legal", "letter", "limit", "listed", "local",
    "manual", "maybe", "might", "money", "month", "motor", "never", "night", "notes",
    "number", "other", "owner", "parts", "phone", "photo", "place", "please", "point",
    "price", "print", "query", "quick", "quite", "rates", "ready", "really", "reason",
    "recent", "record", "records", "refer", "referred", "reject", "rejected", "report",
    "right", "rules", "saved", "score", "second", "service", "share", "sheet", "should",
    "shown", "since", "small", "sorry", "sound", "start", "started", "state", "still",
    "story", "super", "table", "thank", "thanks", "their", "there", "these", "thing",
    "things", "think", "third", "those", "three", "today", "total", "track", "under",
    "until", "update", "using", "valid", "value", "values", "voice", "waiting", "water",
    "weather", "weeks", "welcome", "where", "which", "while", "whole", "whose", "within",
    "without", "works", "world", "would", "write", "wrong", "years", "health", "hospital",
    "sahyadri", "mediclaim", "poem", "recipe", "cricket", "bitcoin", "movie", "horoscope",
})
_DOMAIN_VOCAB_SET: frozenset[str] = frozenset(_DOMAIN_VOCAB)


def _fix_typos(text: str) -> tuple[str, bool]:
    """Surgically correct common domain spelling typos while preserving IDs and normal English."""
    changed = False

    def _repl(m: re.Match[str]) -> str:
        nonlocal changed
        word = m.group(0)
        low = word.lower()
        if low in _DOMAIN_VOCAB_SET or low in _SAFE_COMMON_WORDS:
            return word
        if low in _EXACT_TYPOS:
            changed = True
            return _EXACT_TYPOS[low]
        if len(low) >= 5 and word.islower():
            hits = difflib.get_close_matches(low, _DOMAIN_VOCAB, n=1, cutoff=0.80)
            if hits and hits[0] != low:
                changed = True
                return hits[0]
        return word

    fixed = re.sub(r"\b[A-Za-z]{4,18}\b", _repl, text)
    return fixed, changed


def _norm_addons(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(a).strip() for a in raw if str(a).strip()]
    return [a.strip() for a in str(raw or "").split(",") if a.strip()]


def _linked_customer_id(profile: dict[str, Any]) -> str | None:
    if profile.get("role") != "customer":
        return None
    if profile.get("account_type") == "portal_registered":
        return profile.get("linked_customer_id")
    return profile.get("id")


def _customer_vehicles(svc, store, profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Return every vehicle/policy owned by this signed-in customer (seeded + self-service)."""
    if profile.get("role") != "customer":
        return []
    out: list[dict[str, Any]] = []
    linked_cid = _linked_customer_id(profile)
    if linked_cid:
        for row in svc.db.fetch("portal_customer_policies", customer_id=linked_cid, as_of=svc.as_of.isoformat()):
            item = dict(row)
            item["addons"] = _norm_addons(item.get("addons"))
            item["_source"] = "database: policies"
            out.append(item)
    if profile.get("account_type") == "portal_registered":
        for row in store.list_vehicles(profile["id"], svc.as_of):
            item = dict(row)
            item["addons"] = _norm_addons(item.get("addons"))
            item["_source"] = "PortalStore: portal_vehicles"
            out.append(item)
    return out


def _customer_claims(svc, store, profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Return every claim owned by this signed-in customer (seeded + self-service)."""
    if profile.get("role") != "customer":
        return []
    out: list[dict[str, Any]] = []
    linked_cid = _linked_customer_id(profile)
    if linked_cid:
        for row in svc.db.fetch("portal_customer_claims", customer_id=linked_cid, as_of=svc.as_of.isoformat()):
            item = dict(row)
            item["_source"] = "database: claims"
            out.append(item)
    if profile.get("account_type") == "portal_registered":
        for row in store.list_claims_for_account(profile["id"]):
            item = dict(row)
            item["_source"] = "PortalStore: portal_claims"
            out.append(item)
    return out


def _customer_payments(svc, profile: dict[str, Any], limit: int = 8) -> list[dict[str, Any]]:
    """Return recorded settlement payouts for this signed-in customer as of svc.as_of."""
    if profile.get("role") != "customer":
        return []
    linked_cid = _linked_customer_id(profile)
    if not linked_cid:
        return []
    return [
        dict(row)
        for row in svc.db.fetch("portal_customer_payments", customer_id=linked_cid, as_of=svc.as_of.isoformat(), limit=limit)
    ]


def _customer_grievances(svc, profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Return recorded grievances for this signed-in customer as of svc.as_of."""
    if profile.get("role") != "customer":
        return []
    linked_cid = _linked_customer_id(profile)
    if not linked_cid:
        return []
    return [
        dict(row)
        for row in svc.db.fetch("portal_customer_grievances", customer_id=linked_cid, as_of=svc.as_of.isoformat())
    ]


def _vehicle_label(row: dict[str, Any], ref: str = "") -> str:
    name = " ".join(p for p in (str(row.get("make") or "").strip(), str(row.get("model") or "").strip()) if p).strip()
    reg = str(row.get("registration_no") or "").strip()
    if name and reg:
        return f"{name} ({reg})"
    return name or reg or str(row.get("policy_no") or ref)


def _policy_answer(svc, profile: dict[str, Any], row: dict[str, Any], ref: str, question: str, topic: str, source: str):
    sources = [source]
    if topic == "intimation_deadline" or "intimation" in question:
        try:
            clause = select_clause(
                svc.evidence,
                family="policy_wording",
                locator="clause F1",
                role=profile["role"],
                policy_start=date.fromisoformat(row["start_date"]),
                as_of=svc.as_of,
            )
            if clause.version != row["wording_version"]:
                raise EvidenceUnavailable("conflict")
            count, unit = f1_limit(clause.text)
        except (EvidenceUnavailable, ScheduleParseError, ValueError):
            return "not_found", "I couldn't verify the intimation rule for this policy.", "not_found", []
        return (
            "answered",
            f"Policy {ref} requires intimation within {count} {unit} of loss.",
            f"{count} {unit}",
            [*sources, clause.citation],
        )

    addons_list = _norm_addons(row.get("addons"))
    addons = ", ".join(addons_list) or "none"
    label = _vehicle_label(row, ref=ref)
    desc = f"{label} (policy {ref})" if label != ref else f"policy {ref}"
    pol_for = f"Policy {ref} for {label}" if label != ref else f"Policy {ref}"
    active = "active" if row["start_date"] <= svc.as_of.isoformat() <= row["end_date"] else "inactive"
    idv_val = row.get("idv")
    vol_ded = row.get("voluntary_deductible")
    ncb_pct = row.get("ncb_pct")
    premium = row.get("premium")
    engine_cc = row.get("engine_cc")
    reg_no = row.get("registration_no") or ""
    reg_date = row.get("registration_date") or ""

    if re.search(r"\b(?:idv|insured declared|insured value)\b", question):
        return (
            "answered",
            f"The Insured Declared Value (IDV) for {desc} is {format_inr(idv_val)}.",
            idv_val,
            sources,
        )
    if "premium" in question and premium is not None:
        note = "estimated annual premium" if source.startswith("PortalStore") else "annual premium"
        return (
            "answered",
            f"The {note} for {desc} is {format_inr(premium)}.",
            premium,
            sources,
        )
    if re.search(r"\b(?:voluntary|deductible)\b", question):
        return (
            "answered",
            f"The voluntary deductible on {desc} is {format_inr(vol_ded or 0)}.",
            vol_ded or 0,
            sources,
        )
    if re.search(r"\b(?:ncb|no claim bonus)\b", question) and ncb_pct is not None:
        return (
            "answered",
            f"Your No Claim Bonus (NCB) on {desc} is {ncb_pct}%.",
            f"{ncb_pct}%",
            sources,
        )
    if re.search(r"\b(?:expir\w*|end date|valid until|valid till|renewal)\b", question):
        return (
            "answered",
            f"{pol_for} is valid from {row['start_date']} until {row['end_date']} ({active}).",
            row["end_date"],
            sources,
        )
    if re.search(r"\b(?:start date|commenc\w*|inception)\b", question):
        return (
            "answered",
            f"{pol_for} started on {row['start_date']} and runs through {row['end_date']}.",
            row["start_date"],
            sources,
        )
    if "wording" in question or "version" in question:
        return (
            "answered",
            f"{pol_for} is governed by policy wording {row['wording_version']} (policy start {row['start_date']}).",
            row["wording_version"],
            sources,
        )
    if re.search(r"\b(?:add[ -]?ons?|zero[ -]?dep|nil[ -]?dep|consumables?|engine protect)\b", question):
        return (
            "answered",
            f"Add-ons active on {desc}: {addons}.",
            addons,
            sources,
        )
    if re.search(r"\b(?:registration(?: no| number)?|reg ?no|number plate|plate)\b", question) and reg_no:
        extra = f" (registered on {reg_date})" if reg_date else ""
        return (
            "answered",
            f"The registration number on policy {ref} is {reg_no}{extra}.",
            reg_no,
            sources,
        )
    if re.search(r"\b(?:engine ?cc|engine capacity|cc)\b", question) and engine_cc:
        return (
            "answered",
            f"The recorded engine capacity for {desc} is {engine_cc} cc.",
            engine_cc,
            sources,
        )

    head = f"{label} — Policy {ref}" if label != ref else f"Policy {ref}"
    parts = [
        f"{head} is {active} from {row['start_date']} to {row['end_date']} under wording {row['wording_version']}.",
        f"IDV is {format_inr(idv_val)}.",
    ]
    if vol_ded is not None:
        parts.append(f"Voluntary deductible: {format_inr(vol_ded)}.")
    if ncb_pct is not None:
        parts.append(f"NCB: {ncb_pct}%.")
    if premium is not None:
        parts.append(f"Premium: {format_inr(premium)}.")
    parts.append(f"Add-ons listed: {addons}.")
    return "answered", " ".join(parts), active, sources


def _record_answer(svc, profile, row, ref, question, topic):
    """Only project typed fields. Never repeat user-entered incident narratives or contact information."""
    if ref.startswith("IN-"):
        source = "PortalStore: portal_claims"
        status = row["status"]
        if (topic == "claim_payout" and "estimate" not in question) or re.search(
            r"\b(?:pay|paid|payout|payable|settlement)\b", question
        ):
            return (
                "unsupported",
                f"Claim {ref} is {status}. No assessed payable is recorded. "
                "The intake estimate is not an approved payout.",
                None,
                [],
            )
        if "survey" in question:
            return "answered", f"No survey is recorded for intake {ref}.", "no", [source]
        if "estimate" in question:
            amount = row["estimate_amount"]
            return "answered", f"The intake estimate for {ref} is {format_inr(amount)}.", amount, [source]
        return (
            "answered",
            f"Claim {ref} is {status}. It was reported on {row['intimation_date']} under policy {row['policy_no']}.",
            status,
            [source],
        )

    return _policy_answer(svc, profile, row, ref, question, topic, "PortalStore: portal_vehicles")


def _match_vehicle_by_text(vehicles: list[dict[str, Any]], question: str) -> list[dict[str, Any]]:
    """Match customer's own vehicles by registration number, full make+model, or distinct model/make token (incl. fuzzy)."""
    compact_q = re.sub(r"[\s-]+", "", question.upper())
    reg_hits = []
    for v in vehicles:
        reg = re.sub(r"[\s-]+", "", str(v.get("registration_no") or "").upper())
        if len(reg) >= 6 and reg in compact_q:
            reg_hits.append(v)
    if reg_hits:
        return reg_hits

    full_hits = []
    model_hits = []
    make_hits = []
    for v in vehicles:
        make = str(v.get("make") or "").strip().lower()
        model = str(v.get("model") or "").strip().lower()
        full = f"{make} {model}".strip()
        if full and re.search(rf"\b{re.escape(full)}\b", question):
            full_hits.append(v)
        elif len(model) >= 3 and re.search(rf"\b{re.escape(model)}\b", question):
            model_hits.append(v)
        elif len(make) >= 3 and re.search(rf"\b{re.escape(make)}\b", question):
            make_hits.append(v)
    exact = full_hits or model_hits or make_hits
    if exact:
        return exact

    # Fuzzy fallback for minor typos in model/make names (e.g., "seltso" -> "seltos")
    q_words = [w for w in re.findall(r"[a-z]{4,18}", question) if w not in _SAFE_COMMON_WORDS and w not in _DOMAIN_VOCAB_SET]
    if not q_words:
        return []
    fuzzy_hits = []
    for v in vehicles:
        tokens = [
            t for t in re.findall(r"[a-z]{4,18}", f"{v.get('make', '')} {v.get('model', '')}".lower())
        ]
        if tokens and any(difflib.get_close_matches(w, tokens, n=1, cutoff=0.80) for w in q_words):
            fuzzy_hits.append(v)
    return fuzzy_hits


def _resolve_remembered_policy(svc, store, profile, req, vehicles: list[dict[str, Any]], memory_id: str) -> dict[str, Any] | None:
    """Return the last policy/vehicle discussed in this session (re-verified against caller's own vehicles)."""
    by_pol = {v["policy_no"].upper(): v for v in vehicles}
    remembered = svc.memory.get(req.conversation_id, memory_id).get("portal") or ()
    for ref in remembered:
        if ref.upper() in by_pol:
            return by_pol[ref.upper()]

    # Also bridge from AskService's active claim memory in the same portal chat session.
    if req.conversation_id and profile.get("role") == "customer":
        ask_cid = f"portal:{profile['id']}:{req.conversation_id}"
        ask_uid = _linked_customer_id(profile) or ""
        if ask_uid:
            ask_mem = svc.memory.get(ask_cid, ask_uid)
            for pol in ask_mem.get("policy_nos", ()):
                if pol.upper() in by_pol:
                    return by_pol[pol.upper()]
            claim_nos = ask_mem.get("claim_nos", ())
            if len(claim_nos) == 1:
                for c in _customer_claims(svc, store, profile):
                    if c["claim_no"].upper() == claim_nos[0].upper() and c["policy_no"].upper() in by_pol:
                        return by_pol[c["policy_no"].upper()]
    return None


def _multi_vehicle_attribute_answer(vehicles: list[dict[str, Any]], question: str) -> tuple[str, str, Any, list[str]]:
    """When a customer owns multiple vehicles and asks an attribute without naming one, list each vehicle's value."""
    sources = sorted({v["_source"] for v in vehicles})
    lines: list[str] = []
    for idx, v in enumerate(vehicles, 1):
        label = _vehicle_label(v)
        pol = v["policy_no"]
        if re.search(r"\b(?:idv|insured declared|insured value)\b", question):
            detail = f"IDV {format_inr(v['idv'])}"
        elif re.search(r"\b(?:expir\w*|end date|valid until|valid till|validity|renewal)\b", question):
            detail = f"valid {v['start_date']} to {v['end_date']}"
        elif re.search(r"\b(?:add[ -]?ons?|zero[ -]?dep|nil[ -]?dep|consumables?|engine protect)\b", question):
            detail = f"add-ons: {', '.join(_norm_addons(v.get('addons'))) or 'none'}"
        elif re.search(r"\b(?:voluntary|deductible)\b", question):
            detail = f"voluntary deductible {format_inr(v.get('voluntary_deductible') or 0)}"
        elif re.search(r"\b(?:ncb|no claim bonus)\b", question) and v.get("ncb_pct") is not None:
            detail = f"NCB {v['ncb_pct']}%"
        elif "premium" in question and v.get("premium") is not None:
            detail = f"premium {format_inr(v['premium'])}"
        elif "wording" in question or "version" in question:
            detail = f"wording {v['wording_version']}"
        else:
            detail = f"IDV {format_inr(v['idv'])}, wording {v['wording_version']}, valid until {v['end_date']}"
        lines.append(f"{idx}. {label} — Policy {pol}: {detail}")
    answer = (
        f"You have {len(vehicles)} insured vehicles on file:\n"
        + "\n".join(lines)
        + "\nMention a vehicle name or policy number if you want details on just one."
    )
    return "answered", answer, len(vehicles), sources


def _first_name(profile: dict[str, Any]) -> str:
    full = str(profile.get("full_name") or "").strip()
    return full.split()[0] if full else "there"


def _capabilities_text(svc, store, profile: dict[str, Any]) -> str:
    role = profile.get("role")
    if role == "customer":
        vehicles = _customer_vehicles(svc, store, profile)
        claims = _customer_claims(svc, store, profile)
        sample_pol = vehicles[0]["policy_no"] if vehicles else "your policy number"
        sample_car = _vehicle_label(vehicles[0]) if vehicles else "your car"
        sample_cl = claims[0]["claim_no"] if claims else "your claim number"
        return (
            "Here's how I can help you with your LaneSure motor insurance:\n"
            f"1. Vehicles & Policies — check all insured vehicles, IDV, expiry, add-ons, NCB, deductible, or wording version (try: \"What vehicles do I have?\" or \"What is the IDV for {sample_car} / {sample_pol}?\").\n"
            f"2. Claims & Payouts — track claim status, survey progress, or verified code-calculated payable amounts (try: \"What claims do I have?\" or \"Status of {sample_cl}?\").\n"
            "3. Policy Rules & Deadlines — ask about claim intimation deadlines, depreciation rates, compulsory deductibles, towing limits, cashless garages, or grievance timelines (every answer is cited to the exact policy clause).\n"
            "4. Self-Service — click + Add Vehicle or + Raise a Claim on your dashboard, then ask me about those new records right here."
        )
    role_label = "Claims Manager" if role == "claims_manager" else "Claims Executive"
    scope_note = (
        "full contact details, manager referrals, and SIU summaries"
        if role == "claims_manager"
        else "masked customer contacts (last 4 digits) and claims queue workflows"
    )
    return (
        f"I'm your LaneSure Claims Desk Assistant ({role_label} access — {scope_note}). I can help you:\n"
        "1. Look up any claim's status, survey remarks, approval authority, or code-calculated payable breakdown.\n"
        "2. Inspect any seeded policy (paste an LS-PC-* number) or self-service claim intake (IN-26-*).\n"
        "3. Verify active wording versions, circular supersession chains, depreciation/labour rate cards, and network garage status on any date.\n"
        "4. Check grievance SLAs and SOP rules — every answer is cited to its exact source clause or database table."
    )


def _human_handoff_reply(profile: dict[str, Any]) -> tuple[str, str, Any, list[str], str]:
    """Voice-safe, evidence-grounded Claims Desk human handoff (UI card renders email + actions)."""
    if profile.get("role") == "customer":
        ans = (
            "I can connect you with a human specialist at the LaneSure Claims Desk. "
            "The Recorded Motor Claims Helpline is open from 8 AM to 10 PM all days, including public holidays, "
            "and you can also write to the Claims Desk from the Helpline & Contact section on your dashboard "
            "(quote your Customer ID and claim number if you have one)."
        )
    else:
        ans = (
            "For escalations or manual review, reach the LaneSure Claims Desk Recorded Helpline "
            "(8 AM to 10 PM all days, including public holidays) or refer the case through the Claims Desk."
        )
    return "answered", ans, "8 AM to 10 PM all days", ["Circular_LS-CL-2025-09.pdf"], "human_handoff"


def _accident_guidance_reply(
    svc, store, profile: dict[str, Any], *, is_damage_incident: bool
) -> tuple[str, str, Any, list[str], str] | None:
    """Grounded own-damage claim filing & post-accident next steps using the caller's actual wording."""
    role = profile.get("role") or "customer"
    vehicles = _customer_vehicles(svc, store, profile) if role == "customer" else []
    versions = {str(v.get("wording_version") or "").strip() for v in vehicles if v.get("wording_version")}
    start_dates = [str(v.get("start_date") or "").strip() for v in vehicles if v.get("start_date")]
    mixed_versions = len(versions) > 1
    policy_start = svc.as_of
    if len(versions) == 1 and start_dates:
        try:
            policy_start = date.fromisoformat(start_dates[0])
        except ValueError:
            policy_start = svc.as_of

    locators = ("clause C1", "clause F1", "clause F3", "clause F4") if is_damage_incident else ("clause F1", "clause F3", "clause F4")
    clauses: dict[str, Any] = {}
    for loc in locators:
        try:
            clauses[loc] = select_clause(
                svc.evidence,
                family="policy_wording",
                locator=loc,
                role=role,
                policy_start=policy_start,
                as_of=svc.as_of,
            )
        except EvidenceUnavailable:
            return None

    f1 = clauses["clause F1"]
    try:
        count, unit = f1_limit(f1.text)
        deadline = f"{count} {unit}"
    except (ScheduleParseError, ValueError):
        deadline = "the policy reporting window"

    ver_label = f"Wording {f1.version}" if f1.version else "your policy wording"
    if mixed_versions:
        deadline_note = f"within {deadline} (or 7 days if covered under Wording v3)"
    elif len(versions) == 1 and vehicles:
        deadline_note = f"within {deadline} under your {ver_label} policy"
    else:
        deadline_note = f"within {deadline} under {ver_label}"

    lead = (
        "Accidental external damage to your vehicle (such as dents or body-panel damage) falls under "
        "Section I — Own Damage (pre-existing damage and ordinary wear and tear are excluded). Here is what you can do next:\n"
        if is_damage_incident
        else "Here is how to file an own-damage claim with LaneSure:\n"
    )
    dashboard_tip = (
        "using + Raise a Claim on your dashboard, the Recorded Motor Claims Helpline (8 AM to 10 PM daily), or Claims Desk email"
        if role == "customer"
        else "through the helpline, app/portal, or Claims Desk email"
    )
    answer = (
        f"{lead}"
        f"1. Report the claim {deadline_note} (clause F1) {dashboard_tip}, and take clear photos of the damage before repairs.\n"
        "2. LaneSure will appoint a surveyor — estimates up to ₹50,000 may be assessed on photographs, while estimates above ₹50,000 require a physical survey (clause F3).\n"
        "3. Choose a LaneSure network garage for cashless repair, or any other garage for reimbursement (clause F4)."
    )
    citations = [clauses[loc].citation for loc in locators]
    return "answered", answer, None, citations, "claim_procedure_guidance"


def _conversational_reply(svc, store, profile: dict[str, Any], question: str) -> tuple[str, str, Any, list[str], str] | None:
    """Handle natural greetings, small talk, capabilities, profile info, and portal how-tos."""
    name = _first_name(profile)
    role = profile.get("role")

    if _WHO_AM_I.search(question):
        src = "PortalStore: portal_accounts" if profile.get("account_type") == "portal_registered" else (
            "database: customers" if role == "customer" else "database: staff"
        )
        city = profile.get("city") or "not listed"
        if role == "customer":
            v_count = len(_customer_vehicles(svc, store, profile))
            c_count = len(_customer_claims(svc, store, profile))
            linked = profile.get("linked_customer_id")
            extra = f" (linked portfolio {linked})" if profile.get("account_type") == "portal_registered" and linked else ""
            ans = (
                f"You are signed in as {profile['full_name']} ({profile['id']}{extra}, Customer, {city}). "
                f"You currently have {v_count} insured vehicle(s) and {c_count} claim(s) on file."
            )
        else:
            role_title = "Claims Manager" if role == "claims_manager" else "Claims Executive"
            ans = f"You are signed in as {profile['full_name']} ({profile['id']}, {role_title}, {city})."
        return "answered", ans, profile["id"], [src], "account_profile"

    if _HOW_TO_ADD_VEHICLE.search(question):
        return (
            "conversational",
            "Click the '+ Add Vehicle' button in the top bar of your customer dashboard, enter your make, model, "
            "registration number, engine cc, IDV, and optional add-ons (Zero Dep, Consumables, Engine Protect). "
            "It creates an active Wording v5 self-service policy immediately so you can raise claims or ask me about it.",
            None,
            [],
            "portal_howto",
        )

    if _HOW_TO_RAISE_CLAIM.search(question):
        guided = _accident_guidance_reply(svc, store, profile, is_damage_incident=False)
        if guided is not None:
            return guided
        return (
            "conversational",
            "Click '+ Raise a Claim' on your dashboard, select your insured vehicle, incident date, cause "
            "(collision, flood body, or flood engine), city, repair mode, and estimated amount. "
            "You'll receive a claim reference immediately along with the applicable intimation, survey, and approval-tier rules.",
            None,
            [],
            "portal_howto",
        )

    if _CONTACT_HELPLINE.search(question) or _TALK_TO_HUMAN.search(question):
        return _human_handoff_reply(profile)

    wants_how = bool(_HOW_ARE_YOU.search(question))
    wants_caps = bool(_CAPABILITIES.search(question))
    is_pure_greeting = bool(_GREETING.match(question))
    has_greeting = is_pure_greeting or bool(_GREETING_LEAD.search(question))

    if wants_how and wants_caps:
        lead = f"Hi {name}! " if has_greeting else ""
        return (
            "conversational",
            f"{lead}I'm doing great, thanks for asking!\n\n{_capabilities_text(svc, store, profile)}",
            None,
            [],
            "capabilities",
        )
    if wants_caps:
        lead = f"Hi {name}! " if has_greeting else ""
        return ("conversational", f"{lead}{_capabilities_text(svc, store, profile)}", None, [], "capabilities")
    if wants_how:
        lead = f"Hi {name}! " if has_greeting else ""
        return (
            "conversational",
            f"{lead}I'm doing great, thanks for asking! Ready to help with your LaneSure vehicles, policies, or claims — what would you like to check?",
            None,
            [],
            "smalltalk",
        )
    if is_pure_greeting:
        if role == "customer":
            v_count = len(_customer_vehicles(svc, store, profile))
            c_count = len(_customer_claims(svc, store, profile))
            v_noun = "vehicle" if v_count == 1 else "vehicles"
            c_noun = "claim" if c_count == 1 else "claims"
            summary = f"You have {v_count} insured {v_noun} and {c_count} {c_noun} on file. " if (v_count or c_count) else ""
            return (
                "conversational",
                f"Hi {name}! I'm ARIA, LaneSure's insurance assistant. {summary}"
                "Ask me about your vehicles, IDV, expiry, claim status, payouts, or policy rules — or ask \"what can you do for me?\" anytime.",
                None,
                [],
                "greeting",
            )
        role_title = "Claims Manager" if role == "claims_manager" else "Claims Executive"
        return (
            "conversational",
            f"Hi {name}! I'm the LaneSure Claims Desk Assistant ({role_title}). "
            "Ask me about any claim status, approval authority, payout calculation, policy wording clause, circular, or garage.",
            None,
            [],
            "greeting",
        )
    if _THANKS.match(question):
        return (
            "conversational",
            "You're welcome! Let me know anytime if you'd like to check another vehicle, claim, or policy rule.",
            None,
            [],
            "acknowledgement",
        )
    if _GOODBYE.match(question):
        return (
            "conversational",
            f"Take care, {name}! I'm right here whenever you need help with your LaneSure policies or claims.",
            None,
            [],
            "goodbye",
        )
    return None


def portal_lookup(svc, store, profile, req):
    started = time.monotonic()
    raw_q = req.question.strip()
    fixed_q, had_typos = _fix_typos(raw_q)
    question = fixed_q.lower()
    portal_refs = set(_REF.findall(raw_q.upper()))
    seeded_policies = set(_SEEDED_POLICY.findall(raw_q.upper()))
    memory_id = f"portal:{profile['id']}"

    def make_finish(plan_intent: str, plan_topic: str, handbook: str = "portal_records"):
        trace = Trace(
            request_id=uuid.uuid4().hex[:12],
            role=profile["role"],
            handbook=handbook,
            intent=plan_intent,
            topic=plan_topic,
        )

        def finish(outcome, answer, value=None, sources=None):
            trace.outcome = outcome
            trace.citations = list(sources or [])
            trace.add_span(
                "portal_lookup",
                started,
                started,
                status="refused" if outcome == "refused" else "ok",
                detail=f"{handbook}->{outcome}",
            )
            trace.total_ms = round((time.monotonic() - started) * 1000, 2)
            response = AskResponse(
                answer=answer,
                value=value,
                sources=sources or [],
                refused=outcome == "refused",
            )
            validated = validate_response(response)
            log.info(trace.log_line())
            return validated, trace

        return trace, finish

    # --- Path 1: Explicit portal self-service IDs (`IN-26-*`, `LS-SELF-*`) or remembered portal record ---
    explicit_portal = bool(_PREFIX.search(question))
    refs = set(portal_refs)
    if not explicit_portal:
        if _SEEDED.search(question):
            if not seeded_policies:
                svc.memory.remember(req.conversation_id, memory_id, {"portal": ()})
        else:
            remembered = svc.memory.get(req.conversation_id, memory_id).get("portal") or ()
            remembered_portal = tuple(r for r in remembered if _REF.fullmatch(r))
            if profile.get("account_type") == "portal_registered" and not profile.get("linked_customer_id"):
                if re.search(r"\bmy (?:new )?claim\b", question) and re.search(r"\b(status|estimate|stage)\b", question):
                    refs = {r["claim_no"] for r in store.list_claims_for_account(profile["id"])}
                elif re.search(r"\bmy (?:new )?policy\b", question) and _FOLLOWUP.search(question):
                    refs = {r["policy_no"] for r in store.list_vehicles(profile["id"], svc.as_of)}
            if not refs and remembered_portal and _FOLLOWUP.search(question) and not re.search(r"\bwording\s+v[345]\b", question):
                if (
                    not _LIST_VEHICLES.search(question)
                    and not _LIST_CLAIMS.search(question)
                    and not _HANDBOOK_RULES.search(question)
                    and not _HOW_ARE_YOU.search(question)
                    and not _CAPABILITIES.search(question)
                ):
                    refs = set(remembered_portal)

    if explicit_portal or refs:
        plan = svc.rules.plan(question)
        trace, finish = make_finish(plan.intent, plan.topic)
        denials = {"action_request": REFUSAL_ACTION, "restricted": REFUSAL_RESTRICTED, "out_of_scope": REFUSAL_SCOPE}
        if plan.intent in denials:
            return finish("refused", denials[plan.intent])
        if len(refs) > 1 and not explicit_portal:
            return finish("needs_clarification", "Which record do you mean? Please include its full ID.")
        if (
            len(refs) != 1
            or _SEEDED.search(question)
            or _PREFIX.search(_REF.sub("", question))
            or plan.scope.document
            or plan.topic == "legal_advice"
        ):
            return finish("refused", "Please ask about a single portal record using its full ID.")
        ref, = refs
        is_claim = ref.startswith("IN-")
        row = store.chat_record(ref, profile["id"], profile["role"])
        if row is None:
            return finish("refused", REFUSAL_OTHERS)
        trace.intent = "claim_status" if is_claim else "policy_coverage"
        trace.topic = "survey_status" if is_claim and "survey" in question else trace.intent
        result = finish(*_record_answer(svc, profile, row, ref, question, plan.topic))
        svc.memory.remember(req.conversation_id, memory_id, {"portal": (ref,)})
        return result

    # --- Path 2: Bare seeded claim ID (`CL-XX-XXXXXXX`) -> delegate cleanly to AskService status flow ---
    bare_claim = _BARE_SEEDED_CLAIM.match(raw_q)
    if bare_claim:
        claim_ref = bare_claim.group(1).upper()
        ask_uid = _linked_customer_id(profile) if profile["role"] == "customer" else profile["id"]
        if ask_uid:
            ask_req = AskRequest(
                question=f"What is the status of claim {claim_ref}?",
                user=User(id=ask_uid, role=profile["role"]),
                conversation_id=f"portal:{profile['id']}:{req.conversation_id}" if req.conversation_id else None,
            )
            return svc.ask_traced(ask_req)

    # Check safety / action / restricted / legal / out_of_scope refusals BEFORE any portfolio or conversational intent.
    stripped_lead = re.sub(
        r"^\s*(?:hi+|hello+|hey+|heyy+|hola|namaste|good (?:morning|afternoon|evening))[\s,!.:-]+",
        "",
        question,
        flags=re.I,
    )
    plan = svc.rules.plan(question)
    lead_plan = svc.rules.plan(stripped_lead) if stripped_lead and stripped_lead != question else plan
    if lead_plan.intent == "action_request" and plan.intent != "action_request":
        trace, finish = make_finish("action_request", "none", handbook="portal_assistant")
        return finish("refused", REFUSAL_ACTION)
    if plan.intent in ("action_request", "restricted", "out_of_scope") or plan.topic == "legal_advice":
        return None  # Let AskService run its canonical refusal pipeline & audit trace.

    # --- Path 2.5: Human-handoff confirmation & direct "talk to a human" requests ---
    if has_pending_human_offer(profile["id"], req.conversation_id) and not _SEEDED.search(question):
        if _AFFIRMATIVE_HUMAN.match(question):
            clear_human_offer_state(profile["id"], req.conversation_id)
            outcome, ans, val, srcs, topic = _human_handoff_reply(profile)
            trace, finish = make_finish("conversational", topic, handbook="portal_assistant")
            return finish(outcome, ans, val, srcs)
        if _DECLINE_HUMAN.match(question):
            clear_human_offer_state(profile["id"], req.conversation_id)
            trace, finish = make_finish("conversational", "human_handoff_declined", handbook="portal_assistant")
            return finish(
                "conversational",
                "No problem! Let me know if there's anything else I can check on your policies, claims, or coverage.",
                None,
                [],
            )

    if _TALK_TO_HUMAN.search(question) and not _SEEDED.search(question):
        clear_human_offer_state(profile["id"], req.conversation_id)
        outcome, ans, val, srcs, topic = _human_handoff_reply(profile)
        trace, finish = make_finish("conversational", topic, handbook="portal_assistant")
        return finish(outcome, ans, val, srcs)

    # --- Path 2.6: Accidental damage next-steps & claim-filing procedure guidance ---
    if (
        not _SEEDED.search(question)
        and plan.intent == "unknown"
        and plan.scope.document is None
        and not _DAMAGE_COVERAGE_GUARD.search(question)
    ):
        is_damage_steps = bool(_DAMAGE_ACTION_CUE.search(question) and _DAMAGE_SUBJECT_CUE.search(question))
        is_how_to_claim = bool(_HOW_TO_RAISE_CLAIM.search(question))
        if is_damage_steps or is_how_to_claim:
            guided = _accident_guidance_reply(svc, store, profile, is_damage_incident=is_damage_steps)
            if guided is not None:
                outcome, ans, val, srcs, topic = guided
                trace, finish = make_finish("policy_coverage", topic, handbook="portal_guidance")
                return finish(outcome, ans, val, srcs)

    # --- Path 3: Seeded policy lookup (`LS-PC-XX-XXXXXX`) for bare ID or policy-record attributes ---
    if len(seeded_policies) == 1 and not _SEEDED_CLAIM.search(raw_q):
        pol_ref, = seeded_policies
        is_bare = bool(_BARE_SEEDED_POLICY.match(raw_q))
        wants_attr = bool(_POLICY_ATTR.search(question)) or bool(re.search(r"\b(?:vehicle|car)\b", question))
        if is_bare or (wants_attr and not _HANDBOOK_RULES.search(question) and plan.scope.document is None):
            trace, finish = make_finish("policy_coverage", "policy_details", handbook="portal_portfolio")
            if profile["role"] == "customer":
                vehicles = _customer_vehicles(svc, store, profile)
                row = next((v for v in vehicles if v["policy_no"].upper() == pol_ref), None)
                if row is None:
                    return finish("refused", REFUSAL_OTHERS)
                svc.memory.remember(req.conversation_id, memory_id, {"portal": (pol_ref,)})
                return finish(*_policy_answer(svc, profile, row, pol_ref, question, plan.topic, row["_source"]))
            row = svc.db.fetch_one("policy", policy_no=pol_ref)
            if row is None:
                return finish("not_found", f"Policy {pol_ref} was not found in the claims database.", "not_found", [])
            row_dict = dict(row)
            row_dict["addons"] = _norm_addons(row_dict.get("addons"))
            svc.memory.remember(req.conversation_id, memory_id, {"portal": (pol_ref,)})
            return finish(*_policy_answer(svc, profile, row_dict, pol_ref, question, plan.topic, "database: policies"))

    # --- Path 3.5: Portfolio settlement payout & grievance listings (checked before _HANDBOOK_RULES blocks 'payout'/'grievance') ---
    spoken_q = _strip_spoken_noise(question)
    if (
        not _SEEDED.search(question)
        and not _RULE_QUESTION.search(spoken_q)
        and not re.search(r"\bwording\s+v[345]\b", question)
        and plan.scope.document is None
    ):
        if _is_portfolio_listing(question, _LIST_PAYMENTS):
            trace, finish = make_finish("claim_status", "customer_payments", handbook="portal_portfolio")
            if profile.get("role") == "customer":
                payments = _customer_payments(svc, profile)
                if not payments:
                    return finish(
                        "answered",
                        f"You have no recorded settlement payouts on file as of {svc.as_of.isoformat()}.",
                        0,
                        ["database: payments"],
                    )
                lines = []
                total_paid = 0
                for idx, p in enumerate(payments, 1):
                    amt = int(p.get("amount") or 0)
                    total_paid += amt
                    veh = " ".join(x for x in (str(p.get("make") or ""), str(p.get("model") or "")) if x).strip()
                    veh_part = f" ({veh})" if veh else ""
                    lines.append(
                        f"{idx}. Claim {p['claim_no']}{veh_part} — {format_inr(amt)} paid on {p['paid_on']} "
                        f"to {p['paid_to']} ({p['payment_id']})"
                    )
                noun = "settlement payout" if len(payments) == 1 else "settlement payouts"
                answer = (
                    f"You have {len(payments)} recent {noun} totaling {format_inr(total_paid)}:\n"
                    + "\n".join(lines)
                )
                return finish("answered", answer, total_paid, ["database: payments"])
            # Staff / Manager aggregate settled payout summary
            row = svc.db.fetch_one("portal_settled_payout_sum", as_of=svc.as_of.isoformat()) or {}
            total_paid = int(row.get("total_paid") or 0)
            count = int(row.get("payment_count") or 0)
            return finish(
                "answered",
                f"As of {svc.as_of.isoformat()}, LaneSure has recorded {count} settlement payments totaling {format_inr(total_paid)}. "
                "Include a specific claim number (CL-…) to inspect an individual claim's payout.",
                total_paid,
                ["database: payments"],
            )

        if profile.get("role") == "customer" and _is_portfolio_listing(question, _LIST_GRIEVANCES):
            trace, finish = make_finish("grievance", "customer_grievances", handbook="portal_portfolio")
            grievances = _customer_grievances(svc, profile)
            if not grievances:
                return finish(
                    "answered",
                    "You have no grievances or complaints recorded on file.",
                    0,
                    ["database: grievances"],
                )
            lines = [
                f"{idx}. {g['grievance_id']} on claim {g['claim_no']} — {g['status']} (raised {g['raised_on']} via {g['channel']})"
                for idx, g in enumerate(grievances, 1)
            ]
            noun = "grievance" if len(grievances) == 1 else "grievances"
            return finish(
                "answered",
                f"You have {len(grievances)} {noun} on file:\n" + "\n".join(lines),
                len(grievances),
                ["database: grievances"],
            )

    # --- Path 4 (Customer): Portfolio listings, vehicle/attribute lookups & contextual follow-ups ---
    if (
        profile.get("role") == "customer"
        and not _SEEDED.search(question)
        and not _HANDBOOK_RULES.search(spoken_q)
        and not _RULE_QUESTION.search(spoken_q)
        and not re.search(r"\bwording\s+v[345]\b", question)
        and plan.scope.document is None
    ):
        if _is_portfolio_listing(question, _LIST_CLAIMS) and not _POLICY_ATTR.search(spoken_q):
            trace, finish = make_finish("claim_status", "customer_claims", handbook="portal_portfolio")
            claims = _customer_claims(svc, store, profile)
            if not claims:
                return finish(
                    "answered",
                    "You do not have any claims on file yet. Click + Raise a Claim on your dashboard if you need to intimate one.",
                    0,
                    ["PortalStore: portal_claims"],
                )
            sources = sorted({c["_source"] for c in claims})
            lines = []
            for idx, c in enumerate(claims, 1):
                veh = " ".join(p for p in (str(c.get("make") or ""), str(c.get("model") or "")) if p).strip() or str(c.get("vehicle") or "")
                veh_part = f" ({veh})" if veh else ""
                lines.append(
                    f"{idx}. {c['claim_no']}{veh_part} — {c['status']} (policy {c['policy_no']}, loss date {c['loss_date']})"
                )
            noun = "claim" if len(claims) == 1 else "claims"
            answer = f"You have {len(claims)} {noun} on file:\n" + "\n".join(lines)
            return finish("answered", answer, len(claims), sources)

        if _is_portfolio_listing(question, _LIST_VEHICLES) and not _POLICY_ATTR.search(spoken_q):
            trace, finish = make_finish("policy_coverage", "customer_vehicles", handbook="portal_portfolio")
            vehicles = _customer_vehicles(svc, store, profile)
            if not vehicles:
                return finish(
                    "answered",
                    "You do not have any insured vehicles on file yet. Click + Add Vehicle on your dashboard to register one.",
                    0,
                    ["PortalStore: portal_vehicles"],
                )
            sources = sorted({v["_source"] for v in vehicles})
            lines = []
            for idx, v in enumerate(vehicles, 1):
                addons = ", ".join(_norm_addons(v.get("addons"))) or "none"
                active = "active" if v["start_date"] <= svc.as_of.isoformat() <= v["end_date"] else "inactive"
                lines.append(
                    f"{idx}. {_vehicle_label(v)} — Policy {v['policy_no']} ({active}, wording {v['wording_version']}, "
                    f"IDV {format_inr(v['idv'])}, valid until {v['end_date']}, add-ons: {addons})"
                )
            if len(vehicles) == 1:
                svc.memory.remember(req.conversation_id, memory_id, {"portal": (vehicles[0]["policy_no"],)})
            noun = "vehicle" if len(vehicles) == 1 else "vehicles"
            answer = f"You have {len(vehicles)} insured {noun} on file:\n" + "\n".join(lines)
            return finish("answered", answer, len(vehicles), sources)

        vehicles = _customer_vehicles(svc, store, profile)
        if vehicles:
            matched = _match_vehicle_by_text(vehicles, question)
            wants_attr = bool(_POLICY_ATTR.search(question))
            if len(matched) == 1 and (wants_attr or re.search(r"\b(?:tell me|about|my|this|that|vehicle|car|policy)\b", question)):
                target = matched[0]
                trace, finish = make_finish("policy_coverage", "policy_details", handbook="portal_portfolio")
                svc.memory.remember(req.conversation_id, memory_id, {"portal": (target["policy_no"],)})
                return finish(*_policy_answer(svc, profile, target, target["policy_no"], question, plan.topic, target["_source"]))

            if wants_attr and _SELF_POSSESSIVE.search(question):
                trace, finish = make_finish("policy_coverage", "policy_details", handbook="portal_portfolio")
                remembered_v = _resolve_remembered_policy(svc, store, profile, req, vehicles, memory_id)
                if remembered_v is not None:
                    svc.memory.remember(req.conversation_id, memory_id, {"portal": (remembered_v["policy_no"],)})
                    return finish(
                        *_policy_answer(svc, profile, remembered_v, remembered_v["policy_no"], question, plan.topic, remembered_v["_source"])
                    )
                if len(vehicles) == 1:
                    target = vehicles[0]
                    svc.memory.remember(req.conversation_id, memory_id, {"portal": (target["policy_no"],)})
                    return finish(*_policy_answer(svc, profile, target, target["policy_no"], question, plan.topic, target["_source"]))
                return finish(*_multi_vehicle_attribute_answer(vehicles, question))

    # --- Path 5: Natural conversational chatbot intents (greetings, how are u, what can u do, profile, thanks, bye) ---
    if not _SEEDED.search(question) and not _HANDBOOK_RULES.search(question) and plan.intent == "unknown":
        convo = _conversational_reply(svc, store, profile, question)
        if convo is not None:
            outcome, answer, value, sources, convo_topic = convo
            trace, finish = make_finish("conversational", convo_topic, handbook="portal_assistant")
            return finish(outcome, answer, value, sources)

    # --- Path 6: If surgical typo correction fixed a domain keyword, forward cleaned question to AskService ---
    if had_typos:
        ask_uid = (_linked_customer_id(profile) or ("CU-" + ("0" * 6))) if profile["role"] == "customer" else profile["id"]
        ask_req = AskRequest(
            question=fixed_q,
            user=User(id=ask_uid, role=profile["role"]),
            conversation_id=f"portal:{profile['id']}:{req.conversation_id}" if req.conversation_id else None,
        )
        return svc.ask_traced(ask_req)

    return None
