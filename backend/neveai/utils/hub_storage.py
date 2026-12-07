"""Source receipts for flat GGUF storage. Never infer ownership from size alone."""
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path


def _receipt(path, identity):
    key = hashlib.sha256(json.dumps([os.path.normcase(path.name), identity]).encode()).hexdigest()
    return path.parent / '.hf-origins' / (key + '.json')


def _identity(s):
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns]


def origin(path):
    try:
        s = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(s.st_mode):
        return None
    identity = _identity(s)
    receipt = _receipt(path, identity)
    if not receipt.exists():
        return None
    if receipt.resolve() != receipt.absolute():
        raise ValueError('Invalid Hub receipt path')
    data = json.loads(receipt.read_text(encoding='utf8'))
    if data['file'] == identity:
        return data
    return None


def remember(path, repo, remote, logical, *, source=None):
    identity = _identity((source or path).stat())
    receipt = _receipt(path, identity)
    if receipt.resolve() != receipt.absolute():
        raise ValueError('Invalid Hub receipt path')
    receipt.parent.mkdir(exist_ok=True)
    data = dict(repo=repo, remote=remote, logical=logical, file=identity)
    fd, name = tempfile.mkstemp(dir=receipt.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as tmp:
            json.dump(data, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
        temp.replace(receipt)
    finally:
        temp.unlink(missing_ok=True)


def logical_name(path):
    data = origin(path)
    return data['logical'] if data else path.name


def model_id(path):
    return 'local/' + Path(logical_name(path)).stem
