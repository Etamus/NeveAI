import asyncio
from types import SimpleNamespace

import httpx
import psutil
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from neveai import env
from neveai.internal.db import engine
from neveai.models.models import ModelForm, Models
from neveai.utils.hf_model_catalog import display_stem, local_filename, migrate_download_history


INKLING = 'unsloth--Inkling-2-Mini-GGUF--c9c8ce97--Inkling-2-Mini-UD-IQ4_XS'
LABEL = 'Inkling-2-Mini-UD-IQ4_XS'
ADMIN = SimpleNamespace(id='fixture-user', role='admin')


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    # The router prepares components on import. Redirect BASE_DIR *before* importing it.
    monkeypatch.setattr(env, 'BASE_DIR', tmp_path)
    monkeypatch.setattr(psutil, 'process_iter', lambda *args: ())
    with engine.begin() as db:
        db.exec_driver_sql('CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY, data JSON, '
                           'version INTEGER, created_at DATETIME, updated_at DATETIME)')
    from neveai.routers import llamacpp, models
    from neveai.utils.models import get_all_models

    root = tmp_path / 'models'
    root.mkdir(exist_ok=True)
    monkeypatch.setattr(llamacpp, 'MODELS_DIR', root)
    monkeypatch.setattr(llamacpp, 'model_manager', llamacpp.LocalModelManager())
    app = FastAPI()
    app.state.config = SimpleNamespace(ENABLE_BASE_MODELS_CACHE=True)
    app.state.MODELS, app.state.BASE_MODELS = {}, None
    app.include_router(llamacpp.router, prefix='/llamacpp')
    app.include_router(models.router, prefix='/api/v1/models')
    app.dependency_overrides[models.get_admin_user] = lambda: ADMIN
    app.dependency_overrides[models.get_verified_user] = lambda: ADMIN

    @app.get('/api/models')
    async def listing(request: Request, refresh: bool = False):
        return {'data': await get_all_models(request, refresh=refresh, user=ADMIN)}

    return app, root, llamacpp.model_manager


def record(model_id, name, base=None, meta=None):
    row = Models.insert_new_model(ModelForm(id=model_id, name=name, base_model_id=base,
                                           params={}, meta=meta or {}), ADMIN.id)
    assert row is not None
    return row


def test_download_namespace_round_trip():
    assert local_filename('unsloth/Inkling-2-Mini-GGUF', 'Mainline_Support/' + LABEL + '.gguf_file') == INKLING + '.gguf'
    for repo, path in [('Team/Repo', 'Model.v2--Q4_K.gguf'),
                       ('Team/Repo', 'sub/Model.v2-00002-of-00002.gguf'),
                       ('T' * 80 + '/' + 'R' * 80, 'sub/Model.v2-00001-of-00002.gguf')]:
        assert display_stem(local_filename(repo, path)) == path.split('/')[-1][:-5]
    assert display_stem('Manual.v2-Q4_K.GGUF') == 'Manual.v2-Q4_K'


@pytest.mark.parametrize('migrate', [False, True])
def test_scan_chat_admin_and_editor_keep_names_and_ids(catalog, migrate):
    app, root, _ = catalog
    first = 'team--repo--abcd1234--Split.v2-00001-of-00002'
    second = first.replace('00001', '00002')
    curated = 'team--curated--Official'
    for stem in (INKLING, first, second, curated, 'Manual-v2_Q4'):
        (root / (stem + '.gguf')).write_bytes(b'fixture')
    ids = ['local/' + s for s in (INKLING, first, second, curated, 'Manual-v2_Q4')]
    legacy = INKLING.replace('-', ' ').replace('_', ' ').title()
    record(ids[0], legacy)
    record(ids[1], first)
    record(ids[2], 'My--edited--Q4')
    record(ids[3], curated, meta={'managed_by': 'neve_download', 'neve_catalog_id': 'official'})
    record('local/alias', 'My preset', base=ids[0])
    if migrate:
        migrate_download_history(root, [dict(status='completed', repo_id='unsloth/Inkling-2-Mini-GGUF',
                                             filename='Mainline_Support/' + LABEL + '.gguf_file')])
    expected = dict(zip(ids, (LABEL, 'Split.v2-00001-of-00002', 'My--edited--Q4', curated, 'Manual V2 Q4')))
    with TestClient(app) as client:
        scanned = {m['id']: m for m in client.get('/llamacpp/models').json()['models']}
        assert scanned[ids[0]]['display_name'] == LABEL
        assert scanned[ids[2]]['display_name'] == 'Split.v2-00002-of-00002'
        assert {m['filename'] for m in scanned.values()} == {p.name for p in root.glob('*.gguf')}
        chat = {m['id']: m for m in client.get('/api/models').json()['data']}
        assert {k: m['name'] for k, m in chat.items()} == {**expected, 'local/alias': 'My preset'}
        assert chat[ids[0]]['info']['name'] == LABEL
        assert chat[ids[0]]['llamacpp']['filename'] == (LABEL if migrate else INKLING) + '.gguf'
        assert chat['local/alias']['info']['base_model_id'] == ids[0]
        workspace = {m['id']: m['name'] for m in client.get('/api/v1/models/base').json()}
        assert workspace == {k: expected[k] for k in ids[:4]}
        for k, label in expected.items():
            detail = client.get('/api/v1/models/model', params={'id': k}).json()
            assert (detail['id'], detail['name']) == (k, label)
        assert Models.get_model_by_id(ids[0]).name == legacy  # display reads never rewrite the DB


def test_external_delete_wakes_waiter_without_scanning(catalog, monkeypatch):
    app, root, manager = catalog
    path = root / (INKLING + '.gguf')
    path.write_bytes(b'fixture')
    record('local/' + INKLING, 'Edited name')
    record('alias', 'Preset', base='local/' + INKLING)
    scan = manager.scan_models
    scans = []

    def counted_scan():
        scans.append(True)
        return scan()

    monkeypatch.setattr(manager, 'scan_models', counted_scan)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://fixture') as client:
            endpoint = '/llamacpp/models/revision'
            rev = (await client.get(endpoint)).json()['revision']
            assert len((await client.get('/api/models')).json()['data']) == 2
            wait = asyncio.create_task(client.get(endpoint, params={'since': rev}))
            await asyncio.sleep(0.6)
            assert not wait.done() and len(scans) == 1
            path.unlink()  # external removal; no call to the application's delete endpoint
            assert (await asyncio.wait_for(wait, 3)).json()['revision'] != rev
            assert len(scans) == 1
            assert (await client.get('/api/models', params={'refresh': 'true'})).json()['data'] == []
            assert len(scans) == 2
            assert Models.get_model_by_id('local/' + INKLING).name == 'Edited name'
    asyncio.run(run())


def test_disconnected_waiter_finishes_without_directory_change(catalog, monkeypatch):
    from neveai.routers.llamacpp import models_directory_revision

    _, root, manager = catalog
    monkeypatch.setattr(manager, 'scan_models', lambda: pytest.fail('disconnect must not scan'))
    rev = str(root.stat().st_mtime_ns)

    async def disconnected():
        return {'type': 'http.disconnect'}

    async def run():
        request = Request({'type': 'http'}, receive=disconnected)
        assert await asyncio.wait_for(models_directory_revision(request, rev), 1) == {'revision': rev}
    asyncio.run(run())
