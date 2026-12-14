import ast
import asyncio
import os
import struct
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from neveai.utils import engram, hub_storage
from neveai.utils.hf_model_catalog import HuggingFaceCatalog, group_files, local_filename
from neveai.utils.hf_model_catalog import migrate_download_history
from test_local_model_context import manager_fixture
from test_hf_catalog import api, fake_runtime, file
from test_local_model_management import routes
from test_model_import import import_route, chunks


FIRST, SECOND = engram.split_names('Renamed-00001-of-00002.gguf')


def string(value):
    raw = value.encode()
    return struct.pack('<Q', len(raw)) + raw


def shard(second, tensor=None, total=2):
    fields = {'split.count': struct.pack('<IH', 2, 2), 'split.no': struct.pack('<IH', 2, int(second)),
              'split.tensors.count': struct.pack('<Ii', 5, total)}
    if not second:
        fields.update({key: struct.pack('<I', 8) + string(value) for key, value in (
            ('general.architecture', 'future'), ('general.name', 'Future'),
            ('general.repo_url', 'https://huggingface.co/Team'))})
        fields['future.ple.layers'] = struct.pack('<IIQI', 9, 4, 1, 0)
    data = struct.pack('<4sIQQ', b'GGUF', 3, 1, len(fields))
    for key, value in fields.items():
        data += string(key) + value
    data += string(tensor or ('per_layer_token_embd.weight' if second else 'output.weight'))
    data += struct.pack('<IQQIQ', 2, 32, 2, 8 if second else 0, 0)
    # Two Q8_0 blocks for the table, or 64 float32 values for the main tensor.
    return data + bytes(-len(data) % 32 + (68 if second else 256))


def write_pair(root):
    main, tail = root/FIRST, root/SECOND
    main.write_bytes(shard(False))
    tail.write_bytes(shard(True))
    return main, tail


@pytest.fixture
def catalog_install(tmp_path, monkeypatch):
    rt = fake_runtime(tmp_path)
    entry = {'id': 'neve-fixture', 'name': 'Neve Fixture', 'repo': 'NeveAI/Neve-Fixture-GGUF'}
    rt.NEVE_CATALOG = [entry]
    rt._catalog_repo_short = lambda _: 'neve-fixture'
    rt._catalog_owned_files = lambda _: set()
    rt._apply_catalog_model_defaults = lambda _, filename: defaults.append(filename) or 'created'
    rt._launch_download = lambda _, coro: workers.append(asyncio.create_task(coro))
    defaults, requests, workers = [], [], []
    listing, blobs = [], {}

    def remote(request):
        if request.url.path == '/api/models/' + entry['repo'] + '/tree/main':
            return httpx.Response(200, json=listing)
        prefix = '/' + entry['repo'] + '/resolve/main/'
        assert request.url.path.startswith(prefix)
        name = request.url.path[len(prefix):]
        requests.append(name)
        return httpx.Response(200, content=blobs[name])

    transport = httpx.MockTransport(remote)
    client = httpx.AsyncClient
    monkeypatch.setattr(api.httpx, 'AsyncClient', lambda **kw: client(**{**kw, 'transport': transport}))
    monkeypatch.setattr(api, 'hf_catalog', HuggingFaceCatalog(transport))
    monkeypatch.setattr(api, 'runtime', lambda: rt)

    # Importing llamacpp runs process cleanup and inventory migration on the live project.
    source = Path(api.__file__).with_name('llamacpp.py')
    tree = ast.parse(source.read_text(encoding='utf8'))
    tree.body = [node for node in tree.body if getattr(node, 'name', '') in {'_run_download_task', 'get_neve_catalog'}]
    record = SimpleNamespace(id=FIRST, meta=SimpleNamespace(model_dump=lambda: {
        'managed_by': 'neve_download', 'neve_catalog_id': entry['id'], 'neve_catalog_defaults_version': 2}))
    ns = dict(vars(rt), asyncio=asyncio, httpx=httpx, _catalog_entry=lambda _: entry,
              engram=engram, router=api.APIRouter(), _catalog_model_id=lambda name: name,
              Models=SimpleNamespace(get_models_by_ids=lambda ids: [record] if FIRST in ids else []),
              NEVE_CATALOG_DEFAULTS_VERSION=2)
    exec(compile(tree, str(source), 'exec'), ns)
    app = SimpleNamespace(state=SimpleNamespace(BASE_MODELS='cached'))

    async def install(channel, filename):
        if channel == 'neve':
            await ns['_run_download_task']('curated', entry['id'], app)
            return rt.tasks['curated']['status']
        body = api.HFDownloadRequest(repo=entry['repo'], filename=filename, encoder='mmproj.gguf')
        result = await api.start_download(body, SimpleNamespace(app=app))
        if workers:
            await workers.pop()
        return rt.tasks[result['task_id']]['status']

    return SimpleNamespace(rt=rt, repo=entry['repo'], listing=listing, blobs=blobs, defaults=defaults,
                           requests=requests, install=install, catalog=ns['get_neve_catalog'])


@pytest.mark.parametrize('channel', ['neve', 'hf'])
@pytest.mark.parametrize('layout', ['engram', 'common', 'partial', 'bad_checksum'])
def test_catalog_installs_complete_quantization(catalog_install, channel, layout):
    case = catalog_install
    first, second = engram.split_names('Neve-Fixture-Q4-00001-of-00002.gguf')
    # Fresh models keep the publisher's basename, including in remote subdirectories.
    folder = 'Q4/' if layout == 'engram' else ''
    main, tail = folder + first, folder + second
    blobs = {tail: shard(True, 'blk.1.weight' if layout == 'common' else None),
             'mmproj.gguf': shard(False), main: shard(False)}
    case.blobs.update(blobs)
    case.listing.extend(file(name, data) for name, data in blobs.items())
    case.listing.append(file('Neve-Fixture-Q8-00002-of-00002.gguf'))
    root = case.rt.MODELS_DIR
    # A partially installed, repo-prefixed first shard must keep the same namespace for part 2.
    names = [local_filename(case.repo, path) if layout == 'partial' else Path(path).name for path in (main, tail)]
    encoder = case.rt.MMPROJ_DIR / local_filename(case.repo, 'mmproj.gguf')
    table = engram.component_dir(root) / names[1]
    if layout == 'partial':
        (root / names[0]).write_bytes(blobs[main])
    if layout == 'bad_checksum':
        case.blobs[tail] = blobs[tail][:-1] + b'x'
        assert asyncio.run(case.install(channel, main)) == 'error'
        assert not any(root.glob('*.gguf')) and not table.exists() and not encoder.exists()
        assert not case.defaults
        case.blobs[tail] = blobs[tail]
        case.requests.clear()

    assert asyncio.run(case.install(channel, main)) == 'completed'
    assert set(case.requests) == ({tail, 'mmproj.gguf'} if layout in ('partial', 'bad_checksum') else set(blobs))
    assert (root / names[0]).read_bytes() == blobs[main] and encoder.read_bytes() == blobs['mmproj.gguf']
    assert (table if layout != 'common' else root / names[1]).read_bytes() == blobs[tail]
    assert set(engram.component_dir(root).glob('*.gguf')) == ({table} if layout != 'common' else set())
    assert (root / names[1]).exists() == (layout == 'common')
    assert case.defaults == [names[0]]
    case.requests.clear()
    assert asyncio.run(case.install(channel, main)) == 'completed'
    assert not case.requests and case.defaults == [names[0]]


def test_neve_catalog_rejects_orphan_shard(catalog_install):
    case = catalog_install
    case.listing.append(file(SECOND, shard(True)))
    assert asyncio.run(case.install('neve', FIRST)) == 'error'
    assert not case.requests and not case.defaults


def test_clean_shards_owned_by_exact_remote_paths(catalog_install):
    case = catalog_install
    main, tail = 'one/' + FIRST, 'one/' + SECOND
    for path, data in [(main, shard(False)), (tail, shard(True)), ('mmproj.gguf', shard(False))]:
        case.blobs[path] = data
        case.listing.append(file(path, data))
    assert asyncio.run(case.install('hf', main)) == 'completed'
    rt = case.rt
    assert engram.find_table(rt.MODELS_DIR / FIRST) == engram.component_dir(rt.MODELS_DIR) / SECOND
    for repo, folder in [(case.repo, 'two/'), ('Other/Hosted', 'one/')]:
        items = [file(folder + FIRST, shard(False)), file(folder + SECOND, shard(True))]
        row = group_files(items, repo, rt.MODELS_DIR, rt.MMPROJ_DIR)[0][0]
        assert not row['installed']
        with pytest.raises(FileExistsError):
            api.missing_targets(rt, repo, row, None, None)
    assert hub_storage.model_id(rt.MODELS_DIR / FIRST) == 'local/' + Path(local_filename(case.repo, main)).stem


@pytest.mark.parametrize('conflict', [False, True])
def test_migrate_prefixed_pair_preserves_identity_and_load(tmp_path, conflict):
    rt = fake_runtime(tmp_path)
    root = rt.MODELS_DIR
    repo = 'Team/Hosted'
    task = dict(status='completed', repo_id=repo, filename='Q4/' + FIRST)
    old, tail = [root / local_filename(repo, 'Q4/' + name) for name in (FIRST, SECOND)]
    old.write_bytes(shard(False))
    tail.write_bytes(shard(True))
    engram.migrate(old)
    table = engram.find_table(old)
    stats = [p.stat() for p in (old, table)]
    dest = table.with_name(SECOND)
    if conflict:
        dest.write_bytes(shard(True))  # Same size and contents, independently owned.
    migrate_download_history(root, [task, task])
    if conflict:
        assert old.exists() and table.exists() and not (root / FIRST).exists()
        assert not dest.samefile(table)
        return
    assert not old.exists() and not table.exists()
    assert all(os.path.samestat(s, p.stat()) for s, p in zip(stats, [root / FIRST, dest]))
    manager, _ = manager_fixture(root)
    result = asyncio.run(manager.load_model(old.name, engram_mode='ram'))
    assert result['id'] == 'local/' + old.stem and result['filename'] == FIRST
    assert str(dest) in manager._start_server.call_args.kwargs['placement']


def test_retirement_failure_restores_complete_legacy_group(tmp_path, monkeypatch):
    root = fake_runtime(tmp_path).MODELS_DIR
    repo = 'Team/Hosted'
    old, tail = [root / local_filename(repo, name) for name in (FIRST, SECOND)]
    old.write_bytes(shard(False))
    tail.write_bytes(shard(True))
    unlink = Path.unlink
    def locked(path, *args, **kwargs):
        if path == old:
            raise PermissionError('locked')
        return unlink(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'unlink', locked)
    migrate_download_history(root, [dict(status='completed', repo_id=repo, filename=SECOND)])
    assert old.read_bytes() == shard(False) and tail.read_bytes() == shard(True)
    assert not (root / FIRST).exists() and not (root / SECOND).exists()


def test_restart_after_retiring_only_table(tmp_path):
    root = fake_runtime(tmp_path).MODELS_DIR
    repo = 'Team/Hosted'
    old = root / local_filename(repo, FIRST)
    old.write_bytes(shard(False))
    os.link(old, root / FIRST)
    hub_storage.remember(root / FIRST, repo, FIRST, old.name)
    dest = engram.component_dir(root) / SECOND
    dest.parent.mkdir(parents=True)
    dest.write_bytes(shard(True))
    hub_storage.remember(dest, repo, SECOND, local_filename(repo, SECOND))
    migrate_download_history(root, [dict(status='completed', repo_id=repo, filename=FIRST)])
    assert not old.exists() and engram.find_table(root / FIRST) == dest


def test_preexisting_manual_link_is_not_claimed(tmp_path):
    root = fake_runtime(tmp_path).MODELS_DIR
    repo = 'Team/Hosted'
    name = 'Model.gguf'
    old = root / local_filename(repo, name)
    old.write_bytes(shard(False))
    os.link(old, root / name)
    migrate_download_history(root, [dict(status='completed', repo_id=repo, filename=name)])
    assert old.samefile(root / name) and hub_storage.origin(root / name) is None


def test_active_server_defers_startup_migrations(tmp_path, monkeypatch):
    import psutil
    root = fake_runtime(tmp_path).MODELS_DIR
    repo = 'Team/Hosted'
    old = root / local_filename(repo, FIRST)
    old.write_bytes(shard(False))
    tail = root / local_filename(repo, SECOND)
    tail.write_bytes(shard(True))
    source = Path(api.__file__).with_name('llamacpp.py')
    tree = ast.parse(source.read_text(encoding='utf8'))
    tree.body = [node for node in tree.body if getattr(node, 'name', '') == '_migrate_idle_inventory']
    ns = dict(psutil=psutil, MODELS_DIR=root, engram=engram, migrate_download_history=migrate_download_history,
              _DOWNLOAD_TASKS={'installed': dict(status='completed', repo_id=repo, filename=FIRST)})
    exec(compile(tree, str(source), 'exec'), ns)
    monkeypatch.setattr(psutil, 'process_iter', lambda *_: [SimpleNamespace(info={'name':'llama-server.exe'})])
    ns['_migrate_idle_inventory']()
    assert set(root.iterdir()) == {old, tail} and not engram.component_dir(root).exists()


def test_catalog_does_not_report_a_missing_table_as_installed(catalog_install):
    case = catalog_install
    main, tail = write_pair(case.rt.MODELS_DIR)
    engram.migrate(main)
    assert case.catalog()['models'][0]['installed']
    (engram.component_dir(main.parent) / tail.name).unlink()
    assert not case.catalog()['models'][0]['installed']


def test_migrate_and_repair_preserve_file_identity_and_catalog(tmp_path):
    models = tmp_path/'models'
    models.mkdir()
    main, legacy = write_pair(models)
    stat = legacy.stat()
    engram.migrate(main)
    engram.migrate(main)
    table = engram.find_table(main)
    assert table == engram.component_dir(models)/SECOND
    assert not legacy.exists() and os.path.samestat(stat, table.stat())
    files = [file('quant/'+FIRST, shard(False)), file('quant/'+SECOND, shard(True))]
    assert group_files(files, 'Team/Future-GGUF', models, tmp_path)[0][0]['installed']
    assert not group_files(files, 'Other/Future-GGUF', models, tmp_path)[0][0]['installed']
    os.link(table, legacy)  # Interrupted between linking and retiring the old name.
    engram.migrate(main)
    assert not legacy.exists() and os.path.samestat(stat, table.stat())


@pytest.mark.parametrize('tail', [shard(True, 'output.weight'), shard(True, total=3), shard(True)[:-1], b'GGUF'])
def test_non_engram_or_incomplete_weights_never_relocated(tmp_path, tail):
    root = tmp_path/'models'
    root.mkdir()
    main, legacy = write_pair(root)
    legacy.write_bytes(tail)
    engram.migrate(main)
    assert legacy.read_bytes() == tail and engram.find_table(main) is None
    with pytest.raises(ValueError):
        engram.runtime_table(main, 'ssd')


def test_conflict_preserves_both_files(tmp_path):
    root = tmp_path/'models'
    root.mkdir()
    main, legacy = write_pair(root)
    dest = engram.component_dir(root)/SECOND
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b'preserve independently owned file')
    with pytest.raises(FileExistsError):
        engram.migrate(main)
    assert engram.find_table(main) == legacy and dest.read_bytes().startswith(b'preserve')


def test_missing_component_not_silently_ignored(tmp_path):
    main, table = write_pair(tmp_path)
    table.unlink()
    with pytest.raises(FileNotFoundError, match=SECOND):
        engram.runtime_table(main, 'auto')


@pytest.mark.parametrize('is_engram', [True, False])
def test_download_publishes_correct_pair_and_inventory(tmp_path, monkeypatch, is_engram):
    rt = fake_runtime(tmp_path)
    monkeypatch.setattr(api, 'runtime', lambda: rt)
    blobs = {FIRST: shard(False), SECOND: shard(True, None if is_engram else 'ordinary.weight')}
    repo = 'Team/Hosted'
    async def transfer(rt, task_id, repo, item, stage, index, count):
        stage.parent.mkdir(parents=True, exist_ok=True)
        stage.write_bytes(blobs[item['path']])
    monkeypatch.setattr(api, 'transfer', transfer)
    files = [file(name, data) for name, data in blobs.items()]
    selected = [(item, rt.MODELS_DIR/local_filename(repo, item['path'])) for item in files]
    asyncio.run(api.run_download('test', repo, selected, SimpleNamespace(state=SimpleNamespace())))
    assert rt.tasks['test']['status'] == 'completed'
    assert selected[0][1].is_file() and selected[1][1].is_file() == (not is_engram)
    assert (engram.component_dir(rt.MODELS_DIR)/selected[1][1].name).is_file() == is_engram
    assert group_files(files, repo, rt.MODELS_DIR, rt.MMPROJ_DIR)[0][0]['installed']


def test_delete_removes_only_its_own_component(tmp_path, monkeypatch):
    ns, root, _, _ = routes(tmp_path, monkeypatch)
    main, _ = write_pair(root)
    engram.migrate(main)
    table = engram.find_table(main)
    other = table.with_name('other.gguf')
    os.link(table, other)
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    result = asyncio.run(ns['delete_local_model'](ns['DeleteLocalModelRequest'](filename=FIRST), req))
    assert result['removed_models'] == [FIRST, SECOND]
    assert not main.exists() and not table.exists() and other.read_bytes() == shard(True)


@pytest.mark.parametrize('order', [(FIRST, SECOND), (SECOND, FIRST)])
def test_local_import_in_either_order(tmp_path, order):
    root = tmp_path/'models'
    root.mkdir()
    _, ns, _ = import_route(root)
    async def run():
        for name in order:
            req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()), stream=lambda: chunks(shard(name == SECOND)))
            await ns['import_local_model'](req, name)
    asyncio.run(run())
    assert engram.find_table(root/FIRST) == engram.component_dir(root)/SECOND
    assert not (root/SECOND).exists()


@pytest.mark.parametrize('mode', ['ssd-moe', 'auto'])
def test_expert_cache_retries_before_changing_profile(tmp_path, monkeypatch, mode):
    root = tmp_path/'models'
    root.mkdir()
    main, _ = write_pair(root)
    engram.migrate(main)
    manager, _ = manager_fixture(root)
    hook = 'cached_expert_args' if mode == 'ssd-moe' else 'choose_auto_cached_expert_args'
    monkeypatch.setattr('neveai.utils.engram_moe_cache.' + hook,
                        lambda *args: ['--cpu-moe', '--moe-cache-mib', '11264'])
    manager._start_server.side_effect = [RuntimeError('CUDA out of memory')] * 2 + [None]
    result = asyncio.run(manager.load_model(FIRST, n_ctx=8192, engram_mode=mode))
    calls = manager._start_server.await_args_list
    assert [c.kwargs['placement'][-1] for c in calls] == ['11264', '8448', '1024']
    assert all(c.args[2] == 8192 for c in calls)
    assert result['engram_effective_mode'] == 'ssd-moe'
    manager._start_server.reset_mock()
    manager._start_server.side_effect = RuntimeError('invalid model tensor')
    with pytest.raises(RuntimeError, match='invalid model tensor'):
        asyncio.run(manager.load_model(FIRST, n_ctx=4096, engram_mode=mode))
    assert manager._start_server.await_count == 1


def test_verified_modes_reuse_unload_restore_and_fitter(tmp_path, monkeypatch):
    root = tmp_path/'models'
    root.mkdir()
    main, _ = write_pair(root)
    engram.migrate(main)
    manager, ns = manager_fixture(root)
    calls = []
    def cache(*args):
        assert not manager._loaded, 'VRAM queried while a previously owned model was still resident'
        calls.append(args)
        return ['--cpu-moe', '--moe-cache-mib', '8192']
    monkeypatch.setattr('neveai.utils.engram_moe_cache.cached_expert_args', cache)
    monkeypatch.setattr('neveai.utils.engram_moe_cache.choose_auto_cached_expert_args', cache)
    async def run():
        for mode, lazy in [('ssd', 'on'), ('ram', 'off'), ('ssd-moe', 'on'), ('auto', 'on')]:
            result = await manager.load_model(FIRST, n_ctx=8192, engram_mode=mode)
            args = manager._start_server.call_args.kwargs['placement']
            assert args[:8] == ['--ple', str(engram.find_table(main)), '--load-mode', 'mmap',
                                '--lazy-mode', lazy, '-ot', 'per_layer_token_embd=CPU']
            assert ('--cpu-moe' in args) == (mode in ('ssd-moe', 'auto'))
            assert result['engram_mode'] == mode
            await manager.load_model(FIRST, n_ctx=8192, engram_mode=mode)
        assert len(calls) == 2 and manager._start_server.await_count == 4
        await manager.load_model(FIRST, n_ctx=0, engram_mode='ram')
        args = manager._start_server.call_args.kwargs['placement']
        assert ns['plan_auto_context'].call_args.kwargs['extra_args'] == args
        async def unload(model_id):
            manager._loaded.pop(model_id)
        manager.unload_model = unload
        snapshot = await manager.standby()
        await manager.resume(snapshot)
        assert manager._start_server.call_args.kwargs['placement'] == args
    asyncio.run(run())
