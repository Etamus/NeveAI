import asyncio
import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, Depends, HTTPException, Request, FastAPI
from fastapi.testclient import TestClient

from neveai.utils.local_model_files import import_model_stream
from neveai.utils import engram


GGUF = b'GGUF' + (3).to_bytes(4, 'little') + bytes(16) + b'fixture weights'


async def chunks(data=GGUF, step=3):
    for start in range(0, len(data), step):
        yield data[start:start + step]


def test_import_preserves_bytes_and_publishes_only_at_end(tmp_path):
    async def observed():
        async for chunk in chunks():
            assert not (tmp_path / 'Model.gguf').exists()
            yield chunk
    result = asyncio.run(import_model_stream(tmp_path, 'Model.gguf', observed()))
    assert result == {'filename': 'Model.gguf', 'file_size': len(GGUF)}
    assert (tmp_path / 'Model.gguf').read_bytes() == GGUF
    assert len(list(tmp_path.iterdir())) == 1


def test_network_chunks_are_batched_without_changing_bytes(tmp_path, monkeypatch):
    original = asyncio.to_thread
    writes = []
    async def instrument(function, *args, **kwargs):
        if getattr(function, '__name__', '') == 'write':
            writes.append(len(args[0]))
        return await original(function, *args, **kwargs)
    monkeypatch.setattr(asyncio, 'to_thread', instrument)
    data = GGUF + bytes(3 * 1024 * 1024)
    asyncio.run(import_model_stream(tmp_path, 'Model.gguf', chunks(data, step=65536)))
    assert (tmp_path / 'Model.gguf').read_bytes() == data
    assert len(writes) == 4
    assert max(writes) == 1024 * 1024


@pytest.mark.parametrize('name', ['../x.gguf', '..\\x.gguf', 'C:x.gguf', 'x.txt', '', 'NUL.gguf', 'x.gguf ', 'x\x00.gguf'])
def test_invalid_names_rejected(tmp_path, name):
    with pytest.raises(ValueError):
        asyncio.run(import_model_stream(tmp_path, name, chunks()))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('data', [b'', b'GGUF', b'bad!' + bytes(30), b'GGUF' + bytes(30)])
def test_invalid_or_incomplete_gguf_is_cleaned(tmp_path, data):
    with pytest.raises(ValueError):
        asyncio.run(import_model_stream(tmp_path, 'Model.gguf', chunks(data)))
    assert not list(tmp_path.iterdir())


def test_duplicate_never_overwrites(tmp_path):
    (tmp_path / 'Model.gguf').write_bytes(b'keep')
    with pytest.raises(FileExistsError):
        asyncio.run(import_model_stream(tmp_path, 'Model.gguf', chunks()))
    assert (tmp_path / 'Model.gguf').read_bytes() == b'keep'


@pytest.mark.parametrize('error', [OSError('disk full'), asyncio.CancelledError(), RuntimeError('disconnected')])
def test_failed_or_cancelled_stream_cleans_partial_file(tmp_path, error):
    async def broken():
        yield GGUF[:24]
        raise error
    with pytest.raises(type(error)):
        asyncio.run(import_model_stream(tmp_path, 'Model.gguf', broken()))
    assert not list(tmp_path.iterdir())


def test_concurrent_duplicate_import_preserves_winner(tmp_path):
    async def run():
        return await asyncio.gather(*(import_model_stream(tmp_path, 'Model.gguf', chunks()) for _ in range(2)), return_exceptions=True)
    result = asyncio.run(run())
    assert sum(isinstance(value, dict) for value in result) == 1
    assert sum(isinstance(value, FileExistsError) for value in result) == 1
    assert (tmp_path / 'Model.gguf').read_bytes() == GGUF
    assert len(list(tmp_path.iterdir())) == 1


def import_route(tmp_path):
    source = Path(__file__).resolve().parents[2] / 'neveai/routers/llamacpp.py'
    tree = ast.parse(source.read_text(encoding='utf8'))
    tree.body = [node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == 'import_local_model']
    router = APIRouter()
    async def admin():
        return {'role': 'admin'}
    ns = dict(router=router, Request=Request, Depends=Depends, get_admin_user=admin, HTTPException=HTTPException,
              MODELS_DIR=tmp_path, import_model_stream=import_model_stream, _vram_cache={'timestamp': 99},
              asyncio=asyncio, _MODEL_FILES_LOCK=asyncio.Lock(), engram=engram, ENGRAM_DIR=engram.component_dir(tmp_path))
    exec(compile(tree, str(source), 'exec'), ns)
    return router, ns, admin


def test_endpoint_auth_validation_and_cache_invalidation(tmp_path):
    router, ns, admin = import_route(tmp_path)
    assert router.routes[0].dependant.dependencies[0].call is admin
    request = SimpleNamespace(stream=chunks, app=SimpleNamespace(state=SimpleNamespace(BASE_MODELS='cached')))
    asyncio.run(ns['import_local_model'](request, 'Model.gguf', user={'role': 'admin'}))
    assert request.app.state.BASE_MODELS is None
    assert ns['_vram_cache']['timestamp'] == 0
    with pytest.raises(HTTPException) as error:
        asyncio.run(ns['import_local_model'](request, 'Model.gguf', user={'role': 'admin'}))
    assert error.value.status_code == 409
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        response = client.post('/models/import?filename=HTTP.gguf', content=GGUF)
        assert response.status_code == 200
        assert (tmp_path / 'HTTP.gguf').read_bytes() == GGUF
        assert client.post('/models/import?filename=HTTP.gguf', content=GGUF).status_code == 409
        assert client.post('/models/import?filename=bad.gguf', content=b'not a model').status_code == 400
        async def denied():
            raise HTTPException(status_code=403)
        app.dependency_overrides[admin] = denied
        assert client.post('/models/import?filename=denied.gguf', content=GGUF).status_code == 403
        assert not (tmp_path / 'denied.gguf').exists()
