import ast
import asyncio
import logging
import re
import sys
from typing import Optional
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from neveai.utils.local_model_files import model_removal_paths, project_storage
from neveai.utils import engram, hub_storage


def test_catalog_profiles_use_shared_logo_including_old_metadata():
    source = Path(__file__).resolve().parents[2] / 'neveai/routers/llamacpp.py'
    tree = ast.parse(source.read_text(encoding='utf8'))
    tree.body = [node for node in tree.body if
                 isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == 'NEVE_CATALOG' for target in node.targets)
                 or isinstance(node, ast.FunctionDef) and node.name in {'_catalog_entry', 'get_catalog_profile_image_url'}]
    ns = {'Optional': Optional}
    exec(compile(tree, str(source), 'exec'), ns)
    assert [model['id'] for model in ns['NEVE_CATALOG']] == [
        'neve-sense', 'neve-strata-s', 'neve-strata-x', 'neve-muse', 'neve-cascade-x'
    ]
    for model in ns['NEVE_CATALOG']:
        assert model['profile_image_url'] == '/static/logo.png'
        assert ns['get_catalog_profile_image_url']({'neve_catalog_id': model['id'], 'profile_image_url': '/static/obsolete.png'}) == '/static/logo.png'
    assert ns['get_catalog_profile_image_url']({'profile_image_url': 'custom.png'}) is None


def routes(tmp_path, monkeypatch, loaded=False, busy=False, fail_kill=False):
    root = tmp_path / 'models'
    root.mkdir()
    mmproj = tmp_path / 'mmproj'
    mmproj.mkdir()
    records = [SimpleNamespace(id='local/Qwen-Q4', base_model_id=None),
               SimpleNamespace(id='alias', base_model_id='local/Qwen-Q4'),
               SimpleNamespace(id='other', base_model_id=None)]
    class Manager:
        _lock = asyncio.Lock()
        _loaded = {'local/Qwen-Q4': SimpleNamespace(unload_requested=False)} if loaded else {}
        async def _kill_server(self, model_id):
            if fail_kill:
                raise RuntimeError('cannot stop model')
    def delete_record(model_id):
        records[:] = [record for record in records if record.id != model_id]
        return True
    monkeypatch.setitem(sys.modules, 'neveai.utils.model_availability', SimpleNamespace(get_model_availability=lambda: {'busy':busy}))
    monkeypatch.setitem(sys.modules, 'neveai.utils.middleware', SimpleNamespace(_MEDIA_GENERATION_LOCK=asyncio.Lock()))
    names = {'DeleteLocalModelRequest', 'delete_local_model', '_catalog_mmproj_paths', '_catalog_repo_short',
             '_path_is_inside', '_unlink_file_inside', '_mmproj_compatible', '_model_base_name'}
    source = Path(__file__).resolve().parents[2] / 'neveai/routers/llamacpp.py'
    tree = ast.parse(source.read_text(encoding='utf8'))
    tree.body = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name in names]
    ns = dict(Path=Path, re=re, unicodedata=unicodedata, asyncio=asyncio, BaseModel=BaseModel, Request=Request, HTTPException=HTTPException,
              router=APIRouter(), MODELS_DIR=root, MMPROJ_DIR=mmproj, model_manager=Manager(),
              model_removal_paths=model_removal_paths, log=logging.getLogger(__name__),
              _find_active_download=lambda:None,
              _MODEL_FILES_LOCK=asyncio.Lock(),
              engram=engram, hub_storage=hub_storage, ENGRAM_DIR=engram.component_dir(root),
              Models=SimpleNamespace(get_all_models=lambda:records[:], delete_model_by_id=delete_record))
    exec(compile(tree,str(source),'exec'), ns)
    return ns, root, mmproj, records


@pytest.mark.parametrize('filename', ['../outside.gguf', '..\\outside.gguf', 'C:outside.gguf', 'file.txt', '', '/outside.gguf'])
def test_rejects_paths_outside_model_folder(tmp_path, filename):
    with pytest.raises(ValueError):
        model_removal_paths(tmp_path, filename)


def test_only_selected_quantization_and_its_shards(tmp_path):
    for name in ['model-Q4-00001-of-00002.gguf', 'model-Q4-00002-of-00002.gguf', 'model-Q8.gguf', 'other.gguf']:
        (tmp_path/name).write_bytes(b'fixture')
    assert [path.name for path in model_removal_paths(tmp_path,'model-Q4-00001-of-00002.gguf')] == ['model-Q4-00001-of-00002.gguf','model-Q4-00002-of-00002.gguf']
    assert [path.name for path in model_removal_paths(tmp_path,'model-Q8.gguf')] == ['model-Q8.gguf']


def test_rejects_symlink(tmp_path):
    outside = tmp_path/'outside.gguf'
    outside.write_bytes(b'keep')
    root=tmp_path/'models'
    root.mkdir()
    try:
        (root/'link.gguf').symlink_to(outside)
    except OSError:
        pytest.skip('symlink privilege unavailable')
    with pytest.raises(ValueError): model_removal_paths(root, 'link.gguf')
    assert outside.read_bytes()==b'keep'


def test_storage_is_for_project_volume(tmp_path):
    value=project_storage(tmp_path)
    assert value['available']
    assert value['total']>0 and value['free']>=0
    assert project_storage(tmp_path/'missing')['available'] is False


def test_active_download_blocks_removal(tmp_path, monkeypatch):
    ns,root,_,_=routes(tmp_path,monkeypatch)
    path=root/'Qwen-Q4.gguf'
    path.write_bytes(b'keep')
    ns['_find_active_download']=lambda:('task',{'status':'downloading'})
    request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(BASE_MODELS='cached')))
    with pytest.raises(HTTPException) as error:
        asyncio.run(ns['delete_local_model'](ns['DeleteLocalModelRequest'](filename=path.name),request))
    assert error.value.status_code==409
    assert path.read_bytes()==b'keep'


@pytest.mark.parametrize('shared', [False, True])
def test_delete_keeps_unrelated_models_and_shared_encoder(tmp_path, monkeypatch, shared):
    ns,root,mmproj,records=routes(tmp_path, monkeypatch, loaded=True)
    (root/'Qwen-Q4.gguf').write_bytes(b'model')
    (root/('Qwen-Q8.gguf' if shared else 'Other-Q8.gguf')).write_bytes(b'other')
    (mmproj/'Qwen-mmproj.gguf').write_bytes(b'encoder')
    (mmproj/'Unknown-mmproj.gguf').write_bytes(b'keep')
    request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(BASE_MODELS='cached')))
    result=asyncio.run(ns['delete_local_model'](ns['DeleteLocalModelRequest'](filename='Qwen-Q4.gguf'),request))
    assert result['removed_models']==['Qwen-Q4.gguf']
    assert not (root/'Qwen-Q4.gguf').exists()
    assert (mmproj/'Qwen-mmproj.gguf').exists() is shared
    assert (mmproj/'Unknown-mmproj.gguf').read_bytes()==b'keep'
    assert len(list(root.iterdir()))==1
    assert [record.id for record in records]==['other']
    assert request.app.state.BASE_MODELS is None
    assert ns['model_manager']._loaded=={}


@pytest.mark.parametrize('busy,fail_kill,status', [(True,False,409),(False,True,500)])
def test_busy_or_failed_unload_does_not_delete_weights(tmp_path, monkeypatch, busy, fail_kill, status):
    ns,root,_,_=routes(tmp_path,monkeypatch,loaded=True,busy=busy,fail_kill=fail_kill)
    path=root/'Qwen-Q4.gguf'
    path.write_bytes(b'keep')
    request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(BASE_MODELS='cached')))
    with pytest.raises(HTTPException) as error:
        asyncio.run(ns['delete_local_model'](ns['DeleteLocalModelRequest'](filename=path.name),request))
    assert error.value.status_code==status
    assert path.read_bytes()==b'keep'
