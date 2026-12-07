from neveai.utils.component_storage import prepare_components
from neveai.utils.engram_moe_cache import cache_budget
from neveai.utils.hf_model_catalog import group_files


def test_migrate_projectors_without_overwrite(tmp_path):
    old = tmp_path / 'mmproj'
    old.mkdir()
    (old / 'original.gguf').write_bytes(b'a')
    (old / '.cache').mkdir()
    (old / '.cache' / 'partial').write_bytes(b'x')
    base = prepare_components(tmp_path)
    assert not old.exists()
    assert (base / 'mmproj/original.gguf').read_bytes() == b'a'
    assert (base / 'mmproj/.cache/partial').read_bytes() == b'x'
    assert (base / 'dspark').is_dir() and (base / 'engram').is_dir()
    old.mkdir()
    (old / 'original.gguf').write_bytes(b'b')
    prepare_components(tmp_path)
    assert (old / 'original.gguf').read_bytes() == b'b'
    assert (base / 'mmproj/original.gguf').read_bytes() == b'a'


def test_catalog_resolves_draft_and_projector_in_components(tmp_path):
    base = prepare_components(tmp_path)
    models = tmp_path / 'models'
    rows = [dict(type='file', path=name, size=1) for name in
            ['Qwen3-4B-Q4.gguf', 'dspark-Qwen3-4B-Q4.gguf', 'mmproj.gguf']]
    def inventory():
        return group_files(rows, 'test/Qwen', models, base/'mmproj', dspark_dir=base/'dspark')
    main, enc = inventory()
    draft = next(row for row in main if row.get('component') == 'dspark')
    (base/'dspark'/draft['local_filename']).write_bytes(b'x')
    (base/'mmproj'/enc[0]['local_filename']).write_bytes(b'y')
    main, enc = inventory()
    assert [row['installed'] for row in main] == [True, False]
    assert enc[0]['installed'] and not models.exists()


def test_cache_budget_adapts_to_remaining_memory_and_context():
    assert cache_budget(15400, 8192) == 8192
    assert cache_budget(15400, 32768) < 8192
    assert cache_budget(4000, 8192) == 0
    assert cache_budget(12000, 8192, 2*1024**3) < cache_budget(12000, 8192)


def test_auto_cache_uses_experts_and_available_capacity_not_model_name(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from neveai.utils import engram, engram_moe_cache as cache
    gib = 1024**3
    main = SimpleNamespace(stat=lambda: SimpleNamespace(st_size=15*gib))
    monkeypatch.setattr(engram, 'header', lambda _: ('model', 400, 'another-model', '', 48))
    monkeypatch.setattr(cache, '_cuda_memory', lambda _: [(16384, 15000)])
    monkeypatch.setattr(cache, '_estimated_buffers', lambda *args: None)
    monkeypatch.setattr(cache.psutil, 'virtual_memory', lambda: SimpleNamespace(total=32*gib, available=24*gib))
    def auto():
        return cache.choose_auto_cached_expert_args(None, main, tmp_path, -1, False, 32768, None, 'q8_0', False)
    assert auto() == ['--cpu-moe', '--moe-cache-mib', '5120']
    # Same filename, hardware and file size; only the runtime layout changes.
    def layout(model_weights):
        return lambda *args: (model_weights, 493, 516) if args[-1] is False else (2000, 493, 516)
    monkeypatch.setattr(cache, '_estimated_buffers', layout(11606))
    assert auto() == []
    monkeypatch.setattr(cache, '_estimated_buffers', layout(14665))
    assert auto()[:2] == ['--cpu-moe', '--moe-cache-mib']
    monkeypatch.setattr(cache, '_cuda_memory', lambda _: [(49152, 47000)])
    assert auto() == []
    monkeypatch.setattr(cache, '_cuda_memory', lambda _: [(16384, 15000)])
    monkeypatch.setattr(engram, 'header', lambda _: ('model', 400, 'dense-model', '', 0))
    assert auto() == []


def test_estimated_budget_reserves_buffers_and_keeps_headroom(monkeypatch):
    from types import SimpleNamespace
    from neveai.utils import engram_moe_cache as cache
    def file(size):
        return SimpleNamespace(stat=lambda: SimpleNamespace(st_size=size << 20))
    def buffers(binary, model, table, layers, ctx, kv_type):
        return 2048, ctx // (16 if kv_type == 'f16' else 32), 512
    monkeypatch.setattr(cache, '_estimated_buffers', buffers)
    def budget(free=15360, ctx=8192, kv='q8_0', mtp=False, projector=None):
        return cache._budget([(16384, free)], None, file(24000), None, -1, ctx, projector, kv, mtp)
    assert budget() == 11008
    assert budget(free=13000) < budget()
    assert budget(ctx=32768) < budget()
    assert budget(kv='f16') < budget()
    assert budget(mtp=True) == budget() - 1024
    assert budget(projector=file(1024)) == budget() - 1536
    assert budget(free=1024) == 0
    monkeypatch.setattr(cache, '_estimated_buffers', lambda *args: None)
    assert budget() == 8192


def test_native_estimate_uses_only_device_buffers(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from neveai.utils import engram_moe_cache as cache
    server = tmp_path / 'llama-server.exe'
    (tmp_path / 'llama-fit-params.exe').touch()
    def estimate(stdout, offload_experts=True):
        def run(cmd, **kwargs):
            assert ('--cpu-moe' in cmd) == offload_experts and '--moe-cache-mib' not in cmd
            assert cmd[cmd.index('-ctk') + 1] == 'q8_0'
            return SimpleNamespace(stdout=stdout)
        monkeypatch.setattr(cache.subprocess, 'run', run)
        return cache._estimated_buffers(server, tmp_path/'main', tmp_path/'table', -1, 8192, 'q8_0', offload_experts)
    assert estimate('CUDA0 14000 170 519\nHost 1000 0 22', False) == (14000, 170, 519)
    assert estimate('CUDA0 2300 170 519\nHost 31000 0 22') == (2300, 170, 519)
    assert estimate('CUDA0 2300 170') is None
    assert estimate('CUDA0 2300 170 519\nCUDA1 2300 170 519') is None
