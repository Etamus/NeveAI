"""Offline smoke test: upload -> SQLite/Chroma -> focused and full chat retrieval.

Run with the backend Python. Only isolated temporary storage is written.
"""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace as NS
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


async def verify():
    import torch
    from fastapi import HTTPException
    from huggingface_hub import snapshot_download
    from sentence_transformers import SentenceTransformer
    from neveai.internal.db import get_db
    from neveai.models.files import FileForm, Files
    from neveai.retrieval import document_encoder as e5
    from neveai.retrieval.utils import get_embedding_function, get_sources_from_items
    from neveai.routers import retrieval as api

    legacy_name = "sentence-transformers/all-MiniLM-L6-v2"
    legacy_path = snapshot_download(legacy_name, local_files_only=True,
                                    cache_dir=os.getenv("SENTENCE_TRANSFORMERS_HOME"))
    torch.set_num_threads(2)
    legacy = SentenceTransformer(legacy_path, device="cpu", local_files_only=True, trust_remote_code=False)
    cfg = NS(CHUNK_MIN_SIZE_TARGET=0, CHUNK_SIZE=800, CHUNK_OVERLAP=64, TEXT_SPLITTER="character",
             ENABLE_MARKDOWN_HEADER_TEXT_SPLITTER=True, RAG_EMBEDDING_ENGINE="", RAG_EMBEDDING_MODEL=legacy_name,
             RAG_EMBEDDING_BATCH_SIZE=8, ENABLE_RAG_HYBRID_SEARCH=False, BYPASS_EMBEDDING_AND_RETRIEVAL=False,
             ENABLE_RAG_HYBRID_SEARCH_ENRICHED_TEXTS=False, RELEVANCE_THRESHOLD=0., RAG_FULL_CONTEXT=False,
             PDF_EXTRACT_IMAGES=False, PDF_LOADER_MODE="page", TOP_K=3, TOP_K_RERANKER=3, HYBRID_BM25_WEIGHT=.5)
    state = NS(main_loop=asyncio.get_running_loop(), config=cfg, EMBEDDING_FUNCTION=get_embedding_function(legacy, 8),
               RERANKING_FUNCTION=None)
    request = NS(app=NS(state=state))
    owner = NS(id="smoke-owner", role="user")
    text = "\n".join(f"Comprovante NF-{i:05d}: pagamento autorizado para a unidade {i}. "
                     "Contrato de fornecimento regular, sujeito a auditoria." for i in range(230))
    text += "\nRegistro ZX-81974: a data de entrega foi adiada para junho."
    def index(file_id):
        with get_db() as db:
            return api.process_file(request, api.ProcessFileForm(file_id=file_id), owner, db)

    for mode in ("off", "cached"):
        os.environ["NEVE_RAG_DOCUMENT_MODEL"] = mode
        fid = str(uuid4())
        path = Path(os.environ["DATA_DIR"]) / f"{fid}.txt"
        path.write_text(text, encoding="utf-8")
        form = FileForm(id=fid, filename=path.name, path=str(path), meta={"content_type": "text/plain"})
        assert Files.insert_new_file(owner.id, form)
        result = await asyncio.to_thread(index, fid)
        assert result["status"] and "ZX-81974" in result["content"]
        name = f"file-{fid}"
        actual_profile = (api.VECTOR_DB_CLIENT.client.get_collection(name).metadata or {}).get("neve_document_encoder")
        assert actual_profile == e5.profile_for_new_index(len(text))
        question = "Qual a data de entrega do registro ZX-81974?"
        response = await api.query_doc_handler(request, api.QueryDocForm(collection_name=name, query=question), owner)
        assert "junho" in response["documents"][0][0]
        item = {"id": fid, "type": "file", "name": form.filename}
        for full in (False, True):
            sources = await get_sources_from_items(request, [{**item, **({"context": "full"} if full else {})}],
                        [question], state.EMBEDDING_FUNCTION, 3, None, 3, 0, .5, False, user=owner)
            assert sources and "ZX-81974" in sources[0]["document"][0]
            if full:
                assert sources[0]["document"] == [result["content"]]
        try:
            await api.query_doc_handler(request, api.QueryDocForm(collection_name=name, query=question),
                                        NS(id="other", role="user"))
        except HTTPException as exc:
            assert exc.status_code == 403
        else:
            raise AssertionError("Another account could query a private file")
        for attrs in ({}, {"context": "full"}):
            denied = await get_sources_from_items(request, [{**item, **attrs}], [question],
                         state.EMBEDDING_FUNCTION, 3, None, 3, 0, .5, False, user=NS(id="other", role="user"))
            assert not denied
        print(f"PASS upload, index, top-1, chat in both modes and access: {actual_profile or legacy_name}", flush=True)

    import io
    from fpdf import FPDF
    from PIL import Image, ImageDraw, ImageFont
    from neveai.utils.middleware import _get_small_file_sources, get_source_context
    fid = str(uuid4())
    path = Path(os.environ["DATA_DIR"]) / f"{fid}.pdf"
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.text(15, 25, "Contrato de fornecimento")
    pdf.add_page()
    pdf.text(15, 15, "Resumo")
    image = Image.new("RGB", (930, 180), "white")
    font = ImageFont.truetype("arial.ttf", 38) if os.name == "nt" else ImageFont.truetype("DejaVuSans.ttf", 38)
    ImageDraw.Draw(image).text((20, 65), "Valor final: 7419 reais", font=font, fill="black")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    pdf.image(buf, 12, 30, 185, 38)
    pdf.output(path)
    assert Files.insert_new_file(owner.id, FileForm(id=fid, filename=path.name, path=str(path),
                                meta={"content_type": "application/pdf"}))
    result = await asyncio.to_thread(index, fid)
    assert result["status"] and "7419" in result["content"]
    item = {"type": "file", "id": fid, "name": path.name}
    direct = _get_small_file_sources([item], owner)
    full = await get_sources_from_items(request, [{**item, "context": "full"}], ["Qual o valor?"], state.EMBEDDING_FUNCTION,
                                        3, None, 3, 0, .5, False, user=owner)
    for sources in (direct, full):
        context = get_source_context(sources)
        assert 'page="2"' in context and "7419" in context.partition('page="2"')[2]
    partial = {"partial_pages": ",".join(str(i) for i in range(1, 101)), "partial_page_count": 100}
    tag = get_source_context([{"source": item, "document": ["A", "B"], "metadata": [partial, partial]}])
    assert tag.count("partially_read_pages=") == 1 and 'partially_read_page_count="100"' in tag
    print("PASS mixed PDF -> index + full text + small attachment: amount on page 2", flush=True)

    if "--rankings" in sys.argv:
        from collections import Counter
        from neveai.retrieval.file_search import search_file
        sample = json.loads((ROOT / "scripts/fixtures/document_retrieval/pt_en_v1.json").read_text(encoding="utf-8"))
        docs = sample["documents"]
        for mode in ["off", "cached"]:
            os.environ["NEVE_RAG_DOCUMENT_MODEL"] = mode
            profile = e5.profile_for_new_index(20000)
            if mode == "cached" and not profile:
                print("SKIP E5 ranking: no compatible cached model")
                continue
            texts = [d["text"] for d in docs]
            values = (await e5.encode(texts, query=False) if profile else await state.EMBEDDING_FUNCTION(texts))
            name = "file-" + str(uuid4())
            api.VECTOR_DB_CLIENT.insert(name, [{"id": d["id"], "text": d["text"], "metadata": {"source": "fixture"},
                                                 "vector": v} for d, v in zip(docs, values, strict=True)],
                                        index_profile=profile)
            scores = {key: Counter() for key in ("fixed", "auto")}
            for q in sample["queries"]:
                vectors = {}
                for key in scores:
                    ranked = (await search_file(api.VECTOR_DB_CLIENT, name, [q["text"]], state.EMBEDDING_FUNCTION,
                              3, lexical_weight=.5 if key == "fixed" else None, query_vectors=vectors))["ids"][0]
                    scores[key]["top1"] += q["gold"] in ranked[:1]
                    scores[key]["top3"] += q["gold"] in ranked
                    scores[key][q["kind"]] += q["gold"] in ranked[:1]
            print(f"Production ranking {mode}, {len(sample['queries'])} queries: {scores}", flush=True)


if __name__ == "__main__":
    if "--isolated-child" in sys.argv:
        sys.path.insert(0, str(ROOT / "backend"))
        asyncio.run(verify())
    else:
        with tempfile.TemporaryDirectory(prefix="neve-document-rag-") as tmp:
            env = {**os.environ, "DATA_DIR": tmp, "DATABASE_URL": f"sqlite:///{Path(tmp).as_posix()}/test.db",
                   "STATIC_DIR": str(Path(tmp) / "static"), "ENABLE_DB_MIGRATIONS": "true",
                   "OFFLINE_MODE": "true", "HF_HUB_OFFLINE": "1", "USE_CUDA_DOCKER": "false",
                   "CHROMA_HTTP_HOST": "", "TOKENIZERS_PARALLELISM": "false"}
            subprocess.run([sys.executable, str(Path(__file__).resolve()), "--isolated-child", *sys.argv[1:]],
                           cwd=ROOT / "backend", env=env, check=True)
