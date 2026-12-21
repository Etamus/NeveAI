import asyncio
import hashlib
import logging
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from neveai.utils.hf_model_catalog import HuggingFaceCatalog, group_files, local_filename, validate_file, validate_repo
from neveai.routers import hf_models as api

def test_catalog_sort_is_forwarded_and_cached_independently():
    calls = []
    def serve(request):
        calls.append(request.url.params)
        return httpx.Response(200, json=[{'id':'NeveAI/Example', 'gguf':{'totalFileSize':42},
                                          'downloads':7, 'createdAt':'2026-10-01'}])
    async def run():
        client = HuggingFaceCatalog(transport=httpx.MockTransport(serve))
        for sort in ('name', 'recent', 'downloads', 'name'):
            await client.search('demo', sort=sort)
        assert [p['sort'] for p in calls] == ['id', 'createdAt', 'downloads']
        assert calls[0]['direction'] == '1'
        assert (await client.curated_stats())['NeveAI/Example']['downloads'] == 7
        with pytest.raises(ValueError):
            await client.search(sort='unknown')
    asyncio.run(run())


DATA = b'GGUF' + (3).to_bytes(4, 'little') + bytes(16) + b'weights' * 20
def file(path='Model-Q4.gguf', data=DATA):
    return {'type': 'file', 'path': path, 'size': len(data), 'lfs': {'oid': hashlib.sha256(data).hexdigest()}}


@pytest.mark.parametrize('repo', ['../model', 'https://evil/a', 'owner/../model', 'x/y/z', 'x\\y', 'owner/', 'owner/name?x'])
def test_rejects_bad_repositories(repo):
    with pytest.raises(ValueError): validate_repo(repo)


@pytest.mark.parametrize('path', ['../model.gguf', '/model.gguf', 'a/../b.gguf', 'x\\b.gguf', 'x.gguf?x=1', 'model.py', 'a//b.gguf', 'x\x00.gguf'])
def test_rejects_bad_files(path):
    with pytest.raises(ValueError): validate_file(path)


def test_shards_encoders_and_filename_collisions(tmp_path):
    items = [file('sub/Model-00001-of-00002.gguf'), file('sub/Model-00002-of-00002.gguf'), file('Other-00001-of-00003.gguf'), file('mmproj.gguf')]
    models, encoders = group_files(items, 'Team/Repo', tmp_path, tmp_path)
    assert len(models) == len(encoders) == 1
    assert models[0]['parts'] == 2 and models[0]['size'] == len(DATA) * 2
    assert not models[0]['installed']
    assert local_filename('Team/Repo', 'one/Model.gguf') != local_filename('Team/Repo', 'two/Model.gguf')
    assert local_filename('Team/Repo', 'sub/Model-00001-of-00002.gguf').endswith('Model-00001-of-00002.gguf')
    for item in items[:2]: (tmp_path / local_filename('Team/Repo', item['path'])).write_bytes(DATA)
    assert group_files(items, 'Team/Repo', tmp_path, tmp_path)[0][0]['installed']


def test_curated_repository_preserves_legacy_install_and_offers_other_weights(tmp_path):
    repo = 'NeveAI/Neve-Test-GGUF'
    main = 'Neve-Test-Q4.gguf'
    items = [file(main), file('Neve-Test-Q8.gguf'), file('Neve-Test-mmproj.gguf')]
    (tmp_path / main).write_bytes(DATA)
    models, encoders = group_files(items, repo, tmp_path, tmp_path, 'neve-test', catalog_owned={main})
    assert [(m['installed'], m['size']) for m in models] == [(True, len(DATA)), (False, len(DATA))]
    assert models[0]['local_filename'] == main and not encoders[0]['installed']
    assert not group_files(items, 'Another/Repo', tmp_path, tmp_path)[0][0]['installed']


def test_inkling_offers_mainline_layout_and_keeps_remote_filename(tmp_path):
    repo = 'unsloth/Inkling-2-Mini-GGUF'
    root = 'Inkling-2-Mini-UD-Q4_K_XL.gguf'
    path = 'Mainline_Support/' + root + '_file'
    models, encoders = group_files([file(root), file(path), file('mmproj-F16.gguf')], repo, tmp_path, tmp_path)
    assert len(models) == len(encoders) == 1
    assert models[0]['files'][0]['path'] == path
    assert models[0]['local_filename'].endswith(root)
    for invalid_repo, invalid_path in [(repo, 'Mainline_Support/../' + root + '_file'), ('Other/Repo', path)]:
        with pytest.raises(ValueError):
            local_filename(invalid_repo, invalid_path)


def test_metadata_coalescing_cache_and_pagination():
    calls = []
    async def handler(request):
        calls.append(request)
        await asyncio.sleep(.01)
        return httpx.Response(200, json=[{'id': 'Team/Repo', 'downloads': 10}], headers={'link': '<https://huggingface.co/api/models?cursor=next>; rel="next"'})
    catalog = HuggingFaceCatalog(httpx.MockTransport(handler))
    async def run():
        rows = await asyncio.gather(*(catalog.search('model') for _ in range(8)))
        assert all(row['next_cursor'] == 'next' for row in rows)
        assert len(calls) == 1
        assert calls[0].url.params['pipeline_tag'] == 'text-generation'
        assert calls[0].url.params['filter'] == 'gguf'
        await catalog.search('model')
        assert len(calls) == 1
        for index in range(34): await catalog.search(str(index))
        assert len(catalog.cache) == 32
    asyncio.run(run())
    with pytest.raises(ValueError): catalog.cursor('http://127.0.0.1/private?cursor=secret')


@pytest.mark.parametrize('status', [401, 403, 404, 429, 503])
def test_metadata_errors_not_cached(status):
    count = 0
    def handler(request):
        nonlocal count
        count += 1
        return httpx.Response(status, request=request)
    catalog = HuggingFaceCatalog(httpx.MockTransport(handler))
    async def run():
        for _ in range(2):
            with pytest.raises(httpx.HTTPStatusError): await catalog.search()
        assert count == 2 and not catalog.cache and not catalog.inflight
    asyncio.run(run())


def test_repository_search_and_file_pagination():
    calls = []
    def handler(request):
        calls.append(request)
        if request.url.path == '/api/models/Team/Vision':
            return httpx.Response(200, json={'id': 'Team/Vision', 'pipeline_tag': 'image-text-to-text'})
        if request.url.params.get('cursor') == 'next':
            return httpx.Response(200, json=[file('mmproj.gguf'), {'type': 'file', 'path': 'README.md'}])
        return httpx.Response(200, json=[file()], headers={'link': '<https://huggingface.co/api/models/Team/Vision/tree/main?cursor=next>; rel="next"'})
    catalog = HuggingFaceCatalog(httpx.MockTransport(handler))
    async def run():
        assert (await catalog.search('Team/Vision'))['models'][0]['id'] == 'Team/Vision'
        inventory = await catalog.files('Team/Vision')
        assert [item['path'] for item in inventory['files']] == ['Model-Q4.gguf', 'mmproj.gguf']
        assert not inventory['truncated']
        await catalog.files('Team/Vision')
        assert len(calls) == 3
    asyncio.run(run())


def test_metadata_cache_has_a_total_payload_limit():
    catalog = HuggingFaceCatalog()
    async def large(): return {'text': 'x' * (2 * 1024 * 1024)}
    async def run():
        for index in range(3): await catalog.cached(('large', index), large)
        assert sum(catalog.cache_sizes.values()) <= 4 * 1024 * 1024
        assert len(catalog.cache) == 1
    asyncio.run(run())


def fake_runtime(tmp_path):
    models, encoders = tmp_path / 'models', tmp_path / 'mmproj'
    models.mkdir(); encoders.mkdir()
    class Cancelled(Exception): pass
    tasks = {}
    async def no_xet(*args): return False
    def set_task(task_id, **values): tasks.setdefault(task_id, {'task_id': task_id}).update(values)
    rt = SimpleNamespace(MODELS_DIR=models, MMPROJ_DIR=encoders, DSPARK_DIR=tmp_path/'components'/'dspark', tasks=tasks, _MODEL_FILES_LOCK=asyncio.Lock(),
                         _DownloadCancelled=Cancelled, _xet_download_file=no_xet, _set_task=set_task,
                         _raise_if_download_cancelled=lambda task_id: None, NEVE_DOWNLOAD_HEADERS={},
                         _hf_file_size=lambda item: item['size'], _hf_file_sha256=lambda item: item['lfs']['oid'],
                         log=logging.getLogger(__name__))
    rt._find_active_download = lambda: next(((key, row) for key, row in tasks.items() if row['status'] in ('queued', 'downloading')), None)
    rt._get_task = lambda task_id: dict(tasks.get(task_id, {}))
    return rt


def test_routes_auth_metadata_selection_and_existing_file(tmp_path, monkeypatch):
    rt = fake_runtime(tmp_path)
    monkeypatch.setattr(api, 'runtime', lambda: rt)
    catalog = HuggingFaceCatalog(httpx.MockTransport(lambda request: httpx.Response(200, json=[file()])))
    monkeypatch.setattr(api, 'hf_catalog', catalog)
    app = FastAPI(); app.include_router(api.router)
    app.dependency_overrides[api.get_verified_user] = lambda: {'role': 'admin'}
    app.dependency_overrides[api.get_admin_user] = lambda: {'role': 'admin'}
    with TestClient(app) as client:
        response = client.get('/files', params={'repo': 'Team/Repo'})
        assert response.status_code == 200 and response.json()['models'][0]['size'] == len(DATA)
        assert 'files' not in response.json()['models'][0]
        assert client.post('/download', json={'repo': 'Team/Repo', 'filename': '../escape.gguf'}).status_code == 400
        destination = rt.MODELS_DIR / local_filename('Team/Repo', file()['path'])
        destination.write_bytes(b'preserve')
        assert client.post('/download', json={'repo': 'Team/Repo', 'filename': file()['path']}).status_code == 400
        assert destination.read_bytes() == b'preserve'
        def deny(): raise HTTPException(403)
        app.dependency_overrides[api.get_verified_user] = deny
        assert client.get('/files', params={'repo': 'Team/Repo'}).status_code == 403


def test_http_download_checksum_and_atomic_publication(tmp_path, monkeypatch):
    rt = fake_runtime(tmp_path)
    monkeypatch.setattr(api, 'runtime', lambda: rt)
    client = httpx.AsyncClient
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(200, content=DATA)
    monkeypatch.setattr(api.httpx, 'AsyncClient', lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs))
    destination = rt.MODELS_DIR / local_filename('Team/Repo', file()['path'])
    app = SimpleNamespace(state=SimpleNamespace(BASE_MODELS='cached'))
    rt._set_task('task', status='queued')
    asyncio.run(api.run_download('task', 'Team/Repo', [(file(), destination)], app))
    assert rt.tasks['task']['status'] == 'completed'
    assert destination.read_bytes() == DATA and app.state.BASE_MODELS is None
    assert requests[0].url.host == 'huggingface.co'
    assert not list((rt.MODELS_DIR / '.hf-downloads').rglob('*.gguf'))


@pytest.mark.parametrize('invalid', [b'not GGUF' + bytes(16), DATA[:-1]])
def test_invalid_download_never_published_and_can_retry(tmp_path, monkeypatch, invalid):
    rt = fake_runtime(tmp_path); monkeypatch.setattr(api, 'runtime', lambda: rt)
    client = httpx.AsyncClient
    monkeypatch.setattr(api.httpx, 'AsyncClient', lambda **kwargs: client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=invalid)), **kwargs))
    destination = rt.MODELS_DIR / 'Model.gguf'
    rt._set_task('task', status='queued')
    asyncio.run(api.run_download('task', 'Team/Repo', [(file(), destination)], SimpleNamespace(state=SimpleNamespace(BASE_MODELS=None))))
    assert rt.tasks['task']['status'] == 'error' and not destination.exists()
    assert not list((rt.MODELS_DIR / '.hf-downloads').rglob('*.gguf'))


def test_cancel_preserves_other_models(tmp_path, monkeypatch):
    rt = fake_runtime(tmp_path); monkeypatch.setattr(api, 'runtime', lambda: rt)
    keep = rt.MODELS_DIR / 'keep.gguf'; keep.write_bytes(b'keep')
    def cancelled(task_id): raise rt._DownloadCancelled()
    rt._raise_if_download_cancelled = cancelled
    rt._set_task('task', status='queued')
    destination = rt.MODELS_DIR / 'Model.gguf'
    asyncio.run(api.run_download('task', 'Team/Repo', [(file(), destination)], SimpleNamespace(state=SimpleNamespace(BASE_MODELS=None))))
    assert rt.tasks['task']['status'] == 'cancelled' and keep.read_bytes() == b'keep' and not destination.exists()


def test_link_race_never_overwrites_an_existing_model(tmp_path, monkeypatch):
    rt = fake_runtime(tmp_path); monkeypatch.setattr(api, 'runtime', lambda: rt)
    destination = rt.MODELS_DIR / 'Model.gguf'
    async def transfer(*args):
        stage = args[4]; stage.parent.mkdir(parents=True); stage.write_bytes(DATA)
        destination.write_bytes(b'preserve concurrent file')
    monkeypatch.setattr(api, 'transfer', transfer)
    rt._set_task('task', status='queued')
    asyncio.run(api.run_download('task', 'Team/Repo', [(file(), destination)], SimpleNamespace(state=SimpleNamespace(BASE_MODELS=None))))
    assert rt.tasks['task']['status'] == 'error' and destination.read_bytes() == b'preserve concurrent file'


@pytest.mark.parametrize('ignore_range', [False, True])
def test_resume_after_network_failure(tmp_path, monkeypatch, ignore_range):
    rt = fake_runtime(tmp_path); monkeypatch.setattr(api, 'runtime', lambda: rt)
    data = DATA + bytes(2 * 1024 * 1024)
    item = file(data=data)
    client = httpx.AsyncClient
    calls = []
    class Interrupted(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield data[:1024 * 1024]
            raise httpx.ReadError('connection interrupted')
    def handler(request):
        calls.append(request)
        if len(calls) == 1: return httpx.Response(200, stream=Interrupted())
        offset = int(request.headers['range'].split('=')[1].split('-')[0])
        assert offset == 1024 * 1024
        return httpx.Response(200, content=data) if ignore_range else httpx.Response(206, content=data[offset:], headers={'content-range': f'bytes {offset}-{len(data)-1}/{len(data)}'})
    monkeypatch.setattr(api.httpx, 'AsyncClient', lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs))
    destination = rt.MODELS_DIR / 'Model.gguf'
    app = SimpleNamespace(state=SimpleNamespace(BASE_MODELS=None))
    async def run():
        for task in ['first', 'retry']:
            rt._set_task(task, status='queued')
            await api.run_download(task, 'Team/Repo', [(item, destination)], app, identity='same-selection')
    asyncio.run(run())
    assert rt.tasks['first']['status'] == 'error' and rt.tasks['retry']['status'] == 'completed'
    assert destination.read_bytes() == data
    assert not list((rt.MODELS_DIR / '.hf-downloads').rglob('*.part'))


def test_all_parts_validated_before_publication(tmp_path, monkeypatch):
    rt = fake_runtime(tmp_path); monkeypatch.setattr(api, 'runtime', lambda: rt)
    destinations = [rt.MODELS_DIR / f'Model-0000{i}-of-00002.gguf' for i in [1, 2]]
    async def transfer(*args):
        stage, index = args[4:6]
        assert not any(path.exists() for path in destinations)
        stage.parent.mkdir(parents=True, exist_ok=True); stage.write_bytes(DATA)
        if index == 2: raise ValueError('second part invalid')
    monkeypatch.setattr(api, 'transfer', transfer)
    rt._set_task('task', status='queued')
    asyncio.run(api.run_download('task', 'Team/Repo', [(file(path.name), path) for path in destinations], SimpleNamespace(state=SimpleNamespace(BASE_MODELS=None))))
    assert rt.tasks['task']['status'] == 'error' and not any(path.exists() for path in destinations)


def test_xet_publication_uses_original_subdirectory(tmp_path, monkeypatch):
    rt = fake_runtime(tmp_path); monkeypatch.setattr(api, 'runtime', lambda: rt)
    async def xet(task, repo, path, destination, *args):
        assert destination.as_posix().endswith('/sub/Model.gguf')
        destination.write_bytes(DATA)
        return True
    rt._xet_download_file = xet
    destination = rt.MODELS_DIR / local_filename('Team/Repo', 'sub/Model.gguf')
    rt._set_task('task', status='queued')
    asyncio.run(api.run_download('task', 'Team/Repo', [(file('sub/Model.gguf'), destination)], SimpleNamespace(state=SimpleNamespace(BASE_MODELS=None))))
    assert rt.tasks['task']['status'] == 'completed' and destination.read_bytes() == DATA


def test_cancel_during_stalled_transfer_does_not_wait_for_network(tmp_path, monkeypatch):
    rt = fake_runtime(tmp_path); monkeypatch.setattr(api, 'runtime', lambda: rt)
    cancelled = False
    async def stalled(*args):
        nonlocal cancelled
        try: await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled = True
            raise
    rt._raise_if_download_cancelled = lambda task: (_ for _ in ()).throw(rt._DownloadCancelled()) if rt.tasks[task].get('cancel_requested') else None
    monkeypatch.setattr(api, 'transfer', stalled)
    rt._set_task('task', status='queued')
    async def run():
        task = asyncio.create_task(api.run_download('task', 'Team/Repo', [(file(), rt.MODELS_DIR / 'Model.gguf')], SimpleNamespace(state=SimpleNamespace(BASE_MODELS=None))))
        await asyncio.sleep(.05)
        rt.tasks['task']['cancel_requested'] = True
        await asyncio.wait_for(task, timeout=1)
    asyncio.run(run())
    assert cancelled and rt.tasks['task']['status'] == 'cancelled'


def test_pause_keeps_bytes_and_resume_uses_range(tmp_path, monkeypatch):
    rt = fake_runtime(tmp_path); monkeypatch.setattr(api, 'runtime', lambda: rt)
    async def reject_xet(*args):
        pytest.fail('Pauseable downloads must use a contiguous HTTP partial.')
    rt._xet_download_file = reject_xet
    data = DATA + bytes(2 * 1024 * 1024)
    item = file(data=data)
    client = httpx.AsyncClient
    started = asyncio.Event()
    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield data[:1024 * 1024]
            started.set()
            await asyncio.sleep(30)
    def handler(request):
        if request.headers.get('range'):
            assert request.headers['range'] == 'bytes=1048576-'
            return httpx.Response(206, content=data[1048576:], headers={'content-range': f'bytes 1048576-{len(data)-1}/{len(data)}'})
        return httpx.Response(200, stream=Slow())
    monkeypatch.setattr(api.httpx, 'AsyncClient', lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs))
    destination = rt.MODELS_DIR / 'Model.gguf'
    app = SimpleNamespace(state=SimpleNamespace(BASE_MODELS=None))
    async def run():
        rt._set_task('pause', status='queued', resumable_http=True)
        task = asyncio.create_task(api.run_download('pause','Team/Repo',[(item,destination)],app,'selection'))
        await started.wait()
        rt._set_task('pause', pause_requested=True, cancel_requested=True)
        task.cancel()
        await asyncio.wait_for(task, 2)
        assert rt.tasks['pause']['status'] == 'paused' and not destination.exists()
        assert next((rt.MODELS_DIR / '.hf-downloads').rglob('*.part')).stat().st_size == 1048576
        assert rt.tasks['pause']['downloaded'] == 1048576
        assert rt.tasks['pause']['progress'] == 1048576 / len(data)
        rt._set_task('resume', status='queued', resumable_http=True)
        await api.run_download('resume','Team/Repo',[(item,destination)],app,'selection')
        assert rt.tasks['resume']['status'] == 'completed' and destination.read_bytes() == data
    asyncio.run(run())


def test_locked_cleanup_cannot_leave_cancelling_forever(tmp_path, monkeypatch):
    rt = fake_runtime(tmp_path); monkeypatch.setattr(api, 'runtime', lambda: rt)
    async def cancelled(*args):
        stage = args[4]; stage.parent.mkdir(parents=True, exist_ok=True); stage.write_bytes(b'locked')
        raise rt._DownloadCancelled()
    monkeypatch.setattr(api, 'transfer', cancelled)
    original = Path.unlink
    def locked(path, *args, **kwargs):
        if path.suffix == '.gguf': raise PermissionError('WinError 32')
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'unlink', locked)
    rt._set_task('cancel', status='cancelling', cancel_requested=True)
    asyncio.run(api.run_download('cancel','Team/Repo',[(file(),rt.MODELS_DIR/'Model.gguf')], SimpleNamespace(state=SimpleNamespace(BASE_MODELS=None))))
    assert rt.tasks['cancel']['status'] == 'cancelled' and rt.tasks['cancel']['cleanup_pending']
