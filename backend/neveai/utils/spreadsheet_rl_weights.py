"""Pinned private weights. Run this module with 'prepare' (install/repair) or 'verify'."""

import argparse
import hashlib
import os
import tempfile
from functools import lru_cache
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
REPO = "mradermacher/Spreadsheet-RL-4B-GGUF"
REVISION = "378a7bd29a3348517af2112add9e0907aee14861"
FILENAME = "Spreadsheet-RL-4B.Q4_K_M.gguf"
SIZE = 2716069376
SHA256 = "d5b70331fa6f8156e93e2b97e2f6c203bce797cfae741e1adc80d4629c5046de"


def weights_path():
    return Path(os.getenv("DATA_DIR", ROOT / "backend" / "data")) / "cache" / "spreadsheet-rl" / FILENAME


@lru_cache(maxsize=2)
def _verify(path, signature):
    if signature[0] != SIZE:
        raise ValueError("Spreadsheet-RL: tamanho incorreto")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != SHA256:
        raise ValueError("Spreadsheet-RL: SHA-256 incorreto")
    return path


def verified(path=None):
    path = (path or weights_path()).resolve()
    stat = path.stat()
    return _verify(path, (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino))


def prepare():
    target = weights_path().resolve()
    try:
        return verified(target)
    except (FileNotFoundError, ValueError):
        pass
    from huggingface_hub import hf_hub_download

    target.parent.mkdir(parents=True, exist_ok=True)
    # Never publish an incomplete download or replace a file with unverified bytes.
    with tempfile.TemporaryDirectory(dir=target.parent) as stage:
        fetched = hf_hub_download(repo_id=REPO, revision=REVISION, filename=FILENAME, local_dir=stage)
        verified(Path(fetched)).replace(target)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "verify"))
    print(prepare() if parser.parse_args().action == "prepare" else verified())
