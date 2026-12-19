"""SOTA hybrid dense + BM25 + RRF + multi-signal reranker with 3-persona RBAC."""
import os
import re
from functools import lru_cache
from pathlib import Path

CHROMA_PATH = Path(os.environ.get("CHROMA_PATH", Path(__file__).with_name(".chroma")))
PUBLIC_COLLECTION = "lanesure_public_docs"
MANAGER_COLLECTION = "lanesure_manager_restricted_docs"

CURRENT_LANESURE_FILTER = {"$and": [
    {"authority": {"$eq": "lanesure"}},
    {"document_status": {"$eq": "issued"}},
]}
CUSTOMER_LANESURE_FILTER = {"$and": [
    {"authority": {"$eq": "lanesure"}},
    {"document_status": {"$eq": "issued"}},
    {"access_tier": {"$eq": "customer"}},
]}
ISSUED_ALL_AUTHORITY_FILTER = {"document_status": {"$eq": "issued"}}
CUSTOMER_ALL_AUTHORITY_FILTER = {"$and": [
    {"document_status": {"$eq": "issued"}},
    {"access_tier": {"$eq": "customer"}},
]}

_lexical_cache: dict[tuple[str, str], tuple[list, list, list, object]] = {}

QUERY_EXPANSIONS = {
    "rc book": "registration certificate digilocker certified copy",
    "rc": "registration certificate digilocker",
    "tyre": "tyres tubes batteries schedule a",
    "katega": "depreciation deductibles",
    "kitna": "how much percentage rate",
    "agar": "if",
    "nil dep": "nil depreciation add-on zd",
    "flatbed": "towing haulage workshop",
    "hospitalisation": "health policy sahyadri",
    "hospitalization": "health policy sahyadri",
    "night": "night-time physical survey",
    "odometer": "odometer reading high-use high usage",
    "update": "customer update frequency hours",
    "cashless": "network garage suspended reinstated cashless",
    "photo": "photograph photo assessment estimate limit",
    "authority to approve": "approval limits claims executive claims manager rupees",
    "approve": "approval limits claims executive claims manager",
}

DOC_TYPE_AUTHORITY_WEIGHT = {
    "policy_wording": 0.015,
    "circular": 0.012,
    "procedure": 0.010,
    "rate_table": 0.010,
    "bulletin": 0.008,
    "claims_evidence": 0.008,
    "siu": 0.012,
    "garage_directory": 0.005,
    "memo": 0.006,
    "faq": -0.004,
    "brochure": -0.004,
    "other_insurer": -0.008,
}


@lru_cache(maxsize=1)
def get_collections():
    import chromadb
    from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

    client = chromadb.PersistentClient(path=str(CHROMA_PATH))
    embedder = DefaultEmbeddingFunction()
    return (
        client.get_or_create_collection(PUBLIC_COLLECTION, embedding_function=embedder),
        client.get_or_create_collection(MANAGER_COLLECTION, embedding_function=embedder),
    )


def expand_query(question: str) -> str:
    low = question.lower()
    extras = [exp for key, exp in QUERY_EXPANSIONS.items() if key in low]
    return f"{question} {' '.join(extras)}".strip() if extras else question


def _where_for(role: str, include_external: bool = False) -> tuple[dict, str]:
    if role == "customer":
        if include_external:
            return CUSTOMER_ALL_AUTHORITY_FILTER, "customer_ext"
        return CUSTOMER_LANESURE_FILTER, "customer"
    if include_external:
        return ISSUED_ALL_AUTHORITY_FILTER, "staff_ext"
    return CURRENT_LANESURE_FILTER, "staff"


def _rerank_score(base_rrf: float, query_terms: set[str], entities: list[str], doc_text: str, meta: dict) -> float:
    score = base_rrf
    low_doc = doc_text.lower()
    # Exact entity match boost (claim IDs, garage IDs, circular IDs, policy numbers)
    for ent in entities:
        if ent.lower() in low_doc:
            score += 0.035
    # Authority hierarchy boost (wording/circulars > FAQ/brochure)
    score += DOC_TYPE_AUTHORITY_WEIGHT.get(meta.get("doc_type", ""), 0.0)
    # Explicit future-year boost when the question asks about 2027
    if "2027" in query_terms and "2027" in (meta.get("source", "") + " " + meta.get("doc_date", "")):
        score += 0.025
    # Term coverage bonus
    if query_terms:
        hits = sum(1 for t in query_terms if len(t) > 2 and t in low_doc)
        score += 0.004 * min(hits, 6)
    return score


def retrieve(
    question: str,
    role: str,
    k: int = 8,
    include_external: bool = False,
    doc_types: list[str] | None = None,
) -> list[dict]:
    """Hybrid dense + BM25 + RRF + multi-signal reranking, with 3-persona RBAC."""
    from rank_bm25 import BM25Okapi

    public, restricted = get_collections()
    where_public, scope = _where_for(role, include_external=include_external)
    allowed = [("public", public, where_public, scope)]
    if role == "claims_manager":
        allowed.append(("manager", restricted, CURRENT_LANESURE_FILTER, "manager"))

    expanded = expand_query(question)
    terms = re.findall(r"\w+", expanded.lower())
    term_set = set(terms)
    entities = re.findall(r"\b(?:CL-\d{2}-\d+|G-\d+|LS-PC-\d{2}-\d+|LS/CL/\d{4}/\d+|SV-\d{2}-\d+|20\d{2}-\d{2}-\d{2})\b", question, re.I)

    candidates: dict[tuple[str, str], dict] = {}
    for tag, collection, where_filter, cache_scope in allowed:
        count = collection.count()
        if not count:
            continue
        effective_where = where_filter
        if doc_types:
            effective_where = {"$and": [where_filter, {"doc_type": {"$in": doc_types}}]}

        result = collection.query(
            query_texts=[expanded],
            n_results=min(30, count),
            where=effective_where,
            include=["documents", "metadatas", "distances"],
        )
        docs = result.get("documents", [[]])[0]
        metas = result.get("metadatas", [[]])[0]
        ids = result.get("ids", [[]])[0]
        dense_rank = {doc_id: i + 1 for i, doc_id in enumerate(ids)}

        cache_key = (collection.name, cache_scope)
        if cache_key not in _lexical_cache:
            corpus = collection.get(where=where_filter, include=["documents", "metadatas"])
            all_docs = corpus.get("documents", [])
            all_metas = corpus.get("metadatas", [])
            all_ids = corpus.get("ids", [])
            bm25 = BM25Okapi([re.findall(r"\w+", d.lower()) for d in all_docs]) if all_docs else None
            _lexical_cache[cache_key] = (all_docs, all_metas, all_ids, bm25)
        all_docs, all_metas, all_ids, bm25 = _lexical_cache[cache_key]

        if bm25:
            scores = bm25.get_scores(terms)
            allowed_indices = [
                i for i in range(len(scores))
                if scores[i] > 0 and (not doc_types or all_metas[i].get("doc_type") in doc_types)
            ]
            top_lex = sorted(allowed_indices, key=lambda x: -scores[x])[:30]
            lexical = {all_ids[i]: rank + 1 for rank, i in enumerate(top_lex)}
        else:
            lexical = {}

        doc_by_id = dict(zip(ids, zip(docs, metas)))
        for doc_id in set(dense_rank) | set(lexical):
            if doc_id not in doc_by_id:
                idx = all_ids.index(doc_id)
                doc_by_id[doc_id] = (all_docs[idx], all_metas[idx])
            text, meta = doc_by_id[doc_id]
            rrf = (1 / (60 + dense_rank[doc_id]) if doc_id in dense_rank else 0.0) + (
                1 / (60 + lexical[doc_id]) if doc_id in lexical else 0.0
            )
            reranked = _rerank_score(rrf, term_set, entities, text, meta)
            candidates[(tag, doc_id)] = {
                "text": text,
                "meta": meta,
                "score": reranked,
                "rrf": rrf,
            }

    ranked = sorted(candidates.values(), key=lambda item: item["score"], reverse=True)[:k]

    # Cross-reference follower: if top results cite a Circular LS/CL/YYYY/NN,
    # or an Endorsement E-NN / Annexure X, pull those referenced chunks.
    seen_sources = {r["meta"].get("source") for r in ranked}
    seen_texts = {r["text"] for r in ranked}
    extra_circulars = []
    endorsement_refs: list[tuple[str, str]] = []
    for item in ranked[:4]:
        src = item["meta"].get("source", "")
        for yr, num in re.findall(r"LS/CL/(20\d{2})/(\d{2})", item["text"]):
            target_src = f"10_Circulars/Circular_LS-CL-{yr}-{num}.pdf"
            if target_src not in seen_sources and role != "customer":
                seen_sources.add(target_src)
                extra_circulars.append(target_src)
        for ref in re.findall(r"\b(?:Endorsement\s+E-\d+|Annexure\s+[A-Z])\b", item["text"], re.I):
            if src:
                endorsement_refs.append((src, ref))
    if extra_circulars:
        for src in extra_circulars[:2]:
            res = public.get(where={"$and": [{"source": {"$eq": src}}, where_public]}, include=["documents", "metadatas"])
            for d, m in zip(res.get("documents") or [], res.get("metadatas") or []):
                if d not in seen_texts:
                    seen_texts.add(d)
                    ranked.append({"text": d, "meta": m, "score": 0.0, "rrf": 0.0})
    if endorsement_refs:
        for src, ref in endorsement_refs[:2]:
            res = public.get(where={"$and": [{"source": {"$eq": src}}, where_public]}, include=["documents", "metadatas"])
            for d, m in zip(res.get("documents") or [], res.get("metadatas") or []):
                if ref.lower() in d.lower() and d not in seen_texts:
                    seen_texts.add(d)
                    ranked.append({"text": d, "meta": m, "score": 0.0, "rrf": 0.0})

    return ranked[: k + 3]
