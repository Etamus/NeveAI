"""Opt-in CUDA expert cache for Engram models whose expert weights stay on the host."""

import os
from pathlib import Path
import re
import subprocess
from functools import lru_cache

import psutil

from neveai.utils.engram import runtime_args
from neveai.utils.local_model_context import AUTO_CONTEXT_CAP


def reserved_mib(n_ctx, projector_bytes):
    # Leave room for non-experts, context/compute buffers and desktop workloads.
    return 6144 + max(0, (n_ctx or 32768) - 8192) // 8 + (projector_bytes + 1048575) // 1048576


def cache_budget(free_mib, n_ctx, projector_bytes=0):
    return min(8192, max(0, (free_mib - reserved_mib(n_ctx, projector_bytes)) // 1024) * 1024)


def _inspect(binary, flag):
    proc = subprocess.run([str(binary), flag], cwd=binary.parent, capture_output=True, text=True,
                          errors='replace', timeout=20, check=True,
                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    return proc.stdout + proc.stderr


@lru_cache(maxsize=4)
def _supported(binary, mtime):
    return '--moe-cache-mib' in _inspect(binary, '--help')


def _cuda_memory(binary):
    if not _supported(binary, binary.stat().st_mtime_ns):
        raise ValueError('Este runtime não suporta cache MoE. Atualize o llama.cpp ou selecione outro modo Engram.')
    return [(int(total), int(free)) for total, free in re.findall(
        r'^\s*CUDA\d+:.*?\((\d+) MiB,\s*(\d+) MiB free\)', _inspect(binary, '--list-devices'), re.M)]


def _estimated_buffers(binary, model, table, layers, ctx, kv_type, offload_experts=True):
    """Estimate device MiB without allocating weights or generating text."""
    fitter = binary.with_name('llama-fit-params' + binary.suffix)
    if not fitter.is_file():
        return None
    try:
        result = subprocess.run(
            [str(fitter), '-m', str(model), '-ngl', str(layers), '-c', str(ctx),
             '-ctk', kv_type, '-ctv', kv_type, '--flash-attn', 'auto',
             *(['--cpu-moe'] if offload_experts else []),
             *runtime_args(table, 'ssd'), '--fit-print', 'on'],
            cwd=fitter.parent, capture_output=True, text=True, errors='replace', timeout=20,
            check=True, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    except (OSError, subprocess.SubprocessError):
        return None
    rows = [line.split() for line in result.stdout.splitlines() if line.strip()]
    device = [row for row in rows if row[0] != 'Host']
    if len(device) != 1 or device[0][0] != 'CUDA0' or len(device[0]) != 4:
        return None
    amounts = device[0][1:]
    if not all(n.isdecimal() and int(n) > 0 for n in amounts):
        return None
    return tuple(map(int, amounts))


def _margin(total, vision, projector, mtp, context, compute):
    margin = max(1536, min(4096, total // 12))
    margin += (vision + (1 << 20) - 1) // (1 << 20) + (512 if projector else 0)
    return margin + (max(1024, context + compute) if mtp else 0)


def _budget(devices, binary, model, table, layers, ctx, projector, kv_type, mtp):
    free = min((free for _, free in devices), default=0)
    vision = projector.stat().st_size if projector else 0
    buffers = (_estimated_buffers(binary, model, table, layers, ctx, kv_type)
               if len(devices) == 1 and ctx > 0 else None)
    if not buffers:
        return cache_budget(max(0, free - (1024 if mtp else 0)), ctx, vision)
    weights, context, compute = buffers
    # The fitter excludes desktop headroom, the vision encoder and the MTP draft context.
    margin = _margin(devices[0][0], vision, projector, mtp, context, compute)
    room = max(0, free - weights - context - compute - margin)
    return min(room, model.stat().st_size >> 20) // 256 * 256


def cached_expert_args(binary: Path, model, table, n_gpu_layers, prioritize_gpu, n_ctx, mmproj_path, kv_type, mtp):
    if prioritize_gpu or n_gpu_layers == 0:
        raise ValueError('O cache MoE requer GPU com offload dos especialistas na CPU. Desative a prioridade de GPU ou selecione outro modo Engram.')
    budget = _budget(_cuda_memory(binary), binary, model, table, n_gpu_layers, n_ctx, mmproj_path, kv_type, mtp)
    if budget < 1024:
        raise ValueError('O cache MoE precisa de uma GPU CUDA com mais VRAM livre. Selecione SSD sem cache ou libere memória.')
    return ['--cpu-moe', '--moe-cache-mib', str(budget)]


def choose_auto_cached_expert_args(binary, model, table, n_gpu_layers, prioritize_gpu, n_ctx, mmproj_path, kv_type, mtp):
    from neveai.utils.engram import header
    if n_gpu_layers == 0 or prioritize_gpu:
        return []
    try:
        meta = header(model)
        if not meta or meta[0] != 'model' or not isinstance(meta[4], int) or meta[4] < 2:
            return []
        devices = _cuda_memory(binary)
        if len(devices) != 1:
            return []
        _, free = devices[0]
        main_size = model.stat().st_size
        host = psutil.virtual_memory()
        projector_bytes = mmproj_path.stat().st_size if mmproj_path else 0
        # Keep a fully GPU-resident model there. Compare against usable, not nominal VRAM.
        # Automatic context planning starts with this cap, then rechecks the fitted size.
        estimate_ctx = n_ctx or AUTO_CONTEXT_CAP
        native = _estimated_buffers(binary, model, table, n_gpu_layers, estimate_ctx, kv_type, False)
        if native:
            headroom = _margin(devices[0][0], projector_bytes, mmproj_path, mtp, native[1], native[2])
            fits = sum(native) + headroom <= free
        else:
            fits = main_size <= max(0, free - reserved_mib(n_ctx, projector_bytes)) * 1024**2
        if fits or host.total < main_size + 4*1024**3 or host.available < max(2*1024**3, main_size // 2):
            return []
        budget = _budget(devices, binary, model, table, n_gpu_layers, estimate_ctx, mmproj_path, kv_type, mtp)
        if budget < 1024:
            return []
        return ['--cpu-moe', '--moe-cache-mib', str(budget)]
    except (ValueError, OSError, subprocess.SubprocessError):
        return []
