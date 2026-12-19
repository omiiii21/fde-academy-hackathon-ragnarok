"""Precision guards for the portal chat and the Tier-2 RAG fallback.

Each block checks a rule with a family of paraphrases rather than one sentence:
1. Rule questions that mention "policy" or "my car" are never answered with the portfolio list.
2. Retrieval folds inflections (injuries/injury, tyres/tyre) but not unrelated words
   (belongings/belongs, personal/person).
3. A chunk that matches only boilerplate ("cover", "damage", "claim") or a homonym ("Head of Claims"
   for "head injuries") is never quoted as a verified answer; the reply fails closed to not_found.
4. Questions the documents do answer keep their cited clause.
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from contract import AskRequest, User  # noqa: E402
from local_tts import check_speech_safety  # noqa: E402
from portal import PortalAskRequest, _resolve_seeded_account  # noqa: E402
from portal_answers import (  # noqa: E402
    _LIST_VEHICLES,
    _is_portfolio_listing,
    portal_lookup,
    record_human_offer_state,
)
from portal_store import PortalStore  # noqa: E402
from rag_fallback import _synthesize_with_free_llm, answer_with_rag_fallback  # noqa: E402
from rag_index import RagDocumentIndex, _stem, _tokenize  # noqa: E402
from evidence import EvidenceLedger  # noqa: E402
from service import build_service  # noqa: E402


@pytest.fixture(scope="module")
def real_service():
    return build_service(ROOT / "data", env={"RAG_LLM_ENABLED": "0"})


@pytest.fixture()
def portal_ask(real_service, tmp_path):
    store = PortalStore(tmp_path / "portal.db")
    profile = _resolve_seeded_account(real_service.db, "CU-12288")

    def ask(question: str):
        req = PortalAskRequest(question=question, conversation_id=uuid.uuid4().hex)
        out = portal_lookup(real_service, store, profile, req)
        if out is None:
            out = real_service.ask_traced(AskRequest(
                question=question, user=User(id=profile["id"], role="customer"),
                conversation_id=f"portal:{profile['id']}:{req.conversation_id}",
            ))
        return out

    yield ask
    store.close()


def _ask(svc, question, uid="CU-12288", role="customer"):
    return svc.ask_traced(AskRequest(question=question, user=User(id=uid, role=role)))


# 1. Portal routing ---------------------------------------------------------------------------------

@pytest.mark.parametrize("question", [
    "What is the claim policy on pipeline tyres",
    "What is the claim policy on tyres",
    "what is your policy on tyre damage",
    "Tell me the policy for drunk driving",
    "which policy rule applies to engine damage from water",
    "What documents do I need if my car is stolen?",
    "How does salvage work if my car is a write-off?",
    "Does my NCB transfer when I sell the car?",
    "what's lanesure's policy if my car is stolen",
])
def test_rule_questions_are_not_answered_with_the_vehicle_list(portal_ask, question):
    _resp, trace = portal_ask(question)
    assert trace.topic != "customer_vehicles", question


@pytest.mark.parametrize("question", [
    "What vehicles do I have?", "what policies do i have", "show my policies", "which cars are insured",
    "list all my vehicles", "how many cars do i have", "tell me about my vehicles",
    "which policies are active on my account",
    "What are all my motor policies",
    "Whatever are all the my motor policies",
    "No can you list all the policies that I have",
    "Active policies",
])
def test_portfolio_listing_still_works(portal_ask, question):
    resp, trace = portal_ask(question)
    assert trace.topic == "customer_vehicles", question
    assert resp.value == 2


def test_incomplete_list_fragment_never_cites_network_garages(real_service):
    resp, trace = _ask(real_service, "Uh, can you tell me the list of")
    assert resp.refused is False
    assert resp.sources == []
    assert trace.outcome == "needs_clarification"


@pytest.mark.parametrize("question", [
    "my claims",
    "what claims do i have",
    "do i have any claims",
    "Uh, what are the active policies? Uh no claims I have",
    "open claims",
])
def test_claim_listing_still_works(portal_ask, question):
    _resp, trace = portal_ask(question)
    assert trace.topic == "customer_claims", question


@pytest.mark.parametrize("question", [
    "Recent Settlement Payouts",
    "my settlement payouts",
    "show my recent payments",
    "payout history",
])
def test_customer_settlement_payouts_listing_works(portal_ask, question):
    resp, trace = portal_ask(question)
    assert trace.topic == "customer_payments", question
    assert trace.outcome == "answered"
    assert resp.sources == ["database: payments"]
    assert "₹" in resp.answer


def test_customer_grievances_listing_works_without_breaking_grievance_sla(portal_ask):
    resp, trace = portal_ask("my grievances")
    assert trace.topic == "customer_grievances"
    assert resp.sources == ["database: grievances"]

    sla_resp, sla_trace = portal_ask("How long does LaneSure take to resolve a grievance?")
    assert sla_trace.topic != "customer_grievances"
    assert sla_resp.sources


def test_listing_helper_rejects_trailing_subject():
    assert _is_portfolio_listing("what vehicles do i have", _LIST_VEHICLES)
    assert not _is_portfolio_listing("what is the claim policy on tyres", _LIST_VEHICLES)
    assert not _is_portfolio_listing("does my car policy cover floods", _LIST_VEHICLES)


# 2. Tokenisation -----------------------------------------------------------------------------------

@pytest.mark.parametrize(("a", "b"), [
    ("injuries", "injury"), ("tyres", "tyre"), ("damaged", "damage"), ("covered", "cover"),
    ("depreciated", "depreciation"),
])
def test_inflections_fold_together(a, b):
    assert _stem(a) == _stem(b)


@pytest.mark.parametrize(("a", "b"), [("belongings", "belongs"), ("personal", "person"), ("accidental", "accident")])
def test_unrelated_words_stay_apart(a, b):
    assert _stem(a) != _stem(b)


def test_clause_codes_and_amounts_are_not_stemmed():
    assert _tokenize("C8 v5 50000 LS-PC-26-015553")[:3] == ["c8", "v5", "50000"]


# 3. Fail closed on boilerplate, homonyms and unmentioned items ------------------------------------

@pytest.mark.parametrize("question", [
    "Are head injuries covered in the claim?",
    "will it cover my personal belongings in the car",
    "Do you cover damage to personal items inside the car ?",
    "are things left in my car covered",
    "is my laptop stolen from the car covered",
    "is personal accident cover included",
    "Is personal accident cover for the driver included?",
    "does the policy cover injuries to the driver",
    "do you cover a rental car while mine is being repaired",
    "is rat bite damage covered",
    "is key replacement covered",
    "are my sunglasses and wallet left in the glovebox covered",
])
def test_unanswerable_coverage_questions_fail_closed(real_service, question):
    resp, trace = _ask(real_service, question)
    assert resp.refused is False
    assert resp.sources == [], f"{question!r} cited {resp.sources}"
    assert trace.outcome in ("not_found", "needs_clarification")


def test_homonym_never_becomes_evidence(real_service):
    hits = real_service.rag_index.retrieve("Are head injuries covered in the claim?", "customer")
    for h in hits:
        assert "injuri" in h.matched_terms, f"{h.chunk.citation} matched only {h.matched_terms}"


def test_boilerplate_only_overlap_is_not_retrieved(real_service):
    hits = real_service.rag_index.retrieve("Do you cover damage to personal items inside the car ?", "customer")
    assert all(h.chunk.citation != "16_Motor_Claims_Manual_2026.pdf, section 1.1" for h in hits)


def test_paraphrases_of_the_same_question_agree(real_service):
    outcomes = {
        _ask(real_service, q)[1].outcome
        for q in (
            "will it cover my personal belongings in the car",
            "Do you cover damage to personal items inside the car ?",
            "are personal belongings in the vehicle covered",
        )
    }
    assert outcomes == {"not_found"}


def test_extractive_fallback_fails_closed_when_llm_is_off():
    """Retrieval candidates alone never produce a verified answer without subject evidence."""
    idx = RagDocumentIndex.from_documents(ROOT / "data" / "documents")
    res = answer_with_rag_fallback(idx, "Are head injuries covered in the claim?", "customer", EvidenceLedger(),
                                   env={"RAG_LLM_ENABLED": "0"})
    assert res is not None and res.outcome == "not_found" and res.citations == []


# 4. Answerable questions keep their clause --------------------------------------------------------

@pytest.mark.parametrize(("question", "expected"), [
    ("Are tyres covered?", ("clause N2", "Schedule A")),
    ("What is the claim policy on tyres", ("clause N2", "Schedule A")),
    ("Is a damaged windscreen covered?", ("Schedule A",)),
    ("is fire damage covered", ("clause C1",)),
    ("is damage in a riot covered", ("clause C1",)),
    ("is wear and tear covered", ("clause E5",)),
    ("is damage that existed before the policy covered", ("clause E6",)),
    ("am i covered if i use my car for hire", ("clause E3",)),
    ("is damage covered if my car was being used as a cab", ("clause E3",)),
    ("Tell me the policy for drunk driving", ("clause E2",)),
    ("what does own damage mean", ("clause B2",)),
    ("what is the insured declared value", ("clause B1",)),
    ("What are the policy exclusions?", ("clause E",)),
    ("What is considered a night-time loss?", ("section 1.16",)),
    ("Which cities count as Metro Cities?", ("section 1.14",)),
    ("How does salvage work if my car is a write-off?", ("section 15.",)),
    ("what happens if repair cost is more than the idv", ("clause C7",)),
])
def test_answerable_questions_keep_their_clause(real_service, question, expected):
    resp, trace = _ask(real_service, question)
    assert trace.outcome == "answered", (question, resp.answer)
    assert any(e in s for s in resp.sources for e in expected), (question, resp.sources)


# 5. LLM budget -------------------------------------------------------------------------------------

def test_llm_chain_shares_one_deadline(monkeypatch):
    """A slow first provider must not leave the second provider a fresh full timeout."""
    import time

    import rag_fallback

    budgets: list[float] = []

    def slow_post(url, headers, payload, deadline_s):
        budgets.append(deadline_s)
        time.sleep(min(deadline_s, 0.6))
        raise TimeoutError

    monkeypatch.setattr(rag_fallback, "_post_with_wall_clock", slow_post)
    idx = RagDocumentIndex.from_documents(ROOT / "data" / "documents")
    hits = idx.retrieve("Are tyres covered?", "customer")
    env = {"RAG_LLM_ENABLED": "1", "RAG_LLM_TIMEOUT_S": "1.0", "GROQ_API_KEY": "k", "OPENROUTER_API_KEY": "k"}
    started = time.monotonic()
    res, err = _synthesize_with_free_llm("Are tyres covered?", hits, env)
    assert res is None and err
    assert time.monotonic() - started < 1.4
    assert len(budgets) <= 2 and (len(budgets) < 2 or budgets[1] < 0.6)


# 6. The LLM only sees eligible clauses; ranking and unknown items -----------------------------------

@pytest.fixture(scope="module")
def rag_idx():
    return RagDocumentIndex.from_documents(ROOT / "data" / "documents")


def _capture_llm(monkeypatch):
    import rag_fallback

    seen: list[list[str]] = []

    def fake_llm(question, hits, env, **kw):
        seen.append([h.chunk.citation for h in hits])
        return None, "test"

    monkeypatch.setattr(rag_fallback, "_synthesize_with_free_llm", fake_llm)
    return seen


@pytest.mark.parametrize("question", [
    "what is policy on pipeline tyres",
    "Are head injuries covered in the claim?",
    "Do you cover damage to personal items inside the car ?",
    "is damage to my car audio system covered",
])
def test_llm_is_not_called_when_no_clause_is_eligible(monkeypatch, rag_idx, question):
    """Partial or homonym matches never reach the model, so it can't phrase them as an answer."""
    seen = _capture_llm(monkeypatch)
    res = answer_with_rag_fallback(rag_idx, question, "customer", EvidenceLedger(), env={"RAG_LLM_ENABLED": "1"})
    assert seen == []
    assert res is None or (res.outcome == "not_found" and res.citations == [])


def test_llm_receives_only_eligible_clauses(monkeypatch, rag_idx):
    seen = _capture_llm(monkeypatch)
    answer_with_rag_fallback(rag_idx, "is flood damage covered", "customer", EvidenceLedger(),
                             env={"RAG_LLM_ENABLED": "1"})
    assert seen and seen[0][0].endswith("clause C1")
    # the engine-water exclusion is reached only through the synonym "water", so it follows C1
    assert all(not c.endswith("clause E4") for c in seen[0][:1])


@pytest.mark.parametrize("question", [
    "is flood damage covered",
    "what is lanesure policy about flood damage",
    "does my policy cover flood",
])
def test_literal_granting_clause_leads(real_service, question):
    """C1 says 'flood' and grants cover; the engine-water exclusion and desk tables come after it."""
    resp, trace = _ask(real_service, question)
    assert trace.outcome == "answered", resp.answer
    assert resp.sources[0].endswith("clause C1"), resp.sources


@pytest.mark.parametrize("question", [
    "What is your policy on seed damages",
    "does the policy cover damage from a meteorite",
    "is my hovercraft insured",
])
def test_items_the_documents_never_mention_say_so(real_service, question):
    resp, trace = _ask(real_service, question)
    assert trace.outcome == "not_found", (question, resp.answer)
    assert resp.sources == []


@pytest.mark.parametrize("question", [
    "What does my policy cover?",
    "asdfghjkl blorp qwerty",
])
def test_vague_or_gibberish_still_asks_to_clarify(real_service, question):
    _resp, trace = _ask(real_service, question)
    assert trace.outcome == "needs_clarification"


def test_close_misspelling_is_not_treated_as_unknown_item(rag_idx):
    assert rag_idx.looks_like_typo(_stem("deductable"))
    assert not rag_idx.looks_like_typo(_stem("seed"))


# 7. Accidental damage next-steps guidance & human handoff ------------------------------------------

@pytest.mark.parametrize("question", [
    "I got dent on the left door and right door what can i DO",
    "my car bumper got scratched in parking, what should I do?",
    "I had a minor accident, what are my next steps?",
])
def test_damage_next_steps_gives_grounded_claim_procedure(portal_ask, question):
    resp, trace = portal_ask(question)
    assert trace.outcome == "answered", (question, resp.answer)
    assert trace.topic == "claim_procedure_guidance"
    assert any(s.endswith("clause C1") for s in resp.sources), resp.sources
    assert any(s.endswith("clause F1") for s in resp.sources), resp.sources
    assert any(s.endswith("clause F3") for s in resp.sources), resp.sources
    assert any(s.endswith("clause F4") for s in resp.sources), resp.sources
    # CU-12288's policies are Wording v3 -> 7 days reporting window from clause F1
    assert "7 days" in resp.answer


def test_preexisting_dent_coverage_question_is_not_hijacked_by_damage_steps(portal_ask):
    resp, trace = portal_ask("Will you pay for a dent that was already there the day before my insurance began?")
    assert trace.topic != "claim_procedure_guidance"
    assert resp.refused is False


@pytest.mark.parametrize("question", [
    "what is policy on pipeline tyres",
    "What is your policy on seed damages",
    "is damage to my car audio system covered",
    "Are head injuries covered in the claim?",
])
def test_unanswerable_not_found_offers_human_agent(real_service, question):
    resp, trace = _ask(real_service, question)
    assert trace.outcome == "not_found", (question, resp.answer)
    assert "talk to a human" in resp.answer.lower(), resp.answer
    ok, _reason = check_speech_safety(resp.answer)
    assert ok is True


def test_human_handoff_followup_yes_and_decline(real_service, tmp_path):
    store = PortalStore(tmp_path / "portal_handoff.db")
    try:
        profile = _resolve_seeded_account(real_service.db, "CU-12288")
        conv = uuid.uuid4().hex

        def turn(q: str):
            req = PortalAskRequest(question=q, conversation_id=conv)
            out = portal_lookup(real_service, store, profile, req)
            if out is None:
                out = real_service.ask_traced(AskRequest(
                    question=q,
                    user=User(id=profile["id"], role="customer"),
                    conversation_id=f"portal:{profile['id']}:{conv}",
                ))
            record_human_offer_state(profile["id"], conv, out[0], out[1])
            return out

        r1, t1 = turn("What is your policy on seed damages")
        assert t1.outcome == "not_found"
        assert "talk to a human" in r1.answer.lower()

        r2, t2 = turn("yes")
        assert t2.outcome == "answered"
        assert t2.topic == "human_handoff"
        assert r2.sources == ["Circular_LS-CL-2025-09.pdf"]
        assert "8 AM to 10 PM" in r2.answer
        ok, _reason = check_speech_safety(r2.answer)
        assert ok is True

        # Trigger again and politely decline
        r3, t3 = turn("is damage to my car audio system covered")
        assert t3.outcome == "not_found"
        r4, t4 = turn("no thanks")
        assert t4.outcome == "conversational"
        assert t4.topic == "human_handoff_declined"
        assert r4.sources == []
    finally:
        store.close()


@pytest.mark.parametrize("request_text", ["I want to talk to a human agent", "Human", "Agent, please."])
def test_direct_talk_to_human_request(portal_ask, request_text):
    resp, trace = portal_ask(request_text)
    assert trace.outcome == "answered"
    assert trace.topic == "human_handoff"
    assert resp.sources == ["Circular_LS-CL-2025-09.pdf"]
    ok, _reason = check_speech_safety(resp.answer)
    assert ok is True


def test_damage_guidance_cites_each_applicable_reporting_window(real_service, tmp_path):
    store = PortalStore(tmp_path / "portal.db")
    try:
        profile = _resolve_seeded_account(real_service.db, "CU-10010")
        req = PortalAskRequest(question="I dented my door. What should I do?")
        resp, trace = portal_lookup(real_service, store, profile, req)
        assert trace.topic == "claim_procedure_guidance"
        assert "7 days under Wording v3" in resp.answer
        assert "48 hours under Wording v4" in resp.answer
        assert len([s for s in resp.sources if s.endswith("clause F1")]) == 2
        assert "₹50,000" not in resp.answer
    finally:
        store.close()
