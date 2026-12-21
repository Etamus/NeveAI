"""Bounded Hugging Face metadata cache and safe GGUF download plans."""
import asyncio
import hashlib
import json
import os
import re
import time
from collections import OrderedDict
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, urlsplit

import httpx
from neveai.utils import engram, hub_storage


def validate_repo(repo):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}', repo) or '..' in repo:
        raise ValueError('Repositorio Hugging Face invalido.')
    return repo


def validate_file(path):
    if (not path or len(path) > 500 or any(c in path for c in '\\:?*<>"|#%')
            or any(ord(c) < 32 for c in path) or path.startswith('/')
            or any(part in ('', '.', '..') or part.endswith((' ', '.')) for part in path.split('/'))
            or not path.lower().endswith('.gguf')):
        raise ValueError('Arquivo GGUF invalido.')
    return path


def mainline_filename(repo, path):
    # Unsloth deliberately hides this alternate tensor layout from generic GGUF clients.
    if repo.lower() == 'unsloth/inkling-2-mini-gguf':
        if re.fullmatch(r'Mainline_Support/Inkling-2-Mini-[\w.-]+\.gguf_file', path):
            return validate_file(path[:-5])
        if 'mmproj' not in PurePosixPath(path).name.lower():
            raise ValueError('Este arquivo requer o runtime da Unsloth.')
    return validate_file(path)


def local_filename(repo, path):
    """Legacy namespaced filename, also the durable logical key for Hub models."""
    validate_repo(repo)
    path = mainline_filename(repo, path)
    directory = str(PurePosixPath(path).parent)
    folder = hashlib.sha256(directory.encode()).hexdigest()[:8] + '--' if directory != '.' else ''
    name = f"{repo.replace('/', '--')}--{folder}{PurePosixPath(path).name}"
    # Preserve shard suffixes so llama.cpp can discover the other parts.
    if len(name) > 180:
        name = hashlib.sha256((repo + directory).encode()).hexdigest()[:16] + '--' + PurePosixPath(path).name
    if len(name) > 220:
        raise ValueError('Nome do arquivo muito longo para importacao segura.')
    return name


def display_stem(filename):
    """Decode our Hub download namespace for display only; keep the on-disk model ID."""
    stem = re.sub(r'\.gguf$', '', PurePosixPath(filename).name, flags=re.I)
    short = re.fullmatch(r'[0-9a-f]{16}--(.+)', stem)
    if short:
        return short[1]
    parts = stem.split('--', 2)
    if len(parts) == 3 and parts[2]:
        try:
            validate_repo('/'.join(parts[:2]))
        except ValueError:
            return stem
        return re.sub(r'^[0-9a-f]{8}--(?=.)', '', parts[2])
    return stem


def local_model_display_name(filename: str, saved_name: str | None = None) -> str:
    stem = PurePosixPath(filename).stem
    label = display_stem(filename)
    legacy_title = stem.replace('-', ' ').replace('_', ' ').title()
    if saved_name is None:
        return label if label != stem else legacy_title
    # Only the two old generated defaults are interchangeable with the decoded label.
    if label != stem and saved_name in (stem, legacy_title):
        return label
    return saved_name


def download_filename(repo, path, root, catalog_short=None, *, model=True, present=None):
    name = local_filename(repo, path)
    if model:
        clean = PurePosixPath(mainline_filename(repo, path)).name
        if Path(clean).is_reserved():
            raise ValueError('Nome de arquivo reservado.')
        # Never mix old and new physical names within a partially installed split.
        split = re.fullmatch(r'(.+)-(\d{5})-of-(\d{5})\.gguf', name, re.I)
        if split and 1 <= int(split[3]) <= 64:
            names = [name[:split.start(2)] + f'{i:05d}' + name[split.end(2):]
                     for i in range(1, int(split[3]) + 1)]
        else:
            names = [name]
        if present is None:
            present = _model_names(root)
        if any(os.path.normcase(part) in present for part in names):
            return name
        return clean
    names = engram.split_names(name)
    if names:
        # Both shards must keep the same namespace, even on a partial install.
        if any((root / part).exists() for part in names) or (engram.component_dir(root) / names[1]).exists():
            return name
        manual = engram.catalog_name(root, repo, PurePosixPath(path).name)
        if manual:
            return manual
    # Keep existing Neve installations and their model IDs; isolate arbitrary Hub filenames.
    if catalog_short and '/' not in path and catalog_short in path.lower() and not (root / name).exists():
        return path
    return name


def owns_model(destination, models, repo, path, catalog_owned=()):
    receipt = hub_storage.origin(destination)
    if receipt:
        return (receipt['repo'], receipt['remote']) == (repo, path)
    if destination.name == local_filename(repo, path):
        return True
    if '/' not in path and destination.name in catalog_owned:
        return True
    if '/' not in path and destination.name == path:
        split = re.fullmatch(r'(.+)-\d{5}(-of-\d{5}\.gguf)', path, re.I)
        if split and split[1] + '-00001' + split[2] in catalog_owned:
            return True
    return engram.catalog_name(models, repo, PurePosixPath(path).name) == destination.name


def migrate_download_history(models, tasks):
    """At startup, migrate only complete groups attributable to an exact recorded HF path."""
    import logging
    for task in tasks:
        if task.get('status') != 'completed' or not task.get('repo_id'):
            continue
        repo, remote = task['repo_id'], task.get('filename')
        if not remote:
            # Curated staged downloads also record the original remote directory tree.
            for target in task.get('target_paths', ()):
                parts = Path(target).parts
                if '.hf-downloads' in parts:
                    remote = '/'.join(parts[parts.index('.hf-downloads') + 2:])
                    break
        if not remote:
            continue
        try:
            _migrate_group(models, repo, remote)
        except (OSError, ValueError, KeyError) as exc:
            logging.getLogger(__name__).warning('Preserved legacy download %s/%s: %s', repo, remote, exc)


def _migrate_group(models, repo, remote):
    split = re.fullmatch(r'(.+)-\d{5}-of-(\d{5})\.gguf', remote, re.I)
    if split and not 1 <= int(split[2]) <= 64:
        return
    remotes = ([f'{split[1]}-{i:05d}-of-{split[2]}' + remote[-5:]
                for i in range(1, int(split[2]) + 1)] if split else [remote])
    if not (models / local_filename(repo, remotes[0])).is_file():
        return
    plan = []
    for path in remotes:
        logical = local_filename(repo, path)
        clean = PurePosixPath(mainline_filename(repo, path)).name
        if Path(clean).is_reserved():
            return
        old = engram.installed_path(models, logical)
        dest = old.with_name(clean)
        if not engram.regular(old):
            # A previous pass may have retired this name after publishing all receipts.
            receipts = [hub_storage.origin(root / clean) for root in (models, engram.component_dir(models))]
            if any(r and (r['repo'], r['remote'], r['logical']) == (repo, path, logical) for r in receipts):
                continue
            return
        other = (engram.component_dir(models) if old.parent == models else models)
        if (other / clean).exists() or (other / logical).exists():
            return
        previous = hub_storage.origin(old)
        if previous and (previous['repo'], previous['remote']) != (repo, path):
            return
        if dest.exists() or dest.is_symlink():
            existing = hub_storage.origin(dest)
            if (not existing or not engram.regular(dest) or not old.samefile(dest) or
                    (existing['repo'], existing['remote'], existing['logical']) != (repo, path, logical)):
                raise FileExistsError(dest)
        plan.append((path, old, dest))
    # Keep all original names until every new link and identity receipt exists.
    created = []
    retired = []
    try:
        for path, old, dest in reversed(plan):
            hub_storage.remember(dest, repo, path, old.name, source=old)
            if not dest.exists():
                os.link(old, dest)
                created.append((old, dest))
        for _, old, dest in reversed(plan):
            if not old.samefile(dest):
                raise FileExistsError(dest)
            old.unlink()
            retired.append((old, dest))
    except (OSError, ValueError):
        for old, dest in retired:
            os.link(dest, old)
        for old, dest in created:
            if old.samefile(dest):
                dest.unlink()
        raise


def _model_names(models):
    return {os.path.normcase(p.name) for root in (models, engram.component_dir(models)) for p in root.glob('*.gguf')}


def group_files(files, repo, models_dir, mmproj_dir, catalog_short=None, dspark_dir=None, catalog_owned=()):
    groups, encoders = {}, []
    present = _model_names(models_dir)
    for item in files:
        path = item.get('path', '')
        if item.get('type') != 'file':
            continue
        size = int(item.get('size') or (item.get('lfs') or {}).get('size') or 0)
        encoder = 'mmproj' in PurePosixPath(path).name.lower()
        draft = not encoder and bool(re.search(r'(?:^|[/_.-])dspark(?:[/_.-]|$)', path, re.I))
        root = mmproj_dir if encoder else dspark_dir if draft else models_dir
        if root is None:
            continue
        try:
            name = download_filename(repo, path, root, catalog_short, model=not encoder and not draft, present=present)
        except ValueError:
            continue
        destination = engram.installed_path(models_dir, name) if root == models_dir else root / name
        installed = (destination.is_file() and not destination.is_symlink() and size > 0
                     and destination.stat().st_size == size and (encoder or draft or
                     owns_model(destination, models_dir, repo, path, catalog_owned)))
        row = {'path': path, 'size': size, 'local_filename': name, 'installed': installed, 'files': [item]}
        if draft:
            row['component'] = 'dspark'
        shard = re.fullmatch(r'(.+)-(\d{5})-of-(\d{5})\.gguf', path, re.I)
        if encoder:
            encoders.append(row)
        elif shard:
            key = (shard[1], int(shard[3]))
            groups.setdefault(key, []).append((int(shard[2]), row))
        else:
            groups[(path, 1)] = [(1, row)]
    models = []
    for (_, count), parts in groups.items():
        parts.sort(key=lambda part: part[0])
        if count > 64 or [part[0] for part in parts] != list(range(1, count + 1)):
            continue
        rows = [part[1] for part in parts]
        models.append({**rows[0], 'size': sum(row['size'] for row in rows), 'parts': count,
                       'installed': all(row['installed'] for row in rows), 'files': [row['files'][0] for row in rows]})
    return sorted(models, key=lambda row: row['path'].lower()), sorted(encoders, key=lambda row: row['path'].lower())


class HuggingFaceCatalog:
    def __init__(self, transport=None):
        self.cache = OrderedDict()
        self.inflight = {}
        self.transport = transport
        self.cache_sizes = {}

    async def cached(self, key, loader):
        now = time.monotonic()
        if key in self.cache and now - self.cache[key][0] < 180:
            self.cache.move_to_end(key)
            return self.cache[key][1]
        if key not in self.inflight:
            async def fetch():
                try:
                    result = await loader()
                    size = len(json.dumps(result, ensure_ascii=False).encode())
                    if size <= 4 * 1024 * 1024:
                        self.cache[key] = (time.monotonic(), result)
                        self.cache_sizes[key] = size
                        self.cache.move_to_end(key)
                        while len(self.cache) > 32 or sum(self.cache_sizes.values()) > 4 * 1024 * 1024:
                            evicted, _ = self.cache.popitem(last=False)
                            self.cache_sizes.pop(evicted, None)
                    return result
                finally:
                    self.inflight.pop(key, None)
            self.inflight[key] = asyncio.create_task(fetch())
        return await asyncio.shield(self.inflight[key])

    async def request(self, path, params):
        token = os.environ.get('HF_TOKEN') or os.environ.get('HUGGING_FACE_HUB_TOKEN')
        headers = {'Authorization': f'Bearer {token}'} if token else {}
        async with httpx.AsyncClient(timeout=12, transport=self.transport, headers=headers) as client:
            response = await client.get('https://huggingface.co' + path, params=params)
            response.raise_for_status()
            if len(response.content) > 8 * 1024 * 1024:
                raise ValueError('Metadados do repositorio excedem o limite seguro.')
            return response.json(), response.links.get('next', {}).get('url')

    @staticmethod
    def cursor(url):
        if not url:
            return None
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.netloc != 'huggingface.co':
            raise ValueError('Paginacao externa recusada.')
        return parse_qs(parsed.query).get('cursor', [None])[0]

    async def curated_stats(self):
        async def load():
            rows, _ = await self.request('/api/models', {'author': 'NeveAI', 'limit': '100',
                'expand': ['createdAt', 'downloads', 'private']})
            return {row['id']: {'downloads': row.get('downloads', 0), 'created': row.get('createdAt')}
                    for row in rows if row.get('id') and not row.get('private')}
        return await self.cached(('curated-stats',), load)

    async def search(self, query='', cursor=None, sort='downloads'):
        sort_fields = {'name': 'id', 'recent': 'createdAt', 'downloads': 'downloads'}
        if sort not in sort_fields:
            raise ValueError('Ordenação inválida.')
        if len(query) > 200 or cursor and len(cursor) > 4000:
            raise ValueError('Pesquisa muito longa.')
        async def load():
            if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}', query.strip()) and '..' not in query and not cursor:
                repo = validate_repo(query.strip())
                try:
                    info, _ = await self.request(f'/api/models/{repo}', {})
                    return {'models': [{'id': repo, 'downloads': info.get('downloads', 0), 'likes': info.get('likes', 0), 'gated': bool(info.get('gated'))}], 'next_cursor': None}
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code != 404:
                        raise
            params = {'filter': 'gguf', 'pipeline_tag': 'text-generation', 'sort': sort_fields[sort],
                      'direction': '1' if sort == 'name' else '-1', 'limit': '24'}
            if query.strip():
                params['search'] = query.strip()
            if cursor:
                params['cursor'] = cursor
            data, next_url = await self.request('/api/models', params)
            return {'models': [{'id': validate_repo(row['id']), 'downloads': row.get('downloads', 0),
                                'likes': row.get('likes', 0), 'gated': bool(row.get('gated'))}
                               for row in data if isinstance(row, dict) and not row.get('private')],
                    'next_cursor': self.cursor(next_url)}
        return await self.cached(('search', query.strip(), cursor, sort), load)

    async def files(self, repo):
        validate_repo(repo)
        async def load():
            items, cursor = [], None
            for _ in range(4):
                params = {'recursive': 'true', 'limit': '1000'}
                if cursor:
                    params['cursor'] = cursor
                data, next_url = await self.request(f'/api/models/{repo}/tree/main', params)
                for row in data:
                    if not isinstance(row, dict) or row.get('type') != 'file' or not isinstance(row.get('path'), str):
                        continue
                    try:
                        mainline_filename(repo, row['path'])
                    except ValueError:
                        continue
                    items.append({'type': 'file', 'path': row['path'], 'size': row.get('size', 0),
                                  'lfs': {'oid': (row.get('lfs') or {}).get('oid')}})
                cursor = self.cursor(next_url)
                if not cursor:
                    break
            return {'files': items, 'truncated': bool(cursor)}
        return await self.cached(('files', repo), load)


hf_catalog = HuggingFaceCatalog()
