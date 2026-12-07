"""Verified two-file PLE models. Only the tensor directory is inspected, never weights."""
import mmap
import os
import re
import struct
from functools import lru_cache
from pathlib import Path
from neveai.utils import hub_storage


def split_names(name):
    match = re.fullmatch(r'(.+)-0000([12])-of-00002\.gguf', name, re.I)
    if not match or Path(name).name != name:
        return None
    return tuple(name[:match.start(2)] + digit + name[match.end(2):] for digit in '12')


def component_dir(models):
    return models.parent / 'components' / 'engram'


def regular(path):
    return path.is_file() and path.resolve() == path.absolute()


@lru_cache(maxsize=128)
def _header(path, size, dev, inode, mtime, ctime):
    # Tokenizer metadata can be large. Bound both the mapped prefix and loop counts.
    with path.open('rb') as f, mmap.mmap(f.fileno(), min(size, 128 << 20), access=mmap.ACCESS_READ) as data:
        pos = 0

        def take(n):
            nonlocal pos
            start = pos
            pos += n
            if pos > len(data):
                raise ValueError('Incomplete GGUF header')
            return start

        def num(fmt):
            return struct.unpack_from('<' + fmt, data, take(struct.calcsize('<' + fmt)))[0]

        def string():
            n = num('Q')
            start = take(n)
            return data[start:start+n].decode('utf8') if n <= 1024 else None

        if data[:4] != b'GGUF':
            return None
        take(4)
        if num('I') not in (2, 3):
            return None
        nt, nkv = num('Q'), num('Q')
        if not 0 < nt <= 65536 or not 0 < nkv <= 4096:
            return None
        scalar = ('B', 'b', 'H', 'h', 'I', 'i', 'f', '?', None, None, 'Q', 'q', 'd')
        fields = {}
        for _ in range(nkv):
            key, kind = string(), num('I')
            if kind == 8:
                value = string()
            elif kind == 9:
                element, count = num('I'), num('Q')
                if count > 2_000_000:
                    return None
                if element == 8:
                    for _ in range(count):
                        take(num('Q'))
                else:
                    take(struct.calcsize('<' + scalar[element]) * count)
                value = count
            else:
                value = num(scalar[kind])
            if key in fields:
                return None
            fields[key] = value
        if fields.get('split.count') != 2:
            return None
        total = fields.get('split.tensors.count')
        arch = fields.get('general.architecture')
        alignment = fields.get('general.alignment', 32)
        if not isinstance(alignment, int) or not 1 <= alignment <= 4096 or alignment & (alignment-1):
            return None
        if fields.get('split.no') == 0 and total == nt + 1 and isinstance(arch, str) and fields.get(f'{arch}.ple.layers'):
            last = 0
            for _ in range(nt):
                name, ndims = string(), num('I')
                if not name or name == 'per_layer_token_embd.weight' or not 1 <= ndims <= 4:
                    return None
                if min(num('Q') for _ in range(ndims)) < 1:
                    return None
                take(4)
                last = max(last, num('Q'))
            if (pos + alignment-1) // alignment * alignment + last < size:
                return ('model', total, fields.get('general.name'), fields.get('general.repo_url'),
                        fields.get(f'{arch}.expert_count', 0))
            return None
        if (nt != 1 or fields.get('split.no') != 1 or not isinstance(total, int) or total < 2
                or string() != 'per_layer_token_embd.weight' or num('I') != 2):
            return None
        columns, rows, kind, offset = num('Q'), num('Q'), num('I'), num('Q')
        # Elements and bytes per GGML block. Unknown formats stay in models/.
        block = {0:(1,4), 1:(1,2), 2:(32,18), 3:(32,20), 6:(32,22), 7:(32,24),
                 8:(32,34), 20:(32,18), 30:(1,2)}.get(kind)
        if block is None:
            try:
                from gguf.constants import GGML_QUANT_SIZES
                block = GGML_QUANT_SIZES.get(kind)
            except ImportError:
                pass
        if not block or not columns or not rows or columns % block[0] or offset:
            return None
        end = (pos + alignment-1) // alignment * alignment + columns // block[0] * rows * block[1]
        if end <= size < end + alignment:
            return ('table', total, kind, (columns, rows))
    return None


def header(path):
    try:
        if not regular(path):
            return None
        s = path.stat()
        return _header(path.absolute(), s.st_size, s.st_dev, s.st_ino, s.st_mtime_ns, s.st_ctime_ns)
    except (OSError, ValueError, IndexError, TypeError, struct.error, OverflowError):
        return None


def pair(main, table):
    second = header(table)
    first = header(main) if second and second[0] == 'table' else None
    return bool(first and first[:2] == ('model', second[1]))


def find_table(main):
    names = split_names(main.name)
    if not names or main.name != names[0]:
        return None
    legacy, owned = main.parent / names[1], component_dir(main.parent) / names[1]
    if legacy.exists() and not (regular(owned) and regular(legacy) and legacy.samefile(owned)):
        return legacy if pair(main, legacy) else None
    return owned if pair(main, owned) else None


def migrate(main):
    """Never replace a file. Only retire the legacy name after checking identity."""
    names = split_names(main.name)
    if not names or main.name != names[0]:
        return
    legacy = main.parent / names[1]
    if not pair(main, legacy):
        return
    dest = component_dir(main.parent) / names[1]
    if dest.parent.resolve() != dest.parent.absolute():
        raise ValueError('Invalid Engram directory')
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(legacy, dest)
    except FileExistsError:
        pass
    if not regular(dest) or not legacy.samefile(dest):
        raise FileExistsError(f'Conflicting Engram preserved: {dest}')
    receipt = hub_storage.origin(legacy)
    owner = hub_storage.origin(dest)
    if owner and owner != receipt:
        raise FileExistsError(f'Conflicting Engram ownership preserved: {dest}')
    if receipt and not owner:
        hub_storage.remember(dest, receipt['repo'], receipt['remote'], receipt['logical'])
    legacy.unlink()


def migrate_inventory(models):
    for first in models.glob('*-00001-of-00002.gguf'):
        try:
            migrate(first)
        except (OSError, ValueError) as exc:
            import logging
            logging.getLogger(__name__).warning('Preserved legacy Engram for %s: %s', first, exc)


def runtime_table(main, mode):
    names = split_names(main.name)
    if names and main.name == names[1] and (header(main) or (None,))[0] == 'table':
        raise ValueError('Selecione o primeiro shard do modelo, nao a tabela Engram.')
    table = find_table(main)
    if not table and mode != 'auto':
        raise ValueError('Este modo requer um modelo com uma tabela Engram verificada.')
    if not table and names and main.name == names[0] and (header(main) or (None,))[0] == 'model' and not main.with_name(names[1]).is_file():
        raise FileNotFoundError(f'Engram ausente ou inválido: {names[1]}')
    return table


def catalog_name(models, repo, basename):
    """Recognize a verified manual install only in its publisher's model repository."""
    names = split_names(basename)
    if not names:
        return None
    first = models / names[0]
    metadata = header(first)
    if metadata and metadata[0] == 'model':
        owner, model = repo.lower().split('/')
        if str(metadata[3]).lower() == f'https://huggingface.co/{owner}' and str(metadata[2]).lower() + '-gguf' == model:
            return basename
    return None


def installed_path(models, name):
    names = split_names(name)
    if names and names[1] == name:
        component = component_dir(models) / name
        if pair(models / names[0], component):
            return component
    return models / name


def publication_plan(models, stages):
    """Classify only after all transfers pass size/checksum validation."""
    sources = {dest: stage for _, dest, stage in stages}
    result = []
    for item, dest, stage in stages:
        names = split_names(dest.name) if dest.parent == models else None
        if names and dest.name == names[1]:
            first = models / names[0]
            if pair(sources.get(first, first), stage):
                dest = component_dir(models) / dest.name
                if dest.parent.resolve() != dest.parent.absolute():
                    raise ValueError('Invalid Engram directory')
        result.append((item, dest, stage))
    return result


def runtime_args(table, mode):
    if table is None:
        return []
    lazy = {'auto': 'auto', 'ssd': 'on', 'ssd-moe': 'on', 'ram': 'off'}[mode]
    return ['--ple', str(table), '--load-mode', 'mmap', '--lazy-mode', lazy, '-ot', 'per_layer_token_embd=CPU']
