"""Resolve local llama.cpp DSpark sidecars without opening weights on a device."""

import hashlib
import json
import logging
import math
import re
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import psutil

from neveai.utils.speculative_decoding import _identity
from neveai.utils import hub_storage

log = logging.getLogger(__name__)
MiB = 1024**2
GiB = 1024**3
_SHARD = re.compile(r"-(\d{5})-of-(\d{5})$", re.I)
_QUANT = re.compile(r"[-.](?:UD-)?(?:[IT]?Q[1-8](?:_(?:[0-9]|K|XXS|XS|S|M|L|XL|NL))*|BF16|F16|F32)$", re.I)
_CATALOG = re.compile(r"^([\w.-]+?)--([\w.-]+?)--(?:[0-9a-f]{8}--)?(.+)$", re.I)


class DSparkUnavailable(ValueError):
    """A forced load must explain why it cannot launch; Auto can stand down."""


def _names(path):
    match = _CATALOG.fullmatch(Path(hub_storage.logical_name(path)).stem)
    repo, stem = (f"{match[1]}/{match[2]}".casefold(), match[3]) if match else (None, path.stem)
    return repo, _QUANT.sub("", _SHARD.sub("", stem)).casefold()


def _draft_target(name):
    if name.startswith("dspark-"):
        return name[7:]
    if name.endswith("-dspark"):
        return name[:-7]
    return None


def _parts(path):
    match = _SHARD.search(path.stem)
    if not match:
        return [path]
    count = int(match[2])
    if int(match[1]) != 1 or not 1 <= count <= 256:
        raise DSparkUnavailable("DSpark: selecione a primeira parte do GGUF.")
    return [path.with_name(f"{path.stem[:match.start()]}-{i:05}-of-{count:05}.gguf")
            for i in range(1, count + 1)]


def _json(path, default):
    if not path.exists():
        return default
    if path.is_symlink() or path.stat().st_size > MiB:
        raise ValueError("invalid local DSpark configuration")
    return json.loads(path.read_text(encoding="utf-8-sig"))


@dataclass(frozen=True)
class Header:
    arch: str
    name: str
    tokenizer: dict
    width: int
    layers: int
    kv_per_token: int
    block: int
    taps: tuple
    markov: frozenset
    split_count: int
    split_no: int


@lru_cache(maxsize=32)
def _header(identity):
    from gguf import GGUFReader

    # GGUFReader mmaps weights but creates temporary Python views for large vocabularies.
    if psutil.virtual_memory().available < 2 * GiB:
        raise DSparkUnavailable("Memória insuficiente para inspecionar o GGUF.")
    reader = GGUFReader(identity[0], "r")

    def field(key, default=None):
        entry = reader.get_field(key)
        return default if entry is None else entry.contents()

    arch = field("general.architecture", "")

    def dimension(key, default=0):
        value = field(f"{arch}.{key}", default)
        return int(max(value, default=0) if isinstance(value, list) else value)

    width, layers = dimension("embedding_length"), dimension("block_count")
    if arch == "inkling2_loop":
        layers += (dimension("loop.count") - 1) * (dimension("loop.end") - dimension("loop.start"))
    heads = dimension("attention.head_count")
    kv_heads = dimension("attention.head_count_kv", heads)
    k = max(dimension("attention.key_length", width // max(heads, 1)), dimension("attention.key_length_swa"))
    v = max(dimension("attention.value_length", k), dimension("attention.value_length_swa"))
    # Hash serialized token IDs/order, merges and tokenizer rules in place. Mask tokens
    # belong to the drafter; they aren't part of the target's generation configuration.
    tokenizer = {}
    for key, entry in reader.fields.items():
        if not key.startswith("tokenizer.ggml.") or key == "tokenizer.ggml.mask_token_id":
            continue
        end = entry.offset + sum(part.nbytes for part in entry.parts)
        tokenizer[key] = hashlib.sha256(memoryview(reader.data)[entry.offset:end]).digest()
    return Header(arch, field("general.name", ""), tokenizer, width, layers,
                  2 * layers * kv_heads * (k + v) if heads and min(k, v) > 0 else 0,
                  dimension("block_size"), tuple(field("dflash.target_layers", [])),
                  frozenset(t.name for t in reader.tensors if t.name in ("markov_w1.weight", "markov_w2.weight")),
                  field("split.count", 1), field("split.no", 0))


@dataclass(frozen=True)
class Pair:
    target: Path
    draft: Path
    arch: str
    weights: int
    kv_per_token: int
    depth: int
    layers: int


def _pair(target, draft, mapped):
    target_parts, draft_parts = _parts(target), _parts(draft)
    if any(p.is_symlink() or not p.is_file() for p in draft_parts + target_parts):
        return None
    d = _header(_identity(draft))
    if d.arch != "dflash":
        return None
    t = _header(_identity(target))
    for parts in (target_parts, draft_parts):
        for index, part in enumerate(parts):
            h = _header(_identity(part))
            if (h.split_count, h.split_no) != (len(parts), index):
                return None
    if (t.arch == "dflash" or d.block < 1 or not d.taps
            or not all(isinstance(i, int) and 0 <= i < t.layers for i in d.taps)
            or t.width <= 0 or t.width != d.width or min(t.kv_per_token, d.kv_per_token) <= 0
            or not {"tokenizer.ggml.model", "tokenizer.ggml.tokens"} <= t.tokenizer.keys()
            or t.tokenizer != d.tokenizer):
        return None
    named_target = _draft_target(d.name.casefold().replace(" ", "-"))
    target_name = t.name.casefold().replace(" ", "-")
    target_repo, variant = _names(target)
    draft_repo, _ = _names(draft)
    cross_repo = target_repo and draft_repo and target_repo != draft_repo
    if ((named_target and named_target != target_name) or
            (not mapped and not named_target and (cross_repo or variant != target_name))):
        return None
    marks = d.markov.union(*(_header(_identity(p)).markov for p in draft_parts[1:]))
    if len(marks) != 2:
        return None
    # DSpark consumes target-layer feature rows in addition to the two KV caches.
    features_per_token = 4 * t.width * len(d.taps)
    return Pair(target, draft, t.arch, sum(p.stat().st_size for p in target_parts + draft_parts),
                t.kv_per_token + d.kv_per_token + features_per_token,
                min(d.block, 2 if t.arch.startswith("inkling2") else 3), t.layers)


def find_pair(target, directory):
    """An exact catalog mapping may name aliases; it cannot override incompatible metadata."""
    missing = "DSpark ausente ou incompatível. Substitua o arquivo ou selecione Dinâmico."
    try:
        mappings = _json(directory / "targets.json", {})
        if not isinstance(mappings, dict):
            raise ValueError("invalid targets.json")
        target_key = target.name if target.name in mappings else hub_storage.logical_name(target)
        mapped = target_key in mappings
        _, variant = _names(target)
        if mapped:
            name = mappings[target_key]
            if not isinstance(name, str) or any(c in name for c in "/\\:\0") or not name.lower().endswith(".gguf"):
                raise ValueError("invalid draft basename")
            candidates = [directory / name]
        else:
            candidates = []
            for path in directory.glob("*.gguf"):
                _, stem = _names(path)
                shard = _SHARD.search(path.stem)
                # A renamed drafter must declare the exact target in GGUF metadata.
                if (not shard or int(shard[1]) == 1) and _draft_target(stem) in (None, variant):
                    candidates.append(path)
        for draft in sorted(candidates, key=lambda p: (_draft_target(_names(p)[1]) is None,
                                                       "q8_0" not in p.stem.lower(), p.name)):
            try:
                if draft.is_symlink() or not draft.is_file():
                    continue
                _, draft_stem = _names(draft)
                if not mapped and _draft_target(draft_stem) is None:
                    declared = _draft_target(_header(_identity(draft)).name.casefold().replace(" ", "-"))
                    if declared != variant:
                        continue
                result = _pair(target, draft, mapped)
                if result:
                    return result
            except (ImportError, OSError, ValueError, IndexError, TypeError, KeyError, OverflowError, AttributeError) as exc:
                log.debug("Cannot inspect DSpark GGUF %s: %s", draft.name, exc)
    except (OSError, ValueError) as exc:
        log.warning("Cannot resolve DSpark mapping: %s", exc)
    raise DSparkUnavailable(missing)


def _probe(binary, arg):
    try:
        result = subprocess.run([str(binary), arg], cwd=binary.parent, capture_output=True, text=True,
                                errors="replace", timeout=10, check=True,
                                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
        return result.stdout + "\n" + result.stderr
    except (OSError, subprocess.SubprocessError):
        return ""


@lru_cache(maxsize=8)
def _runtime(identity):
    binary = Path(identity[0])
    help_text = _probe(binary, "--help")
    if (not re.search(r"(?<![\w-])draft-dspark(?![\w-])", help_text)
            or not all(flag in help_text for flag in ("--spec-type", "--model-draft", "--spec-draft-n-max", "-ngld"))):
        return False, 0
    output = _probe(binary, "--version")
    version = (re.search(r"(?i)\bbuild\s+(\d+)\b", output)
               or re.search(r"(?im)^\s*version:\s*b?(\d+)(?=\s|$)", output))
    build = int(version[1]) if version else 0
    return build not in range(10259, 10269), build


def _proven(pair, directory, build, device, ctx, cache):
    # Optional local A/B medians at the same depth, configuration and device.
    # Never run a benchmark in a load request or infer a speedup from file size.
    try:
        rows = _json(directory / "benchmarks.json", [])
        profile = dict(target=pair.target.name, draft=pair.draft.name, build=build, device=device,
                       n_ctx=ctx, cache_type=cache, depth=pair.depth)
        for row in rows:
            if all(row.get(k) == v for k, v in profile.items()):
                baseline, dspark = float(row["baseline_tps"]), float(row["dspark_tps"])
                return (int(row["runs"]) >= 3 and math.isfinite(dspark) and math.isfinite(baseline)
                        and baseline > 0 and dspark / baseline >= 1.10)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return False
    # Studio's B200 A/B, not a claim about other GPUs or other Inkling variants.
    return (pair.arch in ("inkling2", "inkling2_loop") and _names(pair.target)[1] == "inkling-2-mini"
            and bool(re.search(r"\bB200\b", device, re.I)) and pair.depth == 2
            and _SHARD.sub("", pair.target.stem.upper()).endswith(("-UD-Q4_K_XL", "-UD-IQ1_S")))


def runtime_device(binary, gpu_layers=-1, cpu_runtime=False):
    """Calibration/load identity: (build number, backend id, device description, free bytes)."""
    try:
        supported, build = _runtime(_identity(binary))
    except OSError:
        supported, build = False, 0
    if not supported:
        raise DSparkUnavailable("DSpark indisponível neste llama.cpp. Atualize o runtime ou selecione Dinâmico.")
    cpu = cpu_runtime or gpu_layers == 0
    if cpu:
        return build, "CPU", "CPU", psutil.virtual_memory().available
    devices = re.findall(r"(?im)^\s*([\w-]+):\s*([^\r\n]+?)\s+\(\d+ MiB,\s*(\d+) MiB free\)\s*$",
                         _probe(binary, "--list-devices"))
    if len(devices) != 1:
        raise DSparkUnavailable("DSpark: não foi possível confirmar a memória livre de uma única GPU.")
    backend, device, mib = devices[0]
    return build, backend, device, int(mib) * MiB


def plan_draft(pair, binary, ctx, gpu_layers, cpu_runtime, cache, automatic):
    """Admission, not an allocation guarantee. Never pool free bytes across GPUs."""
    build, backend, device, free = runtime_device(binary, gpu_layers, cpu_runtime)
    cpu = backend == "CPU"
    host = psutil.virtual_memory().available
    if ctx <= 0:
        raise DSparkUnavailable("DSpark: não foi possível dimensionar o contexto. Escolha um contexto fixo menor.")
    # Budget both full weight sets, fp16 KV for every layer, graph/scratch and desktop headroom.
    working = pair.weights + ctx * pair.kv_per_token
    need = working + max(2 * GiB, working // 5)
    if not backend.upper().startswith(("CUDA", "ROCM", "HIP")):
        free = min(free, host)
    if free < need or host < max(2 * GiB, pair.weights // 5):
        raise DSparkUnavailable("DSpark: memória livre insuficiente para o modelo, draft e contexto. Reduza o contexto ou selecione Dinâmico.")
    # Calibration records identify a CUDA device by its runtime description; a
    # Vulkan driver can expose the same description and is not the same benchmark.
    if automatic and (build < 12823 or not backend.startswith("CUDA")
                      or (0 < gpu_layers < pair.layers)
                      or not _proven(pair, pair.draft.parent, build, device, ctx, cache)):
        raise DSparkUnavailable("DSpark: ganho de velocidade não confirmado neste perfil.")
    return ["--model-draft", str(pair.draft), "--spec-type", "draft-dspark",
            "--spec-draft-n-max", str(pair.depth), "-ngld", "0" if cpu else "all"]
