"""Session-bound portal record & portfolio lookups.

Handles:
1. Self-service portal records (`IN-26-*` claims, `LS-SELF-*` vehicles) stored in PortalStore.
2. Natural customer portfolio listings ("what vehicles/policies/claims do I have?").
3. Seeded (`LS-PC-*`) and self-added (`LS-SELF-*`) vehicle/policy lookups by policy number,
   vehicle make/model/registration number, or multi-turn follow-up ("for this vehicle how much
   IDV do I have?", "when does it expire?", "what add-ons/NCB/deductible/wording does it have?").
4. Bare seeded claim IDs (`CL-*`) delegated cleanly to AskService's status workflow.

Never touches POST /ask benchmark routing, never leaks another customer's records, and never
passes portal-private identifiers to any remote model.
"""
from __future__ import annotations

import re
import time
import uuid
from datetime import date
from typing import Any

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
    r"\b(?:what|which|list|show|see|all|tell me(?: about)?|how many)\b.{0,28}\b(?:vehicles?|cars?|polic(?:y|ies))\b"
    r"|\bmy (?:insured )?(?:vehicles?|cars?|polic(?:y|ies))\b",
    re.I,
)
_LIST_CLAIMS = re.compile(
    r"\b(?:what|which|list|show|see|all|tell me(?: about)?|how many)\b.{0,24}\bclaims?\b|\bmy claims\b",
    re.I,
)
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
    """Match customer's own vehicles by registration number, full make+model, or distinct model/make token."""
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
    return full_hits or model_hits or make_hits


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


def portal_lookup(svc, store, profile, req):
    started = time.monotonic()
    raw_q = req.question.strip()
    question = raw_q.lower()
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
            trace.total_ms = round((time.monotonic() - started) * 1000, 2)
            response = AskResponse(
                answer=answer,
                value=value,
                sources=sources or [],
                refused=outcome == "refused",
            )
            return validate_response(response), trace

        return trace, finish

    # --- Path 1: Explicit portal self-service IDs (`IN-26-*`, `LS-SELF-*`) or remembered portal record ---
    explicit_portal = bool(_PREFIX.search(question))
    refs = set(portal_refs)
    if not explicit_portal:
        if _SEEDED.search(question):
            # Only clear portal memory if not switching to a seeded policy handled below.
            if not seeded_policies:
                svc.memory.remember(req.conversation_id, memory_id, {"portal": ()})
        else:
            remembered = svc.memory.get(req.conversation_id, memory_id).get("portal") or ()
            remembered_portal = tuple(r for r in remembered if _REF.fullmatch(r))
            # On an empty-start account a single new record can resolve "my claim" / "my policy".
            if profile.get("account_type") == "portal_registered" and not profile.get("linked_customer_id"):
                if re.search(r"\bmy (?:new )?claim\b", question) and re.search(r"\b(status|estimate|stage)\b", question):
                    refs = {r["claim_no"] for r in store.list_claims_for_account(profile["id"])}
                elif re.search(r"\bmy (?:new )?policy\b", question) and _FOLLOWUP.search(question):
                    refs = {r["policy_no"] for r in store.list_vehicles(profile["id"], svc.as_of)}
            if not refs and remembered_portal and _FOLLOWUP.search(question) and not re.search(r"\bwording\s+v[345]\b", question):
                if not _LIST_VEHICLES.search(question) and not _LIST_CLAIMS.search(question) and not _HANDBOOK_RULES.search(question):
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

    # Check safety / action / restricted / legal refusals before any seeded policy or portfolio lookup.
    plan = svc.rules.plan(question)
    if plan.intent in ("action_request", "restricted", "out_of_scope") or plan.topic == "legal_advice":
        return None  # Let AskService run its canonical refusal pipeline & audit trace.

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
            # Claims Executive / Claims Manager can inspect any seeded policy record (no customer PII).
            row = svc.db.fetch_one("policy", policy_no=pol_ref)
            if row is None:
                return finish("not_found", f"Policy {pol_ref} was not found in the claims database.", "not_found", [])
            row_dict = dict(row)
            row_dict["addons"] = _norm_addons(row_dict.get("addons"))
            svc.memory.remember(req.conversation_id, memory_id, {"portal": (pol_ref,)})
            return finish(*_policy_answer(svc, profile, row_dict, pol_ref, question, plan.topic, "database: policies"))

    # Remaining paths are customer-only natural portfolio & vehicle-attribute queries.
    if profile.get("role") != "customer" or _SEEDED.search(question):
        return None

    # Never intercept general policy/handbook rule questions (e.g., "under wording v4", depreciation, towing, etc.).
    if _HANDBOOK_RULES.search(question) or re.search(r"\bwording\s+v[345]\b", question) or plan.scope.document is not None:
        return None

    # --- Path 4: Customer listing their own vehicles / policies ---
    if _LIST_VEHICLES.search(question) and not _POLICY_ATTR.search(question):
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

    # --- Path 5: Customer listing their own claims ---
    if _LIST_CLAIMS.search(question) and not _POLICY_ATTR.search(question):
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

    # --- Path 6: Named vehicle (make/model/reg no) or contextual vehicle attribute follow-up ---
    vehicles = _customer_vehicles(svc, store, profile)
    if not vehicles:
        return None

    matched = _match_vehicle_by_text(vehicles, question)
    wants_attr = bool(_POLICY_ATTR.search(question))
    if len(matched) == 1 and (wants_attr or re.search(r"\b(?:tell me|about|my|this|that|vehicle|car|policy)\b", question)):
        target = matched[0]
        trace, finish = make_finish("policy_coverage", "policy_details", handbook="portal_portfolio")
        svc.memory.remember(req.conversation_id, memory_id, {"portal": (target["policy_no"],)})
        return finish(*_policy_answer(svc, profile, target, target["policy_no"], question, plan.topic, target["_source"]))

    # Contextual follow-up: e.g. "for this vehicle how idv do i have", "when does it expire?", "what is my NCB?"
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

    return None
