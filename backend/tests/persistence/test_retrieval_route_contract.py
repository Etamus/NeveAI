import ast
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Optional
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import BaseModel


def routes():
    source = Path(__file__).parents[2] / "neveai/routers/retrieval.py"
    names = {"QueryDocForm", "QueryCollectionsForm", "query_doc_handler", "query_collection_handler"}
    nodes = [node for node in ast.parse(source.read_text(encoding="utf-8")).body if isinstance(node, (ast.ClassDef, ast.AsyncFunctionDef)) and node.name in names]
    for node in nodes:
        node.decorator_list = []
    scope = dict(asyncio=asyncio, BaseModel=BaseModel, Optional=Optional, Request=object, Depends=lambda value: None,
                 get_verified_user=None, _validate_collection_access=Mock(),
                 VECTOR_DB_CLIENT=NS(get=Mock(return_value={})),
                 query_doc_with_hybrid_search=AsyncMock(return_value={"ok": True}),
                 query_collection_with_hybrid_search=AsyncMock(return_value={"ok": True}),
                 query_collection=AsyncMock(return_value={"ok": True}),
                 query_doc=Mock(return_value={"ok": True}), RAG_EMBEDDING_QUERY_PREFIX="", log=Mock())
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), scope)
    return scope


@pytest.mark.parametrize("collection", [False, True])
@pytest.mark.parametrize("weight", [None, 0, .5, 1])
def test_hybrid_defaults_and_zero_values_reach_retriever(collection, weight):
    scope = routes()
    config = NS(ENABLE_RAG_HYBRID_SEARCH=True, TOP_K=5, TOP_K_RERANKER=5,
                RELEVANCE_THRESHOLD=.4, HYBRID_BM25_WEIGHT=.7, ENABLE_RAG_HYBRID_SEARCH_ENRICHED_TEXTS=False)
    request = NS(app=NS(state=NS(config=config, RERANKING_FUNCTION=None, EMBEDDING_FUNCTION=AsyncMock())))
    cls = scope["QueryCollectionsForm" if collection else "QueryDocForm"]
    arguments = {"collection_names": ["file-owned"]} if collection else {"collection_name": "file-owned"}
    form = cls(**arguments, query="question", hybrid=True, hybrid_bm25_weight=weight, r=0)
    result = asyncio.run(scope["query_collection_handler" if collection else "query_doc_handler"](request, form, NS(id="owner")))
    assert result == {"ok": True}
    scope["_validate_collection_access"].assert_called_once()
    call = scope["query_collection_with_hybrid_search" if collection else "query_doc_with_hybrid_search"].call_args.kwargs
    assert call["hybrid_bm25_weight"] == (.7 if weight is None else weight)
    assert call["r"] == 0


def test_optional_backend_initialization_falls_back_to_cpu(monkeypatch):
    source = Path(__file__).parents[2] / "neveai/routers/retrieval.py"
    node = next(node for node in ast.parse(source.read_text(encoding="utf-8")).body if isinstance(node, ast.FunctionDef) and node.name == "get_ef")
    native = object()
    calls = []
    def create(*args, **kwargs):
        calls.append(kwargs)
        if kwargs["backend"] != "torch":
            raise ImportError("optional backend missing")
        return native
    monkeypatch.setitem(sys.modules, "sentence_transformers", NS(SentenceTransformer=create))
    scope = dict(RAG_EMBEDDING_MODEL_AUTO_UPDATE=False, RAG_EMBEDDING_MODEL_TRUST_REMOTE_CODE=False,
                 DEVICE_TYPE="cpu", SENTENCE_TRANSFORMERS_BACKEND="onnx", SENTENCE_TRANSFORMERS_MODEL_KWARGS={},
                 get_model_path=lambda *args: "cached-model", log=Mock())
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), scope)
    assert scope["get_ef"]("", "same-model") is native
    assert [call["backend"] for call in calls] == ["onnx", "torch"]
    assert calls[-1]["device"] == "cpu"
