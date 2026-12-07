"""Bounded, content-addressed BM25 indexes; request metadata is never shared."""

import hashlib
import math
import re
import threading
import unicodedata
from collections import OrderedDict

_indexes = OrderedDict()
_lock = threading.Lock()
_MAX_BYTES = 2 * 1024 * 1024
_MAX_ENTRIES = 4
FILE_TERM = re.compile(r"\w+(?:(?:[./:-]|,(?=\d))\w+)*")


def document_terms(text):
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(char for char in folded if not unicodedata.combining(char))
    return FILE_TERM.findall(folded)


def create_bm25_retriever(collection, texts, metadatas, k, *, file_tokens=False):
    from langchain_community.retrievers import BM25Retriever
    from langchain_core.documents import Document

    digest = hashlib.sha256()
    size = 0
    for text in texts:
        raw = text.encode("utf-8")
        size += len(raw)
        digest.update(len(raw).to_bytes(8, "big"))
        digest.update(raw)
    key = (collection, digest.digest(), file_tokens)
    # Index construction and access happen in a worker, not in the event loop.
    with _lock:
        saved = _indexes.pop(key, None)
        if saved is None:
            if file_tokens:
                from rank_bm25 import BM25Okapi

                # Positive IDF also works for one- and two-page documents without
                # assigning a negative/zero score to a matching exact identifier.
                class FileBM25(BM25Okapi):
                    def _calc_idf(self, nd):
                        self.idf = {term: math.log1p((self.corpus_size - n + .5) / (n + .5))
                                    for term, n in nd.items()}

                vectorizer = FileBM25([document_terms(text) for text in texts])
            else:
                vectorizer = BM25Retriever.from_texts(texts=texts, metadatas=metadatas, k=k).vectorizer
            saved = (vectorizer, size)
        if size <= _MAX_BYTES:
            _indexes[key] = saved
            while len(_indexes) > _MAX_ENTRIES or sum(item[1] for item in _indexes.values()) > _MAX_BYTES:
                _indexes.popitem(last=False)
    # Reranking adds scores to metadata. Each request must own its documents.
    return BM25Retriever(
        vectorizer=saved[0], k=k,
        **({"preprocess_func": document_terms} if file_tokens else {}),
        docs=[Document(page_content=text, metadata=dict(meta)) for text, meta in zip(texts, metadatas)],
    )
