"""Bounded search for indexed attachments. Public routes validate collection access first."""
import asyncio
import logging
import math
import os
import re

import psutil

from neveai.retrieval import document_encoder
from neveai.retrieval.bm25_cache import FILE_TERM, create_bm25_retriever, document_terms

log = logging.getLogger(__name__)


def default_lexical_weight():
    from neveai.config import ENABLE_RAG_HYBRID_SEARCH
    # An explicit operator choice (including False) takes precedence over automatic file search.
    if (ENABLE_RAG_HYBRID_SEARCH.config_value is not None or "ENABLE_RAG_HYBRID_SEARCH" in os.environ):
        return .5 if ENABLE_RAG_HYBRID_SEARCH.value else 0.
    return 0. if os.getenv("NEVE_RAG_FILE_HYBRID", "auto").lower() in {"0", "off", "false"} else .5


def compatible_embedding_function(collection, base):
    profile = (collection.metadata or {}).get("neve_document_encoder")
    if not profile:
        return base
    if profile != document_encoder.PROFILE:
        raise ValueError("Modelo de busca do índice não reconhecido.")

    async def embed(value, prefix=None, user=None):
        # The explicit cross-encoder/threshold route embeds one query or a list of passages.
        return await document_encoder.encode(value, query=isinstance(value, str))
    return embed


def _bounded_corpus(collection, count, queries, dense_available):
    budget = 128 if psutil.virtual_memory().available < 2 * 1024**3 else 512
    if count <= budget:
        corpus = collection.get(limit=budget, include=["documents", "metadatas"])
    else:
        # Never materialize a large index on each question. Use Chroma's text
        # filter for specific identifiers, or a few terms if the encoder is unavailable.
        tokens = FILE_TERM.findall(" ".join(queries)[:8192])
        terms = sorted(dict.fromkeys(t for t in tokens if len(t) >= 3 and
                       (not dense_available or any(c.isdigit() for c in t))), key=len, reverse=True)[:4]
        if not terms:
            return None
        clauses = [{"$contains": t} for t in dict.fromkeys(v for t in terms for v in (t, t.upper(), t.lower()))]
        corpus = collection.get(where_document=clauses[0] if len(clauses) == 1 else {"$or": clauses},
                                limit=min(budget, 64), include=["documents", "metadatas"])
    if not corpus["ids"] or sum(len(doc or "") for doc in corpus["documents"]) > 1_000_000:
        return None
    return corpus


def _auto_weight(terms, vectorizer, weight):
    # A rare, literal record number is much stronger evidence than a semantic near-match.
    n = vectorizer.corpus_size
    rare = math.log((n + 1) / (max(1, n // 10) + .5))
    for term in terms:
        if (any(ch.isdigit() for ch in term) and len(term) >= 3
                and vectorizer.idf.get(term, 0) >= rare):
            return max(weight, .85)
    return weight


def _rank_query(collection, count, query, vector, lexical, corpus, k, weight, auto):
    window = min(count, max(k, min(48, 3 * k)))
    matches = {}
    if vector is not None:
        result = collection.query(query_embeddings=[vector], n_results=window,
                                  include=["documents", "metadatas", "distances"])
        for index, item_id in enumerate(result["ids"][0]):
            matches[item_id] = [result["documents"][0][index], result["metadatas"][0][index],
                                1 - float(result["distances"][0][index]) / 2, index, None]
    if lexical is not None:
        terms = set(document_terms(query[:8192]))
        terms = sorted((t for t in terms if t in lexical.vectorizer.idf),
                       key=lambda t: (-lexical.vectorizer.idf[t], t))[:48]
        scores = lexical.vectorizer.get_scores(terms)
        if auto:
            weight = _auto_weight(terms, lexical.vectorizer, weight)
        ordered = sorted((i for i, s in enumerate(scores) if s > 0), key=scores.__getitem__, reverse=True)
        for rank, index in enumerate(ordered[:window]):
            item_id = corpus["ids"][index]
            item = matches.setdefault(item_id, [corpus["documents"][index], corpus["metadatas"][index], 0., None, None])
            item[4] = rank
        if ordered:
            for item in matches.values():
                dense, sparse = item[3:]
                item[2] = ((1 - weight) * 13 / (13 + dense) if dense is not None else 0.) + (
                    weight * 13 / (13 + sparse) if sparse is not None else 0.)
    return matches


async def search_file(backend, name, queries, base_embed, k, *, lexical_weight=None, query_vectors=None):
    """Each on-disk index determines its own vector space, never the currently loaded chat LLM."""
    from neveai.config import RAG_EMBEDDING_QUERY_PREFIX

    empty = {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}
    if not queries or k <= 0:
        return empty
    collection = await asyncio.to_thread(backend.client.get_collection, name=name)
    count = await asyncio.to_thread(collection.count)
    if not count:
        return empty
    weight = default_lexical_weight() if lexical_weight is None else min(1., max(0., lexical_weight))
    vectors = None
    if weight < 1:
        try:
            profile = (collection.metadata or {}).get("neve_document_encoder")
            key = (profile, tuple(queries))
            if query_vectors is not None and key in query_vectors:
                vectors = query_vectors[key]
            elif profile == document_encoder.PROFILE:
                vectors = await document_encoder.encode(queries, query=True)
            elif not profile:
                vectors = await base_embed(queries, prefix=RAG_EMBEDDING_QUERY_PREFIX)
            if query_vectors is not None and vectors is not None:
                query_vectors[key] = vectors
        except Exception as exc:
            log.warning("Document encoder unavailable; using lexical search (%s)", type(exc).__name__)
    if vectors is None:
        weight = 1.

    def rank():
        corpus = _bounded_corpus(collection, count, queries, vectors is not None) if weight else None
        lexical = None
        if corpus and any(re.search(r"\w", text) for text in corpus["documents"]):
            lexical = create_bm25_retriever(name, corpus["documents"], corpus["metadatas"], k, file_tokens=True)
        best = {}
        for qi, query in enumerate(queries):
            matches = _rank_query(collection, count, query, vectors[qi] if vectors is not None else None,
                                  lexical, corpus, k, weight, lexical_weight is None)
            for key, item in matches.items():
                if key not in best or best[key][2] < item[2]:
                    best[key] = item
        keys = sorted(best, key=lambda key: best[key][2], reverse=True)[:k]
        return {"ids": [keys], "documents": [[best[key][0] for key in keys]],
                "metadatas": [[best[key][1] for key in keys]], "distances": [[best[key][2] for key in keys]]}
    return await asyncio.to_thread(rank)
