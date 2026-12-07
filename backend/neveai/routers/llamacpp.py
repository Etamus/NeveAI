"""
Local GGUF Model Router — llama-server (llama.cpp) with CUDA/NVIDIA support.

Manages the llama-server.exe subprocess to load/unload GGUF models from the
`models/` directory, exposes them as OpenAI-compatible models, and proxies
chat completions through the llama-server API.
"""

import os
import re
import sys
import time
import json
import base64
import hashlib
import signal
import logging
import asyncio
import mimetypes
import subprocess
import unicodedata
from pathlib import Path
from typing import Literal, Optional

import httpx
import psutil
from fastapi import APIRouter, Request, HTTPException, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from neveai.env import SRC_LOG_LEVELS, GLOBAL_LOG_LEVEL, BASE_DIR, DATA_DIR
from neveai.models.models import ModelForm, Models
from neveai.utils.model_defaults import get_effective_model_params
from neveai.utils.payload import apply_model_params_to_body_openai, apply_system_prompt_to_body
from neveai.utils.gpu_selection import preferred_vulkan_device
from neveai.utils.local_model_files import project_storage, model_removal_paths, import_model_stream
from neveai.utils.auth import get_admin_user
from neveai.utils.voice_priority import primary_gpu_work, prioritise_gpu_work
from neveai.utils.llamacpp_updates import installed_backend, read_installed_runtime
from neveai.utils.local_model_context import (
    AUTO_CONTEXT_CAP, bounded_context, context_memory_margin, is_memory_failure,
    plan_auto_context, runtime_context, require_gpu_device,
)

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS.get("MODELS", GLOBAL_LOG_LEVEL))

router = APIRouter()

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

MODELS_DIR = BASE_DIR / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)
_MODEL_FILES_LOCK = asyncio.Lock()

from neveai.utils.component_storage import prepare_components
from neveai.utils import engram, hub_storage
from neveai.utils.hf_model_catalog import display_stem, local_model_display_name, migrate_download_history

COMPONENTS_DIR = prepare_components(BASE_DIR)
MMPROJ_DIR = COMPONENTS_DIR / "mmproj"
DSPARK_DIR = COMPONENTS_DIR / "dspark"
ENGRAM_DIR = engram.component_dir(MODELS_DIR)

LLAMACPP_LOG_DIR = BASE_DIR / "logs" / "llamacpp"
LLAMACPP_LOG_DIR.mkdir(parents=True, exist_ok=True)
LLAMACPP_HEALTH_POLL_INTERVAL = 0.2
LLAMACPP_CONTEXT_SIZE_ERROR_MESSAGE = (
    "A solicitação excede a quantidade de tokens disponíveis. Aumente e tente novamente."
)


def _normalize_llamacpp_error_message(error_text: str) -> str:
    text = str(error_text or "")
    lower = text.lower()
    if (
        "exceed_context_size_error" in lower
        or "exceeds the available context size" in lower
        or ("n_prompt_tokens" in lower and "n_ctx" in lower)
    ):
        return LLAMACPP_CONTEXT_SIZE_ERROR_MESSAGE
    return text


def _detect_reasoning_control(
    model_filename: str,
    props: Optional[dict] = None,
    runtime_hint: str = "",
) -> str:
    """Classify how the loaded chat template controls reasoning.

    Effort-based templates (notably GPT-OSS/Harmony) must never receive
    enable_thinking=false. Other templates retain the existing toggle behavior
    so Quick mode actually disables thinking.
    """
    filename_hint = str(model_filename or "").lower()
    template = (props or {}).get("chat_template")
    if isinstance(template, str) and all(marker in template for marker in (
        "<|content_thinking|>", "<|message_system|>", "emit_thinking_effort", "reasoning_effort"
    )):
        return "inkling_effort"
    props_text = json.dumps(props or {}, ensure_ascii=False, default=str).lower()
    combined = f"{filename_hint}\n{props_text}\n{str(runtime_hint or '').lower()}"

    harmony_tokens = (
        "<|channel|>" in combined
        and "<|constrain|>" in combined
        and ("<|start|>" in combined or "<|message|>" in combined)
    )
    harmony_format = bool(
        re.search(
            r'"(?:chat_format|chat_template_name|format)"\s*:\s*"[^"]*harmony',
            props_text,
        )
    )
    if re.search(r"gpt[\s._-]*oss|\bneve[\s._-]*sense(?:\d+)?\b", combined) or harmony_tokens or harmony_format:
        return "effort"
    if isinstance(template, str):
        if ("[MODEL_SETTINGS]" in template and "[/MODEL_SETTINGS]" in template
                and re.search(r"""reasoning_effort\s+not\s+in\s*\[\s*['"]none['"]\s*,\s*['"]high['"]\s*\]""", template)):
            return "mistral_effort"
        if ("[gMASK]<sop>" in template and "effective_reasoning_effort" in template
                and re.search(r"""reasoning_effort\s+in\s*\[\s*['"]low['"]\s*,\s*['"]high['"]\s*\]\s+else\s+['"]max['"]""", template)):
            return "glm_effort"
    if isinstance(template, str) and "enable_thinking" in template:
        # Match the template's validation clause, not the model's display name.
        guard = re.search(
            r"{%-?\s*if\s+(?:reasoning_effort\s+is\s+not\s+none\s+and\s+)?"
            r"((?:resolved_)?reasoning_effort)\s+not\s+in\s*\(([^()\n]{1,100})\)\s*-?%}", template,
        )
        if guard:
            levels = set(re.findall(r"""['"](\w+)['"]""", guard[2]))
            if guard[1] == "reasoning_effort" and levels == {"off", "low", "high", "xhigh"}:
                return "qwen4_effort"
            if (guard[1] == "resolved_reasoning_effort" and levels == {"low", "medium", "xhigh"}
                    and re.search(r"\bset\s+resolved_reasoning_effort\s*=\s*reasoning_effort\s*\|", template)):
                return "bonsai_effort"
    if "enable_thinking" in combined:
        return "toggle"
    if "thinking_budget" in combined or "reasoning_budget" in combined:
        return "budget"
    return "unknown"


def _resolve_reasoning_settings(
    control: str,
    mode: str,
    extended: Optional[bool],
    unlimited: bool = False,
    maximum: bool = False,
) -> tuple[bool, Optional[int], Optional[str]]:
    """Return no_think, token budget and effort for a semantic UI state."""
    quick = mode == "quick"
    budget = None
    if not quick:
        if maximum:
            budget = 131072
        elif unlimited:  # Historical request flag for Extra High.
            budget = 32768
        elif extended is not None:
            budget = 8192 if extended else 2048
    if control == "inkling_effort":
        return quick, budget, ("none" if quick else "max" if unlimited or maximum else "high" if extended else "medium")

    if control == "mistral_effort":
        return quick, budget, "none" if quick else "high"
    if control == "glm_effort":
        # Its generation prompt always opens <think>; bound the fastest supported effort.
        if quick:
            return False, 1024, "low"
        return False, budget, ("max" if unlimited or maximum else "high" if extended else "low" if extended is not None else None)

    if control in {"qwen4_effort", "bonsai_effort"}:
        if quick:
            return True, None, None
        if unlimited or maximum:
            return False, budget, "xhigh"
        if extended:
            return False, budget, "high" if control == "qwen4_effort" else "medium"
        return False, budget, "low" if extended is not None else None

    if control == "effort":
        effort = "low" if quick else "high" if extended or unlimited or maximum else "medium"
        return False, 1024 if quick else budget, effort

    if quick and control == "budget":
        return False, 1024, None
    if quick:
        return True, None, None
    return False, budget, None

# ---------------------------------------------------------------------------
# mmproj compatibility helpers
# ---------------------------------------------------------------------------

def _model_base_name(filename: str) -> str:
    """Extract a comparable base name from a .gguf (model or mmproj) filename."""
    name = unicodedata.normalize("NFKD", Path(filename).stem.lower())
    name = "".join(ch for ch in name if not unicodedata.combining(ch))
    # Remove "mmproj" suffixes like "-mmproj-f16" or " mmproj model".
    name = re.sub(r'(^|[\s._-]+)mmproj([\s._-].*)?$', '', name)
    # Remove "mmproj" prefix.
    name = re.sub(r'^mmproj[\s._-]*', '', name)
    # Remove trailing "model" and common quantization / precision suffixes.
    name = re.sub(r'[\s._-]+model$', '', name)
    name = re.sub(r'[\s._-]+(?:u?d?q\d[\w.-]*|q\d[\w.-]*|f\d+|bf\d+|fp\d+)$', '', name)
    # Ignore separators and punctuation so "Qwen3.5", "Qwen3_5", and "Qwen3-5" match.
    return re.sub(r'[^a-z0-9]+', '', name)


def _mmproj_compatible(model_filename: str, mmproj_filename: str) -> bool:
    """Heuristic: check if an mmproj file is compatible with a model.

    Compatibility is determined by comparing the stripped base names:
    one must begin with the other (case-insensitive).
    If either base name is empty (can't determine), we reject it.
    """
    model_base = _model_base_name(model_filename)
    mmproj_base = _model_base_name(mmproj_filename)
    if not model_base or not mmproj_base:
        return False
    # Allow if one is a prefix of the other
    return model_base.startswith(mmproj_base) or mmproj_base.startswith(model_base)


# llama-server binary location
LLAMACPP_SERVER_DIR = BASE_DIR / "llamacpp-server" / "bin"
if sys.platform == "win32":
    LLAMACPP_SERVER_BIN = LLAMACPP_SERVER_DIR / "llama-server.exe"
else:
    LLAMACPP_SERVER_BIN = LLAMACPP_SERVER_DIR / "llama-server"


def is_cpu_only_runtime() -> bool:
    info = read_installed_runtime(LLAMACPP_SERVER_DIR.parent / "version.txt")
    return installed_backend(info) == "cpu"

# Port for the llama-server subprocess
LLAMACPP_BASE_PORT = 8281
LLAMACPP_HOST = "127.0.0.1"


def _kill_orphan_llama_servers():
    """Clean up dead sessions without terminating another live backend's models."""
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "ppid", "name", "cmdline"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if "llama-server" in name or "llama_server" in name:
                    command = " ".join(proc.info.get("cmdline") or []).replace("\\", "/").lower()
                    own_directory = str(LLAMACPP_SERVER_DIR).replace("\\", "/").lower()
                    parent_id = proc.info.get("ppid")
                    if own_directory not in command or (parent_id and psutil.pid_exists(parent_id)):
                        continue
                    log.info(f"Killing orphan llama-server PID={proc.pid}")
                    proc.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    except ImportError:
        log.debug("Skipping orphan cleanup: process ownership cannot be verified without psutil.")


_kill_orphan_llama_servers()

# HTTP client per model (keyed by port)
_http_clients: dict[int, "httpx.AsyncClient"] = {}


def _get_http_client(port: int) -> "httpx.AsyncClient":
    """Get or create an HTTP client for the given port."""
    global _http_clients
    if port not in _http_clients or _http_clients[port].is_closed:
        base_url = f"http://{LLAMACPP_HOST}:{port}"
        _http_clients[port] = httpx.AsyncClient(
            base_url=base_url,
            timeout=httpx.Timeout(300.0, connect=10.0),
        )
    return _http_clients[port]


def _strip_image_content(messages: list[dict]) -> list[dict]:
    """Remove image_url parts from multipart content messages.

    When a model has no mmproj (no vision capability), llama-server returns
    a 500 error if the request contains image_url content parts.  This helper
    converts multipart content back to a plain text string, stripping any
    image_url entries and similar non-text parts.
    """
    cleaned = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            text_parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            cleaned.append({**msg, "content": "\n".join(text_parts).strip() or ""})
        else:
            cleaned.append(msg)
    return cleaned


def _messages_have_images(messages: list[dict]) -> bool:
    """Return True when any message includes image_url multipart content."""
    for msg in messages or []:
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    return True
    return False


def _resolve_image_url(url: str) -> Optional[str]:
    """Resolve an image URL to a valid data URI for llama-server.

    If the URL is already a data URI, return as-is.
    If it's a file ID (not a URL), try to resolve it from storage.
    If it's an HTTP URL, download and convert.
    Returns None on failure.
    """
    if not url:
        return None

    # Already a valid data URI
    if url.startswith("data:image/"):
        return url

    # HTTP/HTTPS URL — download and convert
    if url.startswith("http://") or url.startswith("https://"):
        try:
            import requests as req_lib
            resp = req_lib.get(url, timeout=30)
            resp.raise_for_status()
            encoded = base64.b64encode(resp.content).decode("utf-8")
            ct = resp.headers.get("Content-Type", "image/png")
            return f"data:{ct};base64,{encoded}"
        except Exception as e:
            log.warning(f"_resolve_image_url: failed to download {url[:100]}: {e}")
            return None

    # Assume it's a file ID — try to resolve from Neve storage
    try:
        from neveai.models.files import Files
        from neveai.storage.provider import Storage

        file = Files.get_file_by_id(url)
        if not file:
            log.warning(f"_resolve_image_url: file not found for ID '{url[:60]}'")
            return None

        file_path = Storage.get_file(file.path)
        file_path = Path(file_path)
        if not file_path.is_file():
            log.warning(f"_resolve_image_url: file path does not exist: {file_path}")
            return None

        with open(file_path, "rb") as f:
            encoded = base64.b64encode(f.read()).decode("utf-8")
        ct, _ = mimetypes.guess_type(file_path.name)
        if not ct:
            ct = "image/png"
        return f"data:{ct};base64,{encoded}"

    except Exception as e:
        log.warning(f"_resolve_image_url: failed to resolve file ID '{url[:60]}': {e}")
        return None


def _prepare_vision_messages(messages: list[dict]) -> list[dict]:
    """Validate and fix image_url content parts for llama-server.

    Ensures all image_url parts have valid data URIs.  Parts with invalid
    or unresolvable URLs are dropped with a warning.  If middleware already
    converted everything, this is a cheap no-op validation pass.
    """
    prepared = []
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            prepared.append(msg)
            continue

        new_parts = []
        for part in content:
            if not isinstance(part, dict):
                new_parts.append(part)
                continue

            if part.get("type") == "image_url":
                url = (part.get("image_url") or {}).get("url")
                if not url or url == "None":
                    log.warning("_prepare_vision_messages: skipping image_url with no URL")
                    continue

                if not url.startswith("data:image/"):
                    log.info(f"_prepare_vision_messages: resolving non-data-URI image: {url[:80]}...")
                    resolved = _resolve_image_url(url)
                    if not resolved:
                        log.warning(f"_prepare_vision_messages: dropping unresolvable image_url: {url[:80]}")
                        continue
                    new_parts.append({
                        "type": "image_url",
                        "image_url": {"url": resolved},
                    })
                else:
                    new_parts.append(part)
            else:
                new_parts.append(part)

        # If all image parts were dropped, convert back to plain text
        has_images = any(
            isinstance(p, dict) and p.get("type") == "image_url"
            for p in new_parts
        )
        if not has_images:
            text_parts = [
                p.get("text", "")
                for p in new_parts
                if isinstance(p, dict) and p.get("type") == "text"
            ]
            prepared.append({**msg, "content": "\n".join(text_parts).strip() or ""})
        else:
            prepared.append({**msg, "content": new_parts})

    return prepared


# ---------------------------------------------------------------------------
# Model Manager — manages llama-server subprocess
# ---------------------------------------------------------------------------

class _LoadedModelInfo:
    """Tracks information about the currently loaded model."""
    __slots__ = (
        "model_id",
        "filename",
        "loaded_at",
        "n_gpu_layers",
        "requested_gpu_layers",
        "engram_mode",
        "engram_effective_mode",
        "n_ctx",
        "context_auto",
        "file_size",
        "mmproj_filename",
        "cache_type",
        "speculative_decoding",
        "token_prediction",
        "speculative_method",
        "reasoning_control",
        "unload_requested",
        "prioritize_gpu",
        "chat_profile",
        "chat_slots",
    )

    def __init__(self, model_id: str, filename: str, n_gpu_layers: int, n_ctx: int, file_size: int, mmproj_filename: Optional[str] = None, cache_type: str = "f16", speculative_decoding: str = "off", token_prediction: str = "off", prioritize_gpu: bool = False):
        self.model_id = model_id
        self.filename = filename
        self.loaded_at = int(time.time())
        self.engram_mode = None
        self.engram_effective_mode = None
        self.n_gpu_layers = n_gpu_layers
        self.requested_gpu_layers = n_gpu_layers
        self.n_ctx = n_ctx
        self.context_auto = False
        self.file_size = file_size
        self.mmproj_filename = mmproj_filename
        self.cache_type = cache_type
        self.reasoning_control = None
        self.chat_profile = None
        self.chat_slots = 1
        self.unload_requested = False
        self.prioritize_gpu = prioritize_gpu
        self.token_prediction = _normalize_token_prediction(token_prediction)
        if self.token_prediction != "off":
            speculative_decoding = "off"
        self.speculative_decoding = _normalize_speculative_decoding(speculative_decoding)
        self.speculative_method = "mtp" if self.token_prediction == "on" else "ngram" if self.speculative_decoding == "high" else "off"

    def load_result(self) -> dict:
        return {
            "id": self.model_id,
            "filename": self.filename,
            "status": "loaded",
            "engram_mode": self.engram_mode,
            "engram_effective_mode": self.engram_effective_mode,
            "n_gpu_layers": self.n_gpu_layers,
            "n_ctx": self.n_ctx,
            "context_auto": self.context_auto,
            "mmproj_filename": self.mmproj_filename,
            "cache_type": self.cache_type,
            "speculative_decoding": self.speculative_decoding,
            "token_prediction": self.token_prediction,
            "speculative_method": self.speculative_method,
            "prioritize_gpu": self.prioritize_gpu,
        }


def _normalize_speculative_decoding(value: Optional[str]) -> str:
    value = str(value or "default").strip().lower()
    if value == "default":
        return "off"
    if value == "low":
        return "high"
    if value in {"high", "off", "dspark"}:
        return value
    return "off"


def _speculative_decoding_args(mode: str) -> list[str]:
    mode = _normalize_speculative_decoding(mode)
    if mode == "high":
        return [
            "--spec-type", "ngram-mod",
            "--spec-ngram-mod-n-match", "16",
            "--spec-ngram-mod-n-min", "8",
            "--spec-ngram-mod-n-max", "32",
        ]
    return []


def _normalize_token_prediction(value: Optional[str]) -> str:
    value = str(value or "off").strip().lower()
    if value == "auto":
        return "auto"
    if value in {"on", "stable", "aggressive"}:
        return "on"
    return "off"


def _token_prediction_args(mode: str) -> list[str]:
    mode = _normalize_token_prediction(mode)
    if mode == "on":
        return [
            "--spec-type", "draft-mtp",
            "--spec-draft-n-max", "4",
        ]
    return []


MTP_UNSUPPORTED_MESSAGE = (
    "Este modelo não tem suporte a MTP. Defina outra decodificação e tente novamente."
)


def _is_mtp_unsupported_log(log_tail: str) -> bool:
    lower = (log_tail or "").lower()
    mtp_markers = (
        "failed to measure mtp context memory",
        "creating mtp draft context",
        "context type mtp",
        "draft-mtp",
    )
    return any(marker in lower for marker in mtp_markers)


class LocalModelManager:
    """Manages multiple llama-server subprocesses (one per loaded model)."""

    def __init__(self):
        # model_id -> _LoadedModelInfo
        self._loaded: dict[str, _LoadedModelInfo] = {}
        # model_id -> subprocess.Popen
        self._processes: dict[str, subprocess.Popen] = {}
        # model_id -> port
        self._ports: dict[str, int] = {}
        # model_id -> llama-server log path
        self._log_paths: dict[str, Path] = {}
        self._lock = asyncio.Lock()

    def _get_log_path(self, model_id: str) -> Path:
        safe_model_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", model_id).strip("_")
        return LLAMACPP_LOG_DIR / f"{safe_model_id or 'llama-server'}.log"

    def _read_log_tail(self, model_id: str, max_chars: int = 2000) -> str:
        log_path = self._log_paths.get(model_id)
        if not log_path or not log_path.exists():
            return ""

        try:
            with log_path.open("rb") as log_file:
                log_file.seek(0, os.SEEK_END)
                size = log_file.tell()
                log_file.seek(max(0, size - max_chars * 4))
                return log_file.read().decode("utf-8", errors="replace")[-max_chars:]
        except Exception:
            return ""

    def _read_log_probe(self, model_id: str, max_bytes: int = 262144) -> str:
        """Read startup metadata used to identify renamed model architectures."""
        log_path = self._log_paths.get(model_id)
        if not log_path or not log_path.exists():
            return ""

        try:
            with log_path.open("rb") as log_file:
                return log_file.read(max_bytes).decode("utf-8", errors="replace")
        except Exception:
            return ""

    # -- scanning --------------------------------------------------------

    def _next_free_port(self) -> int:
        """Find the next available port starting from LLAMACPP_BASE_PORT."""
        import socket
        used = set(self._ports.values())
        port = LLAMACPP_BASE_PORT
        while True:
            if port not in used:
                # Also verify the port is not in use by any external process
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    try:
                        s.bind((LLAMACPP_HOST, port))
                        return port  # Successfully bound = port is free
                    except OSError:
                        pass  # Port in use, try next
            port += 1

    def scan_models(self) -> list[dict]:
        """Return list of .gguf files found in MODELS_DIR."""
        # Clean up stale entries first so scan reflects accurate state
        self._cleanup_stale()

        results = []
        if not MODELS_DIR.exists():
            return results

        for f in sorted(MODELS_DIR.iterdir()):
            if f.suffix.lower() == ".gguf" and f.is_file():
                model_id = hub_storage.model_id(f)
                try:
                    file_size = f.stat().st_size
                except FileNotFoundError:
                    continue
                split = engram.split_names(f.name)
                if split and f.name == split[1] and (engram.header(f) or (None,))[0] == 'table':
                    continue
                table = engram.find_table(f)
                if table:
                    file_size += table.stat().st_size
                info = self._loaded.get(model_id)
                is_loaded = info is not None and not info.unload_requested and self._is_process_alive(model_id)
                results.append({
                    "id": model_id,
                    "filename": f.name,
                    "display_name": display_stem(f.name),
                    "file_size": file_size,
                    "has_engram": table is not None,
                    "engram_filename": table.name if table else None,
                    "engram_mode": info.engram_mode if is_loaded else None,
                    "engram_effective_mode": info.engram_effective_mode if is_loaded else None,
                    "file_size_human": _human_size(file_size),
                    "is_loaded": is_loaded,
                    "loaded_at": info.loaded_at if is_loaded else None,
                    "n_gpu_layers": info.n_gpu_layers if is_loaded else None,
                    "n_ctx": info.n_ctx if is_loaded else None,
                    "context_auto": info.context_auto if is_loaded else False,
                    "mmproj_filename": info.mmproj_filename if is_loaded else None,
                    "cache_type": info.cache_type if is_loaded else None,
                    "speculative_decoding": info.speculative_decoding if is_loaded else None,
                    "token_prediction": info.token_prediction if is_loaded else None,
                    "speculative_method": info.speculative_method if is_loaded else None,
                    "prioritize_gpu": info.prioritize_gpu if is_loaded else False,
                    "process_rss_bytes": self._get_process_rss(model_id) if is_loaded else None,
                })
        return results

    def _get_process_rss(self, model_id: str) -> Optional[int]:
        """Measure resident RAM of the owned server, never infer it from GGUF size."""
        proc = self._processes.get(model_id)
        if proc is None or proc.poll() is not None:
            return None
        try:
            return psutil.Process(proc.pid).memory_info().rss
        except (psutil.Error, OSError) as exc:
            log.debug("Unable to measure RSS for %s: %s", model_id, exc)
            return None

    def scan_mmproj_files(self) -> list[str]:
        """Return list of .gguf files found in MMPROJ_DIR (vision encoder files)."""
        results = []
        if not MMPROJ_DIR.exists():
            return results
        for f in sorted(MMPROJ_DIR.iterdir()):
            # Accept .gguf files inside mmproj/ folder
            if f.suffix.lower() in (".gguf", ".mmproj") and f.is_file():
                results.append(f.name)
        return results

    def get_loaded_models(self) -> list[dict]:
        """Return models that are currently loaded in memory."""
        return [m for m in self.scan_models() if m["is_loaded"]]

    async def get_reasoning_control(self, model_id: str) -> str:
        """Resolve and cache the reasoning controls exposed by llama-server."""
        info = self._loaded.get(model_id)
        if not info:
            return "unknown"
        if info.reasoning_control is not None:
            return info.reasoning_control

        props = None
        port = self._ports.get(model_id)
        if port is not None:
            try:
                response = await _get_http_client(port).get("/props", timeout=5.0)
                if response.status_code == 200:
                    props = response.json()
                    slots = props.get("total_slots")
                    if type(slots) is int and slots > 0:
                        info.chat_slots = slots
            except Exception as exc:
                log.debug("Unable to inspect reasoning properties for %s: %s", model_id, exc)

        info.reasoning_control = _detect_reasoning_control(
            info.filename,
            props,
            self._read_log_probe(model_id),
        )
        log.info(
            "Reasoning control detected for %s: %s",
            model_id,
            info.reasoning_control,
        )
        return info.reasoning_control

    def auto_detect_mmproj(self, model_filename: str) -> Optional[str]:
        """Auto-detect a compatible mmproj file for the given model."""
        model_base = _model_base_name(hub_storage.logical_name(MODELS_DIR / model_filename))
        best_match = None
        best_score = 0

        for mmproj_file in self.scan_mmproj_files():
            mmproj_base = _model_base_name(mmproj_file)
            if not model_base or not mmproj_base:
                continue
            if model_base.startswith(mmproj_base) or mmproj_base.startswith(model_base):
                score = min(len(model_base), len(mmproj_base))
                if score > best_score:
                    best_match = mmproj_file
                    best_score = score

        if best_match:
            log.info(f"Auto-detected compatible mmproj: {best_match} for model {model_filename}")
        return best_match

    def _is_process_alive(self, model_id: str) -> bool:
        proc = self._processes.get(model_id)
        return proc is not None and proc.poll() is None

    def _cleanup_stale(self):
        """Remove entries from _loaded/_processes/_ports where the process is no longer alive.

        This prevents state desynchronization where the manager thinks a model is loaded
        but the underlying llama-server process has died or was killed externally.
        """
        stale_ids = []
        for model_id in list(self._loaded.keys()):
            if not self._is_process_alive(model_id):
                stale_ids.append(model_id)

        for model_id in stale_ids:
            log.warning(f"_cleanup_stale: removing dead model entry '{model_id}' (process no longer alive)")
            self._loaded.pop(model_id, None)
            proc = self._processes.pop(model_id, None)
            self._log_paths.pop(model_id, None)
            port = self._ports.pop(model_id, None)
            # Close stale HTTP client
            if port and port in _http_clients:
                try:
                    import asyncio
                    loop = asyncio.get_event_loop()
                    if loop.is_running():
                        loop.create_task(_http_clients[port].aclose())
                    else:
                        loop.run_until_complete(_http_clients[port].aclose())
                except Exception:
                    pass
                _http_clients.pop(port, None)
            # Try to kill the zombie process if it somehow has a Popen object
            if proc is not None:
                try:
                    proc.kill()
                except Exception:
                    pass

        if stale_ids:
            log.info(f"_cleanup_stale: cleaned up {len(stale_ids)} stale model entries: {stale_ids}")

    # -- loading / unloading --------------------------------------------

    @prioritise_gpu_work
    async def load_model(
        self,
        filename: str,
        n_gpu_layers: int = -1,
        n_ctx: int = 4096,
        mmproj_filename: Optional[str] = None,
        cache_type: str = "f16",
        speculative_decoding: str = "default",
        token_prediction: str = "off",
        prioritize_gpu: bool = False,
        on_load_start=None,
        *,
        restore_auto_context: bool = False,
        engram_mode: str = "auto",
    ) -> dict:
        """Load a .gguf model by starting a new llama-server subprocess."""
        # Clean up stale entries before loading to prevent phantom models
        self._cleanup_stale()

        if Path(filename).name != filename:
            raise ValueError("Invalid model filename")
        filepath = MODELS_DIR / filename
        if not filepath.exists() and '--' in filename:
            wanted = f'local/{filepath.stem}'
            filepath = next((p for p in MODELS_DIR.glob('*.gguf') if hub_storage.model_id(p) == wanted), filepath)
            filename = filepath.name
        if not filepath.exists():
            raise FileNotFoundError(f"Model file not found: {filename}")
        if not filepath.suffix.lower() == ".gguf":
            raise ValueError("Only .gguf files are supported")
        if filepath.parent != MODELS_DIR or filepath.name != filename:
            raise ValueError("Invalid model filename")
        from neveai.utils import engram
        table = await asyncio.to_thread(engram.runtime_table, filepath, engram_mode)
        placement = engram.runtime_args(table, engram_mode)

        # Auto-detect mmproj if not explicitly provided (None = not specified; empty string = explicitly no mmproj)
        if mmproj_filename is None:
            mmproj_filename = self.auto_detect_mmproj(filename)

        mmproj_path: Optional[Path] = None
        if mmproj_filename:
            mmproj_path = MMPROJ_DIR / mmproj_filename
            if not mmproj_path.exists():
                # Fallback: also check models/ dir for backwards compatibility
                fallback = MODELS_DIR / mmproj_filename
                if fallback.exists():
                    mmproj_path = fallback
                else:
                    raise FileNotFoundError(f"mmproj file not found: {mmproj_filename}")

        model_id = hub_storage.model_id(filepath)
        if engram_mode == "ssd-moe" and prioritize_gpu:
            raise ValueError("SSD + cache MoE requer especialistas na CPU. Desative a prioridade de GPU.")
        if prioritize_gpu and is_cpu_only_runtime():
            prioritize_gpu = False
        if prioritize_gpu:
            await asyncio.to_thread(require_gpu_device, LLAMACPP_SERVER_DIR)
            n_gpu_layers = -1
        requested_gpu_layers = n_gpu_layers
        token_prediction = _normalize_token_prediction(token_prediction)
        speculative_decoding = _normalize_speculative_decoding(speculative_decoding)
        if token_prediction != "off":
            speculative_decoding = "off"

        effective_prediction, effective_speculative = token_prediction, speculative_decoding
        async with self._lock:
            # Recheck after waiting: another request may have loaded this exact profile.
            existing = self._loaded.get(model_id)
            if (
                existing is not None
                and self._is_process_alive(model_id)
                and (existing.n_gpu_layers == n_gpu_layers or
                     n_ctx == 0 and existing.requested_gpu_layers == n_gpu_layers)
                and (existing.context_auto if n_ctx == 0 else existing.n_ctx == n_ctx and not existing.context_auto)
                and (existing.mmproj_filename or "") == (mmproj_filename or "")
                and existing.cache_type == cache_type
                and existing.engram_mode == (engram_mode if table else None)
                and existing.speculative_decoding == speculative_decoding
                and existing.token_prediction == token_prediction
                and existing.prioritize_gpu == prioritize_gpu
            ):
                return existing.load_result()

            pair, draft_args = None, ()
            automatic = token_prediction == "auto"
            if automatic or speculative_decoding == "dspark":
                from neveai.utils.dspark import DSparkUnavailable, find_pair, plan_draft

                if mmproj_path and not automatic:
                    raise DSparkUnavailable("DSpark requer um modelo de texto. Desative a visão ou selecione Dinâmico.")
                if not mmproj_path:
                    try:
                        pair = await asyncio.to_thread(find_pair, filepath, DSPARK_DIR)
                        if table:
                            # The external table / MoE cache is not priced by DSpark admission.
                            pair = None
                            raise DSparkUnavailable("DSpark: combinação com tabela Engram ainda não dimensionada. Selecione Dinâmico.")
                    except DSparkUnavailable:
                        if not automatic:
                            raise
            if automatic:
                from neveai.utils.speculative_decoding import supports_embedded_mtp

                has_mtp = not mmproj_path and await asyncio.to_thread(supports_embedded_mtp, filepath, LLAMACPP_SERVER_BIN)
                effective_prediction = "on" if has_mtp else "off"
                effective_speculative = "off" if has_mtp or mmproj_path else "high"

            if on_load_start is not None:
                await on_load_start()

            # Unload ALL currently loaded models before loading a new one
            # This ensures only one model is active at a time and frees file handles
            other_ids = [mid for mid in list(self._loaded.keys()) if mid != model_id]
            for other_id in other_ids:
                log.info(f"Auto-unloading model {other_id} before loading {model_id}")
                await self._kill_server(other_id)
                self._loaded.pop(other_id, None)

            # If this exact model is already loaded, unload it first (reload scenario)
            if model_id in self._loaded:
                await self._kill_server(model_id)
                self._loaded.pop(model_id, None)

            # Assign a free port
            port = self._next_free_port()
            auto_context = n_ctx == 0
            auto_mode = 'auto'
            skip_auto_cache = False
            async def placement_args():
                nonlocal auto_mode
                mtp = effective_prediction == 'on' and mmproj_path is None
                if engram_mode == 'ssd-moe':
                    from neveai.utils.engram_moe_cache import cached_expert_args
                    return placement + await asyncio.to_thread(cached_expert_args, LLAMACPP_SERVER_BIN,
                        filepath, table, n_gpu_layers, prioritize_gpu, n_ctx, mmproj_path, cache_type, mtp)
                if table and engram_mode == 'auto':
                    from neveai.utils.engram_moe_cache import choose_auto_cached_expert_args
                    extra = [] if skip_auto_cache else await asyncio.to_thread(
                        choose_auto_cached_expert_args, LLAMACPP_SERVER_BIN, filepath, table,
                        n_gpu_layers, prioritize_gpu, n_ctx, mmproj_path, cache_type, mtp)
                    auto_mode = 'ssd-moe' if extra else 'auto'
                    return engram.runtime_args(table, auto_mode) + extra
                return placement
            if auto_context:
                device = preferred_vulkan_device(LLAMACPP_SERVER_BIN) if sys.platform == "win32" and n_gpu_layers != 0 else None
                n_ctx, n_gpu_layers = await asyncio.to_thread(
                    plan_auto_context, LLAMACPP_SERVER_DIR, filepath, n_gpu_layers, cache_type,
                    mmproj_path, effective_prediction == "on" and mmproj_path is None, device,
                    prioritize_gpu=prioritize_gpu,
                    extra_args=await placement_args(),
                )
            if pair:
                try:
                    # A native-fit context (0) isn't a bound on KV allocation.
                    draft_ctx = n_ctx or AUTO_CONTEXT_CAP
                    draft_args = await asyncio.to_thread(plan_draft, pair, LLAMACPP_SERVER_BIN, draft_ctx,
                                                         n_gpu_layers, is_cpu_only_runtime(), cache_type, automatic)
                    n_ctx = draft_ctx
                    effective_prediction, effective_speculative = "off", "dspark"
                except DSparkUnavailable as exc:
                    if not automatic:
                        raise
                    log.info("Dynamic skipped DSpark for %s: %s", model_id, exc)

            # Retry smaller contexts only for automatic memory-allocation failures.
            self._ports[model_id] = port
            for attempt in range(6):
                actual_placement = []
                try:
                    actual_placement = await placement_args()
                    for cache_attempt in range(3):
                        try:
                            await self._start_server(filepath, n_gpu_layers, n_ctx, mmproj_path, port, model_id, cache_type, effective_speculative, effective_prediction, auto_context=auto_context or restore_auto_context, prioritize_gpu=prioritize_gpu, placement=actual_placement, draft_args=draft_args)
                            break
                        except Exception as error:
                            if '--moe-cache-mib' not in actual_placement or not is_memory_failure(error):
                                raise
                            index = actual_placement.index('--moe-cache-mib') + 1
                            current = int(actual_placement[index])
                            if current <= 1024 or cache_attempt == 2:
                                raise
                            smaller = max(1024, (current * 3 // 4) // 256 * 256) if cache_attempt == 0 else 1024
                            await self._kill_server(model_id)
                            self._ports[model_id] = port
                            actual_placement = actual_placement.copy()
                            actual_placement[index] = str(smaller)
                            log.info("Retrying expert cache at %d MiB (was %d MiB)", smaller, current)
                    if auto_context:
                        try:
                            props_response = await _get_http_client(port).get("/props")
                            props_response.raise_for_status()
                            properties = props_response.json()
                        except (httpx.HTTPError, ValueError):
                            properties = {}
                        applied_context = runtime_context(properties, self._read_log_tail(model_id))
                        if applied_context > AUTO_CONTEXT_CAP:
                            await self._kill_server(model_id)
                            self._ports[model_id] = port
                            n_ctx = AUTO_CONTEXT_CAP
                            continue
                        n_ctx = applied_context
                    break
                except Exception as error:
                    await self._kill_server(model_id)
                    if draft_args and (is_memory_failure(error) or any(marker in str(error).lower()
                                       for marker in ("dspark", "model-draft", "draft model", "out_of_memory",
                                                      "out_of_device_memory", "llama-server exited with code"))):
                        if not automatic:
                            raise RuntimeError(f"DSpark não pôde iniciar. Reduza o contexto ou selecione Dinâmico. {error}") from error
                        draft_args = ()
                        effective_prediction, effective_speculative = "off", "high"
                        self._ports[model_id] = port
                        log.warning("DSpark startup failed for %s; retrying Ngram at the same context: %s", model_id, error)
                        continue
                    if auto_mode == 'ssd-moe' and is_memory_failure(error) and attempt < 5:
                        skip_auto_cache = True
                        self._ports[model_id] = port
                        continue
                    if token_prediction == "auto" and effective_prediction == "on" and (
                        str(error) == MTP_UNSUPPORTED_MESSAGE or is_memory_failure(error)
                    ) and attempt < 5:
                        if str(error) == MTP_UNSUPPORTED_MESSAGE:
                            from neveai.utils.speculative_decoding import mark_mtp_unavailable
                            mark_mtp_unavailable(filepath, LLAMACPP_SERVER_BIN)
                        effective_prediction, effective_speculative = "off", "high"
                        self._ports[model_id] = port
                        log.info("Automatic speculative decoding: falling back to Ngram for %s", model_id)
                        continue
                    if not auto_context or not is_memory_failure(error) or attempt == 5:
                        if prioritize_gpu and is_memory_failure(error):
                            raise RuntimeError("Nao ha memoria suficiente para carregar todas as camadas na GPU com este contexto/cache. Reduza o contexto ou desative Priorizar execucao na GPU.") from error
                        raise
                    n_ctx = bounded_context(n_ctx // 2) if n_ctx > 2048 else 0
                    if n_ctx == 0:
                        if prioritize_gpu:
                            raise RuntimeError("O modelo nao coube integralmente na GPU nem com o contexto automatico minimo. Desative Priorizar execucao na GPU para permitir uso da CPU.") from error
                        raise
                    self._ports[model_id] = port
            else:
                raise RuntimeError("Could not find a safe automatic context")

            file_size = filepath.stat().st_size
            if table:
                file_size += table.stat().st_size
            self._loaded[model_id] = _LoadedModelInfo(
                model_id,
                filename,
                n_gpu_layers,
                n_ctx,
                file_size,
                mmproj_filename,
                cache_type,
                speculative_decoding,
                token_prediction,
                prioritize_gpu,
            )
            self._loaded[model_id].context_auto = auto_context or restore_auto_context
            self._loaded[model_id].requested_gpu_layers = requested_gpu_layers
            self._loaded[model_id].engram_mode = engram_mode if table else None
            self._loaded[model_id].engram_effective_mode = auto_mode if table and engram_mode == 'auto' else self._loaded[model_id].engram_mode
            self._loaded[model_id].speculative_method = (
                "off" if mmproj_path else
                "dspark" if draft_args else
                "mtp" if effective_prediction == "on" else
                "ngram" if effective_speculative == "high" else "off"
            )

            log.info(f"Model loaded via llama-server: {model_id} (port={port}, gpu_layers={n_gpu_layers}, ctx={n_ctx}, mmproj={mmproj_filename})")
            return self._loaded[model_id].load_result()

    async def unload_model(self, model_id: str) -> dict:
        """Unload a model by stopping its llama-server."""
        async with self._lock:
            if model_id not in self._loaded:
                raise KeyError(f"Model not loaded: {model_id}")

            info = self._loaded[model_id]
            info.unload_requested = True
            try:
                await self._kill_server(model_id)
            except BaseException:
                info.unload_requested = False
                raise
            self._loaded.pop(model_id, None)
            log.info(f"Model unloaded: {model_id}")
            return {"id": model_id, "status": "unloaded"}

    def is_model_loaded(self, model_id: str) -> bool:
        """Check if a specific model is loaded and its process is alive."""
        if model_id in self._loaded:
            if self._is_process_alive(model_id):
                return not self._loaded[model_id].unload_requested
            else:
                # Process died — clean up stale entry
                log.warning(f"is_model_loaded: model '{model_id}' was in _loaded but process is dead, cleaning up")
                self._loaded.pop(model_id, None)
                self._processes.pop(model_id, None)
                port = self._ports.pop(model_id, None)
                if port and port in _http_clients:
                    _http_clients.pop(port, None)
        return False

    def get_loaded_model_id(self) -> Optional[str]:
        """Get the ID of the first loaded model (for backward compat), or None."""
        for model_id, info in self._loaded.items():
            if not info.unload_requested and self._is_process_alive(model_id):
                return model_id
        return None

    # -- standby / resume (VRAM management) -----------------------------

    async def standby(self) -> Optional[dict]:
        """Unload ALL loaded models and return info needed to resume them later.

        Returns None if no models were loaded. Returns a dict with the model
        info needed by resume() to reload the models.
        """
        self._cleanup_stale()

        if not self._loaded:
            return None

        # Collect info before unloading
        standby_info = []
        for model_id, info in list(self._loaded.items()):
            standby_info.append({
                "filename": info.filename,
                "n_gpu_layers": info.n_gpu_layers,
                "requested_gpu_layers": info.requested_gpu_layers,
                "engram_mode": info.engram_mode or "auto",
                "chat_profile": info.chat_profile,
                "n_ctx": info.n_ctx,
                "context_auto": info.context_auto,
                "mmproj_filename": info.mmproj_filename,
                "cache_type": info.cache_type,
                "speculative_decoding": info.speculative_decoding,
                "token_prediction": info.token_prediction,
                "prioritize_gpu": info.prioritize_gpu,
            })

        # Unload all models
        for model_id in list(self._loaded.keys()):
            await self.unload_model(model_id)

        log.info(f"LLM standby: unloaded {len(standby_info)} model(s)")
        return {"models": standby_info}

    async def resume(self, standby_info: dict):
        """Reload models that were previously put in standby."""
        models = standby_info.get("models", [])
        if not models:
            return

        log.info(f"LLM resume: reloading {len(models)} model(s)")
        for m in models:
            result = await self.load_model(
                filename=m["filename"],
                n_gpu_layers=m["n_gpu_layers"],
                n_ctx=m["n_ctx"],
                restore_auto_context=m.get("context_auto", False),
                engram_mode=m.get("engram_mode", "auto"),
                mmproj_filename=m.get("mmproj_filename") or "",
                cache_type=m.get("cache_type", "f16"),
                speculative_decoding=m.get("speculative_decoding", "off"),
                token_prediction=m.get("token_prediction", "off"),
                prioritize_gpu=m.get("prioritize_gpu", False),
            )
            resident = self._loaded[result["id"]]
            resident.mmproj_filename = m.get("mmproj_filename")
            resident.requested_gpu_layers = m.get("requested_gpu_layers", m["n_gpu_layers"])
            resident.chat_profile = m.get("chat_profile")

    # -- subprocess management ------------------------------------------

    async def _start_server(self, model_path: Path, n_gpu_layers: int, n_ctx: int, mmproj_path: Optional[Path], port: int, model_id: str, cache_type: str = "f16", speculative_decoding: str = "default", token_prediction: str = "off", auto_context: bool = False, prioritize_gpu: bool = False, placement=(), draft_args=()):
        """Start llama-server.exe with the given model on the given port."""
        if not LLAMACPP_SERVER_BIN.exists():
            raise FileNotFoundError(
                f"llama-server binary not found at: {LLAMACPP_SERVER_BIN}\n"
                "Please download from https://github.com/ggml-org/llama.cpp/releases"
            )

        cmd = [
            str(LLAMACPP_SERVER_BIN),
            "--model", str(model_path),
            "--host", LLAMACPP_HOST,
            "--port", str(port),
            "--n-gpu-layers", "all" if prioritize_gpu else str(n_gpu_layers),
            "--ctx-size", str(n_ctx),
            "--flash-attn", "auto",
            "--cache-type-k", cache_type,
            "--cache-type-v", cache_type,
            "--no-webui",
            *placement,
        ]
        if prioritize_gpu:
            cmd += ["--fit", "off"]
        elif n_ctx == 0:
            cmd += ["--fit", "on", "--fit-target", str(context_memory_margin(mmproj_path, token_prediction != "off" and mmproj_path is None)), "--fit-ctx", "2048"]
        if auto_context or draft_args:
            cmd += ["--parallel", "1"]
        if sys.platform == "win32" and n_gpu_layers != 0:
            vulkan_device = preferred_vulkan_device(LLAMACPP_SERVER_BIN)
            if vulkan_device:
                cmd += ["--device", vulkan_device]

        # Speculative decoding modes are disabled for vision models because
        # multimodal prefill can make speculative paths unreliable.
        if mmproj_path is None:
            token_prediction = _normalize_token_prediction(token_prediction)
            if draft_args:
                cmd += draft_args
            elif token_prediction != "off":
                cmd += _token_prediction_args(token_prediction)
            else:
                cmd += _speculative_decoding_args(speculative_decoding)

        if mmproj_path is not None:
            cmd += ["--mmproj", str(mmproj_path)]

        log.info(f"Starting llama-server on port {port}: {' '.join(cmd)}")

        # Set up environment with DLL paths
        env = os.environ.copy()
        env["PATH"] = str(LLAMACPP_SERVER_DIR) + os.pathsep + env.get("PATH", "")

        # Start subprocess
        creation_flags = 0
        if sys.platform == "win32":
            creation_flags = subprocess.CREATE_NO_WINDOW

        log_path = self._get_log_path(model_id)
        self._log_paths[model_id] = log_path

        try:
            with log_path.open("wb") as log_file:
                proc = subprocess.Popen(
                    cmd,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    env=env,
                    creationflags=creation_flags,
                    cwd=str(LLAMACPP_SERVER_DIR),
                )
        except Exception:
            self._log_paths.pop(model_id, None)
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                creationflags=creation_flags,
                cwd=str(LLAMACPP_SERVER_DIR),
            )
        self._processes[model_id] = proc

        # Wait for server to be ready
        await self._wait_for_server(port, model_id, timeout=120)

    async def _wait_for_server(self, port: int, model_id: str, timeout: int = 120):
        """Wait for llama-server to be ready (health check)."""
        client = _get_http_client(port)
        deadline = time.time() + timeout
        last_error = None

        while time.time() < deadline:
            proc = self._processes.get(model_id)
            # Check if process died
            if proc and proc.poll() is not None:
                log_tail = self._read_log_tail(model_id)
                error_message = MTP_UNSUPPORTED_MESSAGE if _is_mtp_unsupported_log(log_tail) and not is_memory_failure(RuntimeError(log_tail)) else (
                    f"llama-server exited with code {proc.returncode}.\n"
                    f"Log: {log_tail}"
                )
                # Clean up
                self._processes.pop(model_id, None)
                self._ports.pop(model_id, None)
                self._log_paths.pop(model_id, None)
                raise RuntimeError(error_message)

            try:
                resp = await client.get("/health")
                data = resp.json()
                status = data.get("status", "")
                if resp.status_code == 200 and status == "ok":
                    log.info(f"llama-server on port {port} is ready!")
                    return
                elif status == "loading model":
                    log.debug(f"llama-server port {port}: loading model...")
            except (httpx.ConnectError, httpx.ConnectTimeout):
                pass
            except Exception as e:
                last_error = e

            await asyncio.sleep(LLAMACPP_HEALTH_POLL_INTERVAL)

        # Timeout — clean up
        log_tail = self._read_log_tail(model_id)
        await self._kill_server(model_id)
        if _is_mtp_unsupported_log(log_tail) and not is_memory_failure(RuntimeError(log_tail)):
            raise TimeoutError(MTP_UNSUPPORTED_MESSAGE)
        raise TimeoutError(
            f"llama-server on port {port} did not become ready within {timeout}s. "
            f"Last error: {last_error}. Log: {log_tail}"
        )

    async def _kill_server(self, model_id: str):
        """Kill the llama-server subprocess for a specific model."""
        proc = self._processes.get(model_id)
        port = self._ports.get(model_id)
        info = self._loaded.get(model_id)
        if info is not None:
            info.unload_requested = True

        # Close and remove the HTTP client for this port
        if port and (client := _http_clients.pop(port, None)) is not None:
            try:
                await client.aclose()
            except Exception:
                pass

        if proc is not None:
            try:
                if proc.poll() is None:
                    log.info(f"_kill_server: killing llama-server for {model_id} (pid={proc.pid})")
                    if sys.platform == "win32":
                        # Use taskkill /F /T to kill the entire process tree on Windows
                        # This ensures child processes are also killed and file handles released
                        try:
                            taskkill_result = await asyncio.to_thread(
                                subprocess.run,
                                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                capture_output=True, timeout=10,
                                creationflags=subprocess.CREATE_NO_WINDOW,
                            )
                            if taskkill_result.returncode != 0 and proc.poll() is None:
                                proc.kill()
                        except Exception:
                            proc.kill()
                        try:
                            await asyncio.to_thread(proc.wait, timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            try:
                                await asyncio.to_thread(proc.wait, timeout=2)
                            except subprocess.TimeoutExpired:
                                log.error(f"_kill_server: process {proc.pid} did not exit after forced kill")
                    else:
                        proc.send_signal(signal.SIGTERM)
                        try:
                            await asyncio.to_thread(proc.wait, timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            try:
                                await asyncio.to_thread(proc.wait, timeout=2)
                            except subprocess.TimeoutExpired:
                                log.error(f"_kill_server: process {proc.pid} did not exit after forced kill")
                    # Wait a moment for the OS to release file handles and port
                    await asyncio.sleep(1.5)
                    log.info(f"llama-server process for {model_id} terminated (pid={proc.pid})")
                else:
                    log.info(f"_kill_server: process for {model_id} already dead (pid={proc.pid}, rc={proc.returncode})")
            except Exception as e:
                log.warning(f"Error killing llama-server for {model_id}: {e}")
            if proc.poll() is None:
                if info is not None:
                    info.unload_requested = False
                raise RuntimeError(f"llama-server for {model_id} did not stop")

        self._processes.pop(model_id, None)
        self._ports.pop(model_id, None)
        self._log_paths.pop(model_id, None)

        # Extra safety: verify the port is actually free now
        if port is not None:
            import socket
            for attempt in range(3):
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                        s.bind((LLAMACPP_HOST, port))
                        log.debug(f"_kill_server: port {port} confirmed free after killing {model_id}")
                        break
                except OSError:
                    log.warning(f"_kill_server: port {port} still in use after killing {model_id}, waiting... (attempt {attempt+1}/3)")
                    await asyncio.sleep(1)
            else:
                log.error(f"_kill_server: port {port} still in use after 3 attempts for {model_id}")

    # -- chat completion (proxy to llama-server) -------------------------

    @prioritise_gpu_work
    async def chat_completion(
        self,
        model_id: str,
        messages: list[dict],
        stream: bool = False,
        temperature: float = 0.7,
        top_p: float = 1.0,
        top_k: int = 0,
        min_p: float = 0.0,
        max_tokens: int = -1,
        stop: Optional[list[str]] = None,
        frequency_penalty: float = 0.0,
        presence_penalty: float = 0.0,
        repeat_penalty: float = 1.0,
        seed: Optional[int] = None,
        mirostat: int = 0,
        mirostat_eta: float = 0.1,
        mirostat_tau: float = 5.0,
        xtc_threshold: Optional[float] = None,
        xtc_probability: Optional[float] = None,
        dry_multiplier: Optional[float] = None,
        dry_allowed_length: Optional[int] = None,
        dry_base: Optional[float] = None,
        no_think: bool = False,
        thinking_budget_tokens: Optional[int] = None,
        reasoning_effort: Optional[str] = None,
        response_format: Optional[dict] = None,
    ):
        """Proxy a chat completion request to llama-server for the given model."""
        if not self.is_model_loaded(model_id):
            raise KeyError(f"Model not loaded: {model_id}")

        # Verify the llama-server is actually responsive before sending completion request
        port = self._ports.get(model_id)
        if port is None:
            log.error(f"chat_completion: no port assigned for model '{model_id}', cleaning up")
            self._loaded.pop(model_id, None)
            self._processes.pop(model_id, None)
            raise KeyError(f"Model not loaded (no port): {model_id}")

        client = _get_http_client(port)
        try:
            health_resp = await client.get("/health", timeout=5.0)
            if health_resp.status_code != 200:
                health_data = health_resp.json() if health_resp.headers.get("content-type", "").startswith("application/json") else {}
                health_status = health_data.get("status", "unknown")
                log.warning(f"chat_completion: llama-server health check failed for {model_id}: status={health_status}, http={health_resp.status_code}")
                if health_status == "loading model":
                    raise RuntimeError(f"Model '{model_id}' is still loading, please wait...")
                # Server not healthy — clean up and raise
                log.error(f"chat_completion: removing unhealthy model '{model_id}'")
                self._loaded.pop(model_id, None)
                self._processes.pop(model_id, None)
                self._ports.pop(model_id, None)
                raise KeyError(f"Model not loaded (server unhealthy): {model_id}")
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            log.error(f"chat_completion: cannot connect to llama-server for {model_id} on port {port}: {e}")
            self._loaded.pop(model_id, None)
            self._processes.pop(model_id, None)
            self._ports.pop(model_id, None)
            raise KeyError(f"Model not loaded (connection failed): {model_id}")

        # Sanitize messages based on vision capability
        info = self._loaded.get(model_id)
        has_vision = info and info.mmproj_filename
        if has_vision:
            # Model has mmproj — validate and fix image content for llama-server
            log.info(f"chat_completion: model {model_id} has vision (mmproj={info.mmproj_filename})")
            messages = _prepare_vision_messages(messages)
        else:
            # No vision — strip all image content
            messages = _strip_image_content(messages)

        # Log message content structure for debugging (without full base64 data)
        for i, msg in enumerate(messages):
            content = msg.get("content")
            if isinstance(content, list):
                parts_summary = []
                for p in content:
                    if isinstance(p, dict):
                        ptype = p.get("type", "?")
                        if ptype == "image_url":
                            url = (p.get("image_url") or {}).get("url", "")
                            url_preview = (url[:60] + "...") if url and len(url) > 60 else url
                            parts_summary.append(f"image_url({url_preview})")
                        else:
                            parts_summary.append(ptype)
                log.debug(f"  msg[{i}] role={msg.get('role')} content_parts={parts_summary}")

        # port and client already obtained above during health check

        payload = {
            "model": model_id,
            "messages": messages,
            "stream": stream,
            "temperature": temperature,
            "top_p": top_p,
            "max_tokens": max_tokens,
            "frequency_penalty": frequency_penalty,
            "presence_penalty": presence_penalty,
        }
        if stop:
            payload["stop"] = stop
        if top_k and top_k > 0:
            payload["top_k"] = top_k
        if min_p and min_p > 0:
            payload["min_p"] = min_p
        if repeat_penalty != 1.0:
            payload["repeat_penalty"] = repeat_penalty
        if seed is not None:
            payload["seed"] = seed
        if mirostat and mirostat > 0:
            payload["mirostat"] = mirostat
            payload["mirostat_eta"] = mirostat_eta
            payload["mirostat_tau"] = mirostat_tau
        if xtc_threshold is not None:
            payload["xtc_threshold"] = xtc_threshold
        if xtc_probability is not None:
            payload["xtc_probability"] = xtc_probability
        if dry_multiplier is not None:
            payload["dry_multiplier"] = dry_multiplier
        if dry_allowed_length is not None:
            payload["dry_allowed_length"] = dry_allowed_length
        if dry_base is not None:
            payload["dry_base"] = dry_base
        # Per-request equivalent of --reasoning-budget; the CLI flag would
        # freeze one budget for the lifetime of the llama-server process.
        if thinking_budget_tokens is not None:
            payload["thinking_budget_tokens"] = thinking_budget_tokens

        control = getattr(info, "reasoning_control", None)
        if control in {"qwen4_effort", "bonsai_effort", "mistral_effort", "glm_effort"} and reasoning_effort:
            payload["chat_template_kwargs"] = {"reasoning_effort": reasoning_effort}
        elif reasoning_effort in {"low", "medium", "high"}:
            payload["reasoning_effort"] = reasoning_effort
            payload["chat_template_kwargs"] = {"reasoning_effort": reasoning_effort}

        inkling = getattr(info, "reasoning_control", None) == "inkling_effort"
        if inkling and (reasoning_effort or no_think):
            # The native template uses effort, not enable_thinking. Keep its channel parser active.
            payload.pop("reasoning_effort", None)
            payload["chat_template_kwargs"] = {"reasoning_effort": "none" if no_think else reasoning_effort}
            payload["reasoning_format"] = "deepseek"
        elif no_think and control not in {"mistral_effort", "glm_effort"}:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
            # A constrained JSON grammar is applied to the answer channel only.
            # Keeping the reasoning parser enabled avoids treating the template's
            # empty <think> markers as JSON while thinking itself remains disabled.
            payload["reasoning_format"] = (
                "deepseek" if isinstance(response_format, dict) else "none"
            )
        if isinstance(response_format, dict):
            payload["response_format"] = response_format

        log.info(
            "chat_completion: model=%s stream=%s thinking_budget_tokens=%s "
            "reasoning_effort=%s no_think=%s max_tokens=%s",
            model_id, stream, thinking_budget_tokens, reasoning_effort, no_think, max_tokens,
        )
        context_window = getattr(self._loaded.get(model_id), "n_ctx", None)
        if stream:
            payload["timings_per_token"] = True
            if inkling and no_think:
                return self._stream_proxy(client, payload, model_id, hide_native_thinking=True)
            return self._stream_proxy(client, payload, model_id)
        else:
            resp = await client.post("/v1/chat/completions", json=payload, timeout=300.0)
            if resp.status_code != 200:
                log.error(f"llama-server non-stream error {resp.status_code}: {resp.text[:1000]}")
                raise RuntimeError(_normalize_llamacpp_error_message(resp.text))
            result = resp.json()
            if inkling and no_think:
                for choice in result.get("choices", []):
                    choice.get("message", {}).pop("reasoning_content", None)
            # Override model name to our model_id
            result["model"] = model_id
            if isinstance(context_window, int) and context_window > 0 and result.get("usage"):
                result["usage"]["context_window"] = context_window
            return result

    def _stream_proxy(self, client: httpx.AsyncClient, payload: dict, model_id: str, *, hide_native_thinking=False):
        """Stream SSE from llama-server back to the client."""
        # Retain this load session even if the same model is immediately reloaded.
        model_info = self._loaded.get(model_id)
        context_window = getattr(model_info, "n_ctx", None)
        async def _generate():
            last_usage_at = None
            try:
                async with primary_gpu_work(), client.stream(
                    "POST",
                    "/v1/chat/completions",
                    json=payload,
                    timeout=300.0,
                ) as resp:
                    if resp.status_code != 200:
                        text = await resp.aread()
                        error_text = text.decode("utf-8", errors="replace")[:500]
                        user_error = _normalize_llamacpp_error_message(error_text)
                        log.error(f"llama-server stream error {resp.status_code}: {error_text}")
                        error_data = {
                            "id": f"chatcmpl-error-{int(time.time())}",
                            "object": "chat.completion.chunk",
                            "created": int(time.time()),
                            "model": model_id,
                            "choices": [{
                                "index": 0,
                                "delta": {} if getattr(model_info, "unload_requested", False) else {"content": f"\n\n{user_error}"},
                                "finish_reason": "stop",
                            }],
                        }
                        yield f"data: {json.dumps(error_data)}\n\n"
                        yield "data: [DONE]\n\n"
                        return

                    async for line in resp.aiter_lines():
                        if line.startswith("data: "):
                            data_str = line[6:]
                            if data_str.strip() == "[DONE]":
                                yield "data: [DONE]\n\n"
                                break
                            try:
                                data = json.loads(data_str)
                                if hide_native_thinking:
                                    for choice in data.get("choices", []):
                                        choice.get("delta", {}).pop("reasoning_content", None)
                                data["model"] = model_id
                                # Sample native metrics without flushing the batched text on every token.
                                if data.get("timings") or data.get("usage"):
                                    now = time.monotonic()
                                    terminal = not data.get("choices") or any(
                                        choice.get("finish_reason") is not None
                                        for choice in data.get("choices", [])
                                    )
                                    if terminal or last_usage_at is None or now - last_usage_at >= 0.25:
                                        last_usage_at = now
                                    else:
                                        data.pop("timings", None)
                                        data.pop("usage", None)
                                if isinstance(context_window, int) and context_window > 0 and (data.get("usage") or data.get("timings")):
                                    data.setdefault("usage", {})
                                    data["usage"] = {**(data["usage"] or {}), "context_window": context_window}
                                yield f"data: {json.dumps(data)}\n\n"
                            except json.JSONDecodeError:
                                yield f"{line}\n\n"
            except Exception as e:
                unloading = getattr(model_info, "unload_requested", False)
                if unloading:
                    log.debug("Stream stopped after unloading model %s", model_id)
                else:
                    log.error(f"Stream proxy error: {e}")
                error_data = {
                    "id": f"chatcmpl-error-{int(time.time())}",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": model_id,
                    "choices": [{
                        "index": 0,
                        "delta": {} if unloading else {"content": f"\n\n[Error: {str(e)}]"},
                        "finish_reason": "stop",
                    }],
                }
                yield f"data: {json.dumps(error_data)}\n\n"
                yield "data: [DONE]\n\n"

        return _generate()


# Singleton
model_manager = LocalModelManager()


# ---------------------------------------------------------------------------
# Pydantic models for API
# ---------------------------------------------------------------------------

class LoadModelRequest(BaseModel):
    filename: str
    engram_mode: Literal["auto", "ssd", "ram", "ssd-moe"] = "auto"
    n_gpu_layers: int = -1  # -1 = all layers on GPU
    n_ctx: int = Field(default=0, ge=0)  # 0 = automatic; positive values are manual
    mmproj_filename: Optional[str] = None
    cache_type: str = "f16"  # f16 | q8_0 | q4_0
    speculative_decoding: str = "default"  # default/off | high (Ngram) | dspark
    token_prediction: str = "off"  # on (MTP) | off | auto (DSpark, MTP or Ngram)
    prioritize_gpu: bool = False

class UnloadModelRequest(BaseModel):
    model_id: str


def chat_load_plan(model_id, raw):
    """Accept composer preferences, never a client-selected path or unrelated model."""
    if raw is None:
        return None, None
    if not isinstance(raw, dict):
        raise ValueError("Invalid local model profile")
    name = model_id.removeprefix("local/") + ".gguf"
    def safe_name(value):
        return isinstance(value, str) and not any(c in value for c in '/\\:\0') and value not in ('.', '..')
    encoder = raw.get("mmproj_filename") or ""
    if not model_id.startswith("local/") or not safe_name(name) or not safe_name(encoder):
        raise ValueError("Invalid local model filename")
    plan = LoadModelRequest(**{**raw, "filename": name, "mmproj_filename": encoder}).model_dump()
    return plan, tuple(sorted(plan.items()))


def chat_profile_is_ready(model_id, signature):
    info = model_manager._loaded.get(model_id)
    return bool(info and info.chat_profile == signature and model_manager.is_model_loaded(model_id))


async def prepare_chat_model(model_id, plan, signature, notify=None):
    from neveai.utils.model_availability import model_session_changed
    if chat_profile_is_ready(model_id, signature):
        return False
    info = model_manager._loaded.get(model_id)
    if not (MODELS_DIR / plan["filename"]).is_file():
        candidate = next((m for m in model_manager.scan_models() if m["id"] == model_id), None)
        if candidate:
            plan = {**plan, "filename": candidate["filename"]}
    started = False
    async def on_start():
        nonlocal started
        started = True
        await notify("start", plan["filename"])

    try:
        result = await model_manager.load_model(**plan, on_load_start=on_start if notify else None)
    except (Exception, asyncio.CancelledError) as exc:
        if started:
            await notify("error", plan["filename"], error=str(exc))
        raise
    if started:
        await notify("success", plan["filename"], result=result)
    resident = model_manager._loaded[model_id]
    resident.chat_profile = signature
    if resident is not info:
        model_session_changed()
        return True
    return False


_VRAM_CACHE_TTL = 0.75
_vram_cache: dict = {"data": None, "timestamp": 0.0}
_vram_cache_lock = asyncio.Lock()


def _get_system_ram_info() -> dict:
    try:
        memory = psutil.virtual_memory()
        return {
            "available": True, "source": "system", "total": memory.total,
            "used": memory.total - memory.available, "free": memory.available,
        }
    except Exception:
        return {"available": False, "source": "system", "total": 0, "used": 0, "free": 0}


def _get_vram_info() -> dict:
    """Return NVIDIA VRAM information from nvidia-smi when available."""
    ram = _get_system_ram_info()
    command = [
        "nvidia-smi",
        "--query-gpu=index,name,memory.total,memory.used,memory.free",
        "--format=csv,noheader,nounits",
    ]
    run_kwargs = {
        "capture_output": True,
        "text": True,
        "timeout": 3,
    }
    if sys.platform == "win32":
        run_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    try:
        proc = subprocess.run(command, **run_kwargs)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or "nvidia-smi failed").strip())

        gpus = []
        total = used = free = 0
        for line in proc.stdout.splitlines():
            parts = [part.strip() for part in line.split(",")]
            if len(parts) < 5:
                continue

            index_raw = parts[0]
            name = ",".join(parts[1:-3]).strip()
            total_mib, used_mib, free_mib = parts[-3:]
            total_bytes = int(float(total_mib)) * 1024 * 1024
            used_bytes = int(float(used_mib)) * 1024 * 1024
            free_bytes = int(float(free_mib)) * 1024 * 1024

            total += total_bytes
            used += used_bytes
            free += free_bytes
            gpus.append({
                "index": int(index_raw),
                "name": name,
                "total": total_bytes,
                "used": used_bytes,
                "free": free_bytes,
                "total_human": _human_size(total_bytes),
                "used_human": _human_size(used_bytes),
                "free_human": _human_size(free_bytes),
            })

        return {
            "available": len(gpus) > 0,
            "source": "nvidia-smi",
            "ram": ram,
            "total": total,
            "used": used,
            "free": free,
            "total_human": _human_size(total),
            "used_human": _human_size(used),
            "free_human": _human_size(free),
            "gpus": gpus,
        }
    except Exception as e:
        return {
            "available": False,
            "source": "nvidia-smi",
            "ram": ram,
            "total": 0,
            "used": 0,
            "free": 0,
            "total_human": "0 B",
            "used_human": "0 B",
            "free_human": "0 B",
            "gpus": [],
            "error": str(e),
        }


async def _get_vram_info_cached() -> dict:
    now = time.monotonic()
    cached = _vram_cache.get("data")
    if cached is not None and now - _vram_cache.get("timestamp", 0.0) < _VRAM_CACHE_TTL:
        return cached

    async with _vram_cache_lock:
        now = time.monotonic()
        cached = _vram_cache.get("data")
        if cached is not None and now - _vram_cache.get("timestamp", 0.0) < _VRAM_CACHE_TTL:
            return cached

        data = await asyncio.to_thread(_get_vram_info)
        data['storage'] = await asyncio.to_thread(project_storage, BASE_DIR)
        _vram_cache["data"] = data
        _vram_cache["timestamp"] = time.monotonic()
        return data


# ---------------------------------------------------------------------------
# API Routes
# ---------------------------------------------------------------------------

@router.get("/models")
async def list_local_models():
    """List all .gguf models found in the models/ directory."""
    models = model_manager.scan_models()
    return {"models": models}


@router.get("/models/revision")
async def models_directory_revision(request: Request, since: str = ""):
    """Watch directory entries, not multi-GB GGUFs; stop when the selector disconnects."""
    deadline = time.monotonic() + 20
    while True:
        try:
            revision = str(MODELS_DIR.stat().st_mtime_ns)
        except FileNotFoundError:
            revision = "missing"
        if revision != since or time.monotonic() >= deadline or await request.is_disconnected():
            return {"revision": revision}
        await asyncio.sleep(0.5)


@router.post('/models/import')
async def import_local_model(request: Request, filename: str, user=Depends(get_admin_user)):
    try:
        async with _MODEL_FILES_LOCK:
            split = engram.split_names(filename)
            if split and filename == split[1] and (ENGRAM_DIR / filename).exists():
                raise FileExistsError('Ja existe uma tabela Engram com esse nome.')
            result = await import_model_stream(MODELS_DIR, filename, request.stream())
            if split:
                await asyncio.to_thread(engram.migrate, MODELS_DIR / split[0])
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except OSError as exc:
        log.exception('Local model import failed')
        raise HTTPException(status_code=507, detail='Nao foi possivel salvar o modelo. Verifique o espaco e as permissoes da pasta models.') from exc
    request.app.state.BASE_MODELS = None
    _vram_cache['timestamp'] = 0.0
    return result


@router.get("/media-state")
async def get_media_model_state():
    from neveai.utils.model_availability import get_model_availability

    return get_model_availability()


@router.get("/models/mmproj")
async def list_mmproj_files():
    """List all .mmproj files found in the models/ directory."""
    files = model_manager.scan_mmproj_files()
    return {"mmproj_files": files}


@router.get("/models/loaded")
async def list_loaded_models():
    """List only the currently loaded models."""
    models = model_manager.get_loaded_models()
    return {"models": models}


@router.get("/vram")
async def get_vram_info():
    """Return current GPU VRAM usage for the local model UI."""
    return await _get_vram_info_cached()


@router.get("/status")
async def get_llamacpp_status():
    """Return first-run status for the local llama.cpp setup."""
    return {
        "server_binary_exists": LLAMACPP_SERVER_BIN.exists(),
        "server_binary_path": str(LLAMACPP_SERVER_BIN),
        "models_dir": str(MODELS_DIR),
        "engram_dir": str(ENGRAM_DIR),
        "mmproj_dir": str(MMPROJ_DIR),
        "models_count": len(model_manager.scan_models()),
        "mmproj_count": len(model_manager.scan_mmproj_files()),
        "automatic_context": True,
        "gpu_priority_supported": True,
        "cpu_only_runtime": is_cpu_only_runtime(),
    }


@router.post("/models/load")
async def load_model(req: LoadModelRequest, request: Request):
    """Load a .gguf model by starting llama-server with it."""
    try:
        from neveai.utils.chat_hardware import chat_hardware
        async def check_switch():
            chat_hardware.check_model_switch(_catalog_model_id(Path(req.filename).name))
        async with chat_hardware.hold(check=check_switch):
            result = await model_manager.load_model(**req.model_dump())
        # Invalidate cached base models so /api/models returns fresh n_ctx
        request.app.state.BASE_MODELS = None
        return result
    except HTTPException:
        raise
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except (TimeoutError, RuntimeError) as e:
        log.error(f"Error loading model: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        log.error(f"Error loading model: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/models/unload")
async def unload_model(req: UnloadModelRequest, request: Request):
    """Unload a model (stop llama-server)."""
    try:
        from neveai.utils.chat_hardware import chat_hardware
        async with chat_hardware.hold():
            result = await model_manager.unload_model(req.model_id)
        # Invalidate cached base models
        request.app.state.BASE_MODELS = None
        return result
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        log.error(f"Error unloading model: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class DeleteLocalModelRequest(BaseModel):
    filename: str
    preserve_encoders: bool = False
    dspark: bool = False


@router.post('/models/delete')
async def delete_local_model(req: DeleteLocalModelRequest, request: Request):
    from neveai.utils.model_availability import get_model_availability
    from neveai.utils.middleware import _MEDIA_GENERATION_LOCK

    if _MEDIA_GENERATION_LOCK.locked():
        raise HTTPException(status_code=409, detail='Aguarde a geracao de midia terminar antes de excluir modelos.')
    async with _MODEL_FILES_LOCK, _MEDIA_GENERATION_LOCK, model_manager._lock:
        if get_model_availability()['busy']:
            raise HTTPException(status_code=409, detail='Aguarde a geracao de midia terminar antes de excluir modelos.')
        if _find_active_download():
            raise HTTPException(status_code=409, detail='Aguarde o download de modelos terminar antes de excluir modelos.')
        try:
            if req.dspark:
                if any(info.speculative_method == 'dspark' for info in model_manager._loaded.values()):
                    raise HTTPException(409, detail='Descarregue o modelo que usa DSpark antes de excluir um auxiliar.')
                drafts = await asyncio.to_thread(model_removal_paths, DSPARK_DIR, req.filename)
                for draft in drafts:
                    await asyncio.to_thread(_unlink_file_inside, draft, DSPARK_DIR)
                return {'removed_models': [draft.name for draft in drafts], 'removed_mmproj': []}
            paths = await asyncio.to_thread(model_removal_paths, MODELS_DIR, req.filename)
            table = await asyncio.to_thread(engram.find_table, paths[0])
            owned_table = table if table and table.parent == ENGRAM_DIR else None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail='Modelo nao encontrado')
        # Reuse the compatibility/shared-encoder checks without deleting other quantizations.
        mmproj_paths = [] if req.preserve_encoders else await asyncio.to_thread(_catalog_mmproj_paths, {'repo': ''}, paths)
        mmproj_paths = [path for path in mmproj_paths if not path.is_symlink() and _path_is_inside(path, MMPROJ_DIR)]
        removed = []
        removed_table = None
        try:
            for path in paths:
                model_id = hub_storage.model_id(path)
                if model_id in model_manager._loaded:
                    model_manager._loaded[model_id].unload_requested = True
                    await model_manager._kill_server(model_id)
                    model_manager._loaded.pop(model_id, None)
                # Retain the primary (and its catalog identity) if the table is locked.
                if owned_table and path == paths[0] and await asyncio.to_thread(_unlink_file_inside, owned_table, ENGRAM_DIR):
                    removed_table = owned_table.name
                if await asyncio.to_thread(_unlink_file_inside, path, MODELS_DIR):
                    removed.append(path.name)
                    def remove_records():
                        records = Models.get_all_models()
                        for record in records:
                            if record.id == model_id or record.base_model_id == model_id:
                                Models.delete_model_by_id(record.id)
                    await asyncio.to_thread(remove_records)
            if removed_table and removed_table not in removed:
                removed.append(removed_table)
            for path in mmproj_paths:
                await asyncio.to_thread(_unlink_file_inside, path, MMPROJ_DIR)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f'Nao foi possivel excluir o modelo: {exc}')
        finally:
            request.app.state.BASE_MODELS = None
        return {'removed_models': removed, 'removed_mmproj': [path.name for path in mmproj_paths]}


@router.post("/chat/completions")
async def local_chat_completion(request: Request):
    """
    OpenAI-compatible chat completion endpoint for local GGUF models.
    """
    body = await request.json()

    from neveai.utils.chat_hardware import chat_hardware, classify, leased_stream
    model_id = body.get("model", "")
    chat_hardware.check_model_switch(model_id)
    ticket = await chat_hardware.acquire(classify(model_id, True, {}, None, body.get("messages") or [], None))
    try:
        response = await _local_chat_completion(body)
        if isinstance(response, StreamingResponse):
            response = leased_stream(response, chat_hardware, ticket)
            ticket = None
        return response
    finally:
        if ticket is not None:
            chat_hardware.release(ticket)


async def _local_chat_completion(body):
    model_id = body.get("model", "")
    messages = body.get("messages", [])
    stream = body.get("stream", False)
    temperature = body.get("temperature", 0.7)
    top_p = body.get("top_p", 1.0)
    max_tokens = body.get("max_tokens", -1)  # -1 = unlimited (bounded by n_ctx)
    stop = body.get("stop", None)
    frequency_penalty = body.get("frequency_penalty", 0.0)
    presence_penalty = body.get("presence_penalty", 0.0)

    if not model_id.startswith("local/"):
        raise HTTPException(status_code=400, detail="Model ID must start with 'local/'")

    if not model_manager.is_model_loaded(model_id):
        raise HTTPException(
            status_code=400,
            detail=f"Model '{model_id}' is not loaded. Load it first via POST /llamacpp/models/load",
        )

    try:
        if stream:
            generator = await model_manager.chat_completion(
                model_id=model_id,
                messages=messages,
                stream=True,
                temperature=temperature,
                top_p=top_p,
                max_tokens=max_tokens,
                stop=stop,
                frequency_penalty=frequency_penalty,
                presence_penalty=presence_penalty,
            )
            return StreamingResponse(
                generator,
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                },
            )
        else:
            result = await model_manager.chat_completion(
                model_id=model_id,
                messages=messages,
                stream=False,
                temperature=temperature,
                top_p=top_p,
                max_tokens=max_tokens,
                stop=stop,
                frequency_penalty=frequency_penalty,
                presence_penalty=presence_penalty,
            )
            return result
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        log.error(f"Chat completion error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# Functions used by the model integration layer
# ---------------------------------------------------------------------------

async def get_all_models(request=None, user=None) -> dict:
    """
    Return all local GGUF models (loaded or not) in a format compatible with
    get_all_base_models(). Models will be auto-loaded when selected for chat.
    """
    all_models = model_manager.scan_models()
    return {
        "models": [
            {
                "id": m["id"],
                "name": local_model_display_name(m["id"].removeprefix("local/") + ".gguf"),
                "object": "model",
                "created": m["loaded_at"] or int(time.time()),
                "owned_by": "llamacpp",
                "connection_type": "local",
                "llamacpp": {
                    "filename": m["filename"],
                    "has_engram": m["has_engram"],
                    "engram_filename": m["engram_filename"],
                    "engram_mode": m["engram_mode"],
                    "engram_effective_mode": m["engram_effective_mode"],
                    "file_size": m["file_size"],
                    "file_size_human": m["file_size_human"],
                    "n_gpu_layers": m["n_gpu_layers"],
                    "n_ctx": m["n_ctx"],
                    "context_auto": m["context_auto"],
                    "is_loaded": m["is_loaded"],
                },
            }
            for m in all_models
        ]
    }


async def generate_chat_completion(
    request: Request,
    form_data: dict,
    user=None,
    bypass_filter: bool = False,
    bypass_system_prompt: bool = False,
):
    """
    Generate a chat completion for a local GGUF model.
    Called from utils/chat.py when owned_by == "llamacpp".
    """
    model_id = form_data.get("model", "")
    messages = form_data.get("messages", [])
    log.info(f"generate_chat_completion: requested model_id='{model_id}'")

    # Apply model system prompt and params from Model Editor (same as ollama/openai routers)
    metadata = form_data.pop("metadata", {})
    context_compaction = form_data.pop("context_compaction", False) is True
    model_info = Models.get_model_by_id(model_id)

    # Resolve custom model IDs to their base model ID (local/<stem>).
    # Custom models created in the workspace have their own ID (e.g. "my-model") but
    # reference the actual GGUF via base_model_id = "local/<stem>".  Without this
    # resolution the scan below would fail to find the file.
    if model_info and model_info.base_model_id and model_info.base_model_id.startswith("local/"):
        log.info(
            f"generate_chat_completion: resolving custom model '{model_id}' "
            f"→ base_model_id '{model_info.base_model_id}'"
        )
        model_id = model_info.base_model_id
    elif model_info:
        log.info(f"generate_chat_completion: model_info found, base_model_id='{model_info.base_model_id}', no resolution needed")
    else:
        log.info(f"generate_chat_completion: no model_info found for '{model_id}', using as-is")

    default_model_params = getattr(request.app.state.config, "DEFAULT_MODEL_PARAMS", None) or {}
    params = get_effective_model_params(model_info, default_model_params)
    if params:
        system = params.pop("system", None)
        form_data = apply_model_params_to_body_openai(params, form_data)
        if not bypass_system_prompt:
            form_data = apply_system_prompt_to_body(system, form_data, metadata, user)
        # Re-read messages after system prompt injection
        messages = form_data.get("messages", messages)

    # --- Thinking/Reasoning toggle ---
    reasoning_requested = any(
        key in form_data for key in ("reasoning_mode", "reasoning_extended", "reasoning_unlimited", "reasoning_maximum", "no_think")
    )
    requested_no_think = bool(form_data.pop("no_think", False))
    reasoning_mode = str(form_data.pop("reasoning_mode", "") or "").strip().lower()
    if reasoning_mode not in {"quick", "reasoning"}:
        reasoning_mode = "quick" if requested_no_think else "reasoning"
    requested_quick = reasoning_mode == "quick"
    reasoning_extended = form_data.pop("reasoning_extended", None)
    reasoning_unlimited_value = form_data.pop("reasoning_unlimited", False)
    reasoning_unlimited = reasoning_unlimited_value is True or str(reasoning_unlimited_value).lower() == "true"
    reasoning_maximum = str(form_data.pop("reasoning_maximum", False)).lower() == "true"
    thinking_budget_tokens = None
    reasoning_extended_enabled = False
    if reasoning_extended is not None:
        reasoning_extended_enabled = not (
            reasoning_extended is False
            or str(reasoning_extended).lower() == "false"
        )
    no_think = False
    reasoning_effort = None

    stream = form_data.get("stream", False)
    temperature = form_data.get("temperature", 0.7)
    top_p = form_data.get("top_p", 1.0)
    top_k = form_data.get("top_k", 0)
    min_p = form_data.get("min_p", 0.0)
    max_tokens = form_data.get("max_tokens", -1)  # -1 = unlimited (bounded by n_ctx)
    stop = form_data.get("stop", None)
    frequency_penalty = form_data.get("frequency_penalty", 0.0)
    presence_penalty = form_data.get("presence_penalty", 0.0)
    repeat_penalty = form_data.get("repeat_penalty", 1.0)
    seed = form_data.get("seed", None)
    mirostat = form_data.get("mirostat", 0)
    mirostat_eta = form_data.get("mirostat_eta", 0.1)
    mirostat_tau = form_data.get("mirostat_tau", 5.0)
    xtc_threshold = form_data.get("xtc_threshold", None)
    xtc_probability = form_data.get("xtc_probability", None)
    dry_multiplier = form_data.get("dry_multiplier", None)
    dry_allowed_length = form_data.get("dry_allowed_length", None)
    dry_base = form_data.get("dry_base", None)
    response_format = form_data.get("response_format", None)

    model_filename = None
    for m in model_manager.scan_models():
        if m["id"] == model_id:
            model_filename = m["filename"]
            break

    if not model_filename:
        raise HTTPException(
            status_code=404,
            detail=f"Model '{model_id}' not found in models directory.",
        )

    has_image_input = _messages_have_images(messages)

    if not model_manager.is_model_loaded(model_id):
        # Model is NOT loaded — return an error so the frontend can ask the user.
        currently_loaded = list(model_manager._loaded.keys())
        log.warning(
            f"generate_chat_completion: model '{model_id}' is NOT loaded. "
            f"Currently loaded: {currently_loaded}. Returning 409."
        )
        raise HTTPException(
            status_code=409,
            detail=f"O modelo '{model_id}' não está carregado. Carregue-o pelo seletor de modelos antes de enviar a mensagem.",
        )
    else:
        loaded_info = model_manager._loaded.get(model_id)
        if has_image_input and loaded_info and not loaded_info.mmproj_filename:
            mmproj = model_manager.auto_detect_mmproj(model_filename)
            if mmproj:
                log.info(
                    f"Reloading model {model_id} with mmproj={mmproj} due to image input"
                )
                try:
                    await model_manager.load_model(
                        filename=model_filename,
                        n_gpu_layers=loaded_info.n_gpu_layers,
                        n_ctx=loaded_info.n_ctx,
                        mmproj_filename=mmproj,
                        cache_type=loaded_info.cache_type,
                        engram_mode=loaded_info.engram_mode or "auto",
                        speculative_decoding=loaded_info.speculative_decoding,
                        token_prediction=loaded_info.token_prediction,
                        prioritize_gpu=loaded_info.prioritize_gpu,
                    )
                except Exception as e:
                    log.error(
                        f"Failed to reload model {model_id} with mmproj={mmproj}: {e}"
                    )

    if reasoning_requested:
        reasoning_control = await model_manager.get_reasoning_control(model_id)
        no_think, thinking_budget_tokens, reasoning_effort = _resolve_reasoning_settings(
            reasoning_control,
            reasoning_mode,
            reasoning_extended_enabled if reasoning_extended is not None else None,
            reasoning_unlimited,
            reasoning_maximum,
        )

    # Preserve the legacy marker so the response middleware also removes any
    # reasoning text that a non-effort template emits despite being disabled.
    if no_think:
        form_data["no_think"] = True

    if reasoning_effort:
        log.info(
            "generate_chat_completion: reasoning effort=%s for model %s",
            reasoning_effort,
            model_id,
        )

    compaction_unsafe = (
        form_data.get("continue_response") or metadata.get("continue_response")
        or form_data.get("tools") or response_format or metadata.get("files")
        or metadata.get("tool_ids")
        or any((metadata.get("features") or {}).get(key) for key in (
            "web_search", "deep_search", "file_generation", "code_execution",
            "stable_diffusion", "video_generation", "music_generation",
        ))
    )
    if context_compaction and not compaction_unsafe:
        from neveai.utils.context_compaction import context_compactor

        loaded = model_manager._loaded.get(model_id)
        client = _get_http_client(model_manager._ports[model_id])
        template_options = {}
        if getattr(loaded, "reasoning_control", None) in {"inkling_effort", "mistral_effort", "glm_effort"} and reasoning_effort:
            template_options["reasoning_effort"] = reasoning_effort
        elif no_think:
            template_options["enable_thinking"] = False
        elif reasoning_effort:
            template_options["reasoning_effort"] = reasoning_effort

        async def count_context(items):
            response = await client.post("/apply-template", json={
                "messages": items, "add_generation_prompt": True,
                "chat_template_kwargs": template_options,
            }, timeout=10)
            response.raise_for_status()
            prompt = response.json()["prompt"]
            response = await client.post("/tokenize", json={
                "content": prompt, "add_special": True, "parse_special": True,
            }, timeout=10)
            response.raise_for_status()
            return len(response.json()["tokens"])

        async def summarize_context(items, budget):
            control = await model_manager.get_reasoning_control(model_id)
            summary_no_think, summary_budget, summary_effort = _resolve_reasoning_settings(control, "quick", False, False)
            result = await model_manager.chat_completion(
                model_id=model_id, messages=items, stream=False,
                temperature=0, seed=0, max_tokens=budget,
                no_think=summary_no_think, thinking_budget_tokens=summary_budget,
                reasoning_effort=summary_effort,
            )
            choice = result["choices"][0]
            return choice["message"].get("content") if choice.get("finish_reason") == "stop" else None

        messages = await context_compactor.compact(
            messages, context_window=getattr(loaded, "n_ctx", None),
            scope=f"{getattr(user, 'id', '')}:{metadata.get('chat_id', '')}:{model_id}:{getattr(loaded, 'loaded_at', '')}:{getattr(loaded, 'n_ctx', '')}:{template_options}",
            count=count_context, summarize=summarize_context,
        )

    if stream:
        generator = await model_manager.chat_completion(
            model_id=model_id,
            messages=messages,
            stream=True,
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            min_p=min_p,
            max_tokens=max_tokens,
            stop=stop,
            frequency_penalty=frequency_penalty,
            presence_penalty=presence_penalty,
            repeat_penalty=repeat_penalty,
            seed=seed,
            mirostat=mirostat,
            mirostat_eta=mirostat_eta,
            mirostat_tau=mirostat_tau,
            xtc_threshold=xtc_threshold,
            xtc_probability=xtc_probability,
            dry_multiplier=dry_multiplier,
            dry_allowed_length=dry_allowed_length,
            dry_base=dry_base,
            no_think=no_think,
            thinking_budget_tokens=thinking_budget_tokens,
            reasoning_effort=reasoning_effort,
            response_format=response_format,
        )
        return StreamingResponse(
            generator,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
    else:
        result = await model_manager.chat_completion(
            model_id=model_id,
            messages=messages,
            stream=False,
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            min_p=min_p,
            max_tokens=max_tokens,
            stop=stop,
            frequency_penalty=frequency_penalty,
            presence_penalty=presence_penalty,
            repeat_penalty=repeat_penalty,
            seed=seed,
            mirostat=mirostat,
            mirostat_eta=mirostat_eta,
            mirostat_tau=mirostat_tau,
            xtc_threshold=xtc_threshold,
            xtc_probability=xtc_probability,
            dry_multiplier=dry_multiplier,
            dry_allowed_length=dry_allowed_length,
            dry_base=dry_base,
            no_think=no_think,
            thinking_budget_tokens=thinking_budget_tokens,
            reasoning_effort=reasoning_effort,
            response_format=response_format,
        )
        return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _human_size(nbytes: int) -> str:
    """Convert bytes to human-readable string."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(nbytes) < 1024:
            return f"{nbytes:.1f} {unit}"
        nbytes /= 1024
    return f"{nbytes:.1f} PB"


# ---------------------------------------------------------------------------
# Hugging Face download — Neve catalog
# ---------------------------------------------------------------------------

import uuid
import threading
import weakref

NEVE_CATALOG_DEFAULTS_VERSION = 2
NEVE_DOWNLOAD_USER_ID = "neve-download"

NEVE_DEFAULT_CAPABILITIES = {
    "file_context": True,
    "vision": True,
    "file_upload": True,
    "web_search": True,
    "code_interpreter": True,
    "citations": True,
    "status_updates": True,
    "builtin_tools": True,
    "toggle_reasoning": True,
}


NEVE_CATALOG = [
    {
        "id": "neve-sense",
        "name": "Neve Sense",
        "repo": "NeveAI/Neve-Sense-2-20B-GGUF",
        "hardware_label": "12 GB",
        "hardware_kind": "gpu",
        "size_label": "11.1 GB",
        "profile_image_url": "/static/logo.png",
        "description": "Modelo de análise e resumo para documentos complexos.",
        "params": {"temperature": 0.3, "min_p": 0.1},
        "default_feature_ids": [],
    },
    {
        "id": "neve-strata-s",
        "name": "Neve Strata S",
        "repo": "NeveAI/Neve-Strata-S3-9B-MTP-GGUF",
        "hardware_label": "6 GB",
        "hardware_kind": "gpu",
        "size_label": "5.7 GB",
        "profile_image_url": "/static/logo.png",
        "description": "Modelo de programação e raciocínio para execução em escala.",
        "params": {"temperature": 0.4, "min_p": 0.1},
        "default_feature_ids": ["code_execution"],
    },
    {
        "id": "neve-strata-x",
        "name": "Neve Strata",
        "repo": "NeveAI/Neve-Strata-X2-35B-GGUF",
        "hardware_label": "16 GB",
        "hardware_kind": "gpu",
        "size_label": "18.2 GB",
        "profile_image_url": "/static/logo.png",
        "description": "Modelo de programação e raciocínio para arquiteturas complexas.",
        "params": {"temperature": 0.6, "min_p": 0.1},
        "default_feature_ids": ["code_execution"],
    },
    {
        "id": "neve-muse",
        "name": "Neve Muse",
        "repo": "NeveAI/Neve-Muse-5-12B-GGUF",
        "hardware_label": "12 GB",
        "hardware_kind": "gpu",
        "size_label": "12.1 GB",
        "profile_image_url": "/static/logo.png",
        "description": "Modelo de conversação para simulação de interações humanas.",
        "params": {
            "temperature": 0.75,
            "min_p": 0.1,
            "dry_multiplier": 0.9,
            "dry_allowed_length": 2,
        },
        "default_feature_ids": [],
    },
    {
        "id": "neve-cascade-x",
        "name": "Neve Cascade",
        "repo": "NeveAI/Neve-Cascade-5-1B-QAT-GGUF",
        "hardware_label": "CPU",
        "hardware_kind": "cpu",
        "size_label": "0.6 GB",
        "profile_image_url": "/static/logo.png",
        "description": "Modelo de baixo consumo para hardware limitado.",
        "params": {
            "temperature": 0.25,
            "min_p": 0.1,
            "dry_multiplier": 0.2,
            "dry_allowed_length": 4,
        },
        "default_feature_ids": [],
    },
]

# In-memory task registry: { task_id: { status, progress, total, downloaded, message, files: [...] } }
_DOWNLOAD_TASKS_LOCK = threading.Lock()
_DOWNLOAD_MODEL_LOCKS = weakref.WeakValueDictionary()
_DOWNLOAD_MODEL_LOCKS_LOCK = threading.Lock()
_DOWNLOAD_ACTIVE_STATUSES = {"queued", "resolving", "downloading", "cancelling", "pausing"}
_DOWNLOAD_RUNNERS: dict[str, asyncio.Task] = {}


def _launch_download(task_id, coroutine):
    task = asyncio.create_task(coroutine)
    _DOWNLOAD_RUNNERS[task_id] = task

    def finished(result):
        _DOWNLOAD_RUNNERS.pop(task_id, None)
        if not result.cancelled() and result.exception():
            log.error("Download worker failed: %s", result.exception())
            _set_task(task_id, status="error", error=str(result.exception()), resume_available=True)
        elif result.cancelled() and _get_task(task_id).get("status") in _DOWNLOAD_ACTIVE_STATUSES:
            _set_task(task_id, status="paused" if _get_task(task_id).get("pause_requested") else "cancelled")

    task.add_done_callback(finished)
    return task


def _retire_paused_downloads(model_id):
    with _DOWNLOAD_TASKS_LOCK:
        paused = [task_id for task_id, task in _DOWNLOAD_TASKS.items()
                  if task.get("model_id") == model_id and task.get("status") == "paused"]
    for task_id in paused:
        _set_task(task_id, status="resumed")
NEVE_DOWNLOAD_STATE_DIR = DATA_DIR / "downloads"
NEVE_DOWNLOAD_STATE_PATH = NEVE_DOWNLOAD_STATE_DIR / "neve_catalog_downloads.json"
NEVE_DOWNLOAD_STATE_TMP_PATH = NEVE_DOWNLOAD_STATE_DIR / "neve_catalog_downloads.json.tmp"
NEVE_DOWNLOAD_PERSIST_INTERVAL = 1.0
NEVE_DOWNLOAD_CHUNK_SIZE = 8 * 1024 * 1024
NEVE_DOWNLOAD_PROGRESS_INTERVAL = 0.25
NEVE_DOWNLOAD_PROGRESS_BYTES = 8 * 1024 * 1024
NEVE_DOWNLOAD_XET_MIN_SIZE = 64 * 1024 * 1024
NEVE_DOWNLOAD_HEADERS = {
    "User-Agent": "NeveAI/1.0",
    "Accept-Encoding": "identity",
}
_DOWNLOAD_LAST_PERSIST = 0.0
_DOWNLOAD_PERSIST_LOCK = threading.Lock()
_DOWNLOAD_HISTORY_LIMIT = 64


class _DownloadCancelled(Exception):
    pass


def _prune_download_history(tasks):
    if len(tasks) <= _DOWNLOAD_HISTORY_LIMIT:
        return
    terminal = [key for key, task in tasks.items()
                if task.get("status") in {"completed", "cancelled", "resumed"}
                or (task.get("status") == "error" and not task.get("resume_available"))]
    if len(terminal) > _DOWNLOAD_HISTORY_LIMIT:
        terminal.sort(key=lambda key: tasks[key].get("finished_at", 0))
        for key in terminal[:-_DOWNLOAD_HISTORY_LIMIT]:
            del tasks[key]


def _write_download_snapshot(snapshot):
    NEVE_DOWNLOAD_STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(NEVE_DOWNLOAD_STATE_TMP_PATH, "w", encoding="utf-8") as f:
        json.dump({"tasks": snapshot, "updated_at": time.time()}, f, ensure_ascii=False)
    NEVE_DOWNLOAD_STATE_TMP_PATH.replace(NEVE_DOWNLOAD_STATE_PATH)


def _load_persisted_download_tasks() -> dict:
    try:
        if not NEVE_DOWNLOAD_STATE_PATH.exists():
            return {}
        with open(NEVE_DOWNLOAD_STATE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        tasks = data.get("tasks") if isinstance(data, dict) else None
        if not isinstance(tasks, dict):
            return {}

        recovered = {}
        for task_id, task in tasks.items():
            if not isinstance(task, dict):
                continue
            task = {**task, "task_id": task_id}
            if task.get("status") in _DOWNLOAD_ACTIVE_STATUSES:
                task.update(
                    {
                        "status": "error",
                        "error": "Download interrompido. Clique em Baixar novamente para continuar.",
                        "message": "Download interrompido",
                        "resume_available": True,
                        "cancel_requested": False,
                    }
                )
            recovered[task_id] = task
        _prune_download_history(recovered)
        if len(recovered) < len(tasks):
            try:
                _write_download_snapshot(recovered)
            except OSError:
                log.exception("Could not compact existing download history")
        return recovered
    except Exception:
        log.exception("Failed to load persisted Neve download state")
        return {}


def _persist_download_tasks(force=False):
    global _DOWNLOAD_LAST_PERSIST
    with _DOWNLOAD_PERSIST_LOCK:
        now = time.monotonic()
        if not force and now - _DOWNLOAD_LAST_PERSIST < NEVE_DOWNLOAD_PERSIST_INTERVAL:
            return
        with _DOWNLOAD_TASKS_LOCK:
            _prune_download_history(_DOWNLOAD_TASKS)
            snapshot = {key: dict(task) for key, task in _DOWNLOAD_TASKS.items()}
        try:
            _write_download_snapshot(snapshot)
            _DOWNLOAD_LAST_PERSIST = now
        except Exception:
            log.exception("Failed to persist Neve download state")


_DOWNLOAD_TASKS: dict = _load_persisted_download_tasks()


def _migrate_idle_inventory():
    # Another backend may still own an mmap, including its separate --ple table.
    try:
        for proc in psutil.process_iter(['name']):
            name = proc.info.get('name')
            if not name or 'llama-server' in name.lower().replace('_', '-'):
                return
        engram.migrate_inventory(MODELS_DIR)
        migrate_download_history(MODELS_DIR, _DOWNLOAD_TASKS.values())
    except (psutil.Error, OSError) as exc:
        log.warning('Local inventory migration deferred: %s', exc)


_migrate_idle_inventory()


def _get_model_download_lock(model_id: str) -> asyncio.Lock:
    with _DOWNLOAD_MODEL_LOCKS_LOCK:
        lock = _DOWNLOAD_MODEL_LOCKS.get(model_id)
        if lock is None:
            lock = asyncio.Lock()
            _DOWNLOAD_MODEL_LOCKS[model_id] = lock
        return lock


def _set_task(task_id: str, **fields):
    with _DOWNLOAD_TASKS_LOCK:
        task = _DOWNLOAD_TASKS.setdefault(task_id, {"task_id": task_id})
        force_persist = any(key in fields and fields[key] != task.get(key)
                            for key in ("status", "target_paths", "tmp_paths", "current_tmp_path", "current_dest_path"))
        if fields.get("status") in {"completed", "cancelled", "resumed", "error"}:
            fields["finished_at"] = time.time()
        task.update(fields)
    _persist_download_tasks(force=force_persist)


def _get_task(task_id: str) -> dict:
    with _DOWNLOAD_TASKS_LOCK:
        task = dict(_DOWNLOAD_TASKS.get(task_id, {}))
        if task:
            task["task_id"] = task_id
        return task


def _find_active_download(model_id: Optional[str] = None) -> Optional[tuple[str, dict]]:
    with _DOWNLOAD_TASKS_LOCK:
        for task_id, task in _DOWNLOAD_TASKS.items():
            if task.get("status") not in _DOWNLOAD_ACTIVE_STATUSES:
                continue
            if model_id is not None and task.get("model_id") != model_id:
                continue
            return task_id, {**task, "task_id": task_id}
    return None


def _is_download_cancel_requested(task_id: str) -> bool:
    with _DOWNLOAD_TASKS_LOCK:
        return bool(_DOWNLOAD_TASKS.get(task_id, {}).get("cancel_requested"))


def _raise_if_download_cancelled(task_id: str):
    if _is_download_cancel_requested(task_id):
        raise _DownloadCancelled()


def _cleanup_download_artifacts(task_id: str):
    task = _get_task(task_id)
    paths: set[Path] = set()

    for key in ("current_tmp_path", "current_dest_path"):
        value = task.get(key)
        if value:
            paths.add(Path(value))

    for key in ("tmp_paths", "target_paths", "downloaded_paths"):
        for value in task.get(key, []) or []:
            if value:
                path = Path(value)
                paths.add(path)
                paths.add(path.with_suffix(path.suffix + ".part"))

    for path in paths:
        try:
            if path.is_file():
                path.unlink()
        except Exception:
            log.warning("Failed to remove partial Neve download artifact: %s", path)


def _catalog_entry(model_id: str) -> Optional[dict]:
    return next((m for m in NEVE_CATALOG if m["id"] == model_id), None)


def get_catalog_profile_image_url(meta: Optional[dict] = None) -> Optional[str]:
    meta = meta or {}
    catalog_id = meta.get("neve_catalog_id")
    if not catalog_id:
        return None

    entry = _catalog_entry(catalog_id)
    if not entry:
        return None

    return entry.get("profile_image_url")


def _catalog_model_id(repo_filename: str) -> str:
    return hub_storage.model_id(MODELS_DIR / repo_filename)


def _catalog_owned_files(entry):
    files = {_catalog_model_id(p.name): p.name for p in MODELS_DIR.glob('*.gguf') if engram.regular(p)}
    return {files[row.id] for row in Models.get_models_by_ids(list(files)) if row.meta
            and getattr(row.meta, 'managed_by', None) == 'neve_download'
            and getattr(row.meta, 'neve_catalog_repo', None) == entry['repo']
            and getattr(row.meta, 'neve_catalog_id', None) == entry['id']}


def _catalog_model_form(entry: dict, repo_filename: str) -> ModelForm:
    default_feature_ids = [
        feature_id
        for feature_id in entry.get("default_feature_ids", [])
        if feature_id != "toggle_reasoning"
    ]
    capabilities = {
        **NEVE_DEFAULT_CAPABILITIES,
        "toggle_reasoning": True,
    }

    meta = {
        "profile_image_url": entry.get("profile_image_url", "/static/favicon.png"),
        "description": entry.get("description"),
        "capabilities": capabilities,
        "neve_catalog_id": entry["id"],
        "neve_catalog_repo": entry["repo"],
        "neve_catalog_defaults_version": NEVE_CATALOG_DEFAULTS_VERSION,
        "neve_catalog_profile_image_locked": True,
        "neve_catalog_identity_locked": True,
        "managed_by": "neve_download",
    }

    if default_feature_ids:
        meta["defaultFeatureIds"] = default_feature_ids

    return ModelForm(
        id=_catalog_model_id(repo_filename),
        base_model_id=None,
        name=entry["name"],
        params=entry.get("params", {}),
        meta=meta,
        is_active=True,
    )


def _apply_catalog_model_defaults(entry: dict, repo_filename: str) -> str:
    local_model_id = _catalog_model_id(repo_filename)
    existing_model = Models.get_model_by_id(local_model_id)
    form = _catalog_model_form(entry, repo_filename)

    if existing_model:
        existing_meta = existing_model.meta.model_dump() if existing_model.meta else {}
        is_catalog_managed = (
            existing_meta.get("managed_by") == "neve_download"
            and existing_meta.get("neve_catalog_id") == entry["id"]
        )

        if not is_catalog_managed:
            log.info(
                "Skipping Neve catalog defaults for %s because an existing custom model is not catalog-managed",
                local_model_id,
            )
            return "skipped_existing_customization"

        updated_model = Models.update_model_by_id(local_model_id, form)
        return "updated" if updated_model else "failed"

    created_model = Models.insert_new_model(form, NEVE_DOWNLOAD_USER_ID)
    return "created" if created_model else "failed"


def _is_installed(repo_filename: str) -> bool:
    return (MODELS_DIR / repo_filename).exists()


def _catalog_repo_short(entry: dict) -> str:
    return entry["repo"].split("/")[-1].lower().replace("-gguf", "")


def _catalog_mmproj_paths(entry: dict, main_paths: list[Path]) -> list[Path]:
    if not main_paths:
        return []

    repo_short = _catalog_repo_short(entry)
    main_path_set = {path.resolve() for path in main_paths}
    try:
        other_model_paths = [
            path
            for path in MODELS_DIR.glob("*.gguf")
            if path.is_file() and path.resolve() not in main_path_set
        ]
    except Exception:
        other_model_paths = []

    mmproj_paths: list[Path] = []
    try:
        for path in MMPROJ_DIR.iterdir():
            if not path.is_file() or path.suffix.lower() not in (".gguf", ".mmproj"):
                continue

            matches_this_model = (bool(repo_short) and repo_short in path.name.lower()) or any(
                _mmproj_compatible(hub_storage.logical_name(main_path), path.name) for main_path in main_paths
            )
            if not matches_this_model:
                continue

            used_by_other_model = any(
                _mmproj_compatible(hub_storage.logical_name(other_path), path.name) for other_path in other_model_paths
            )
            if not used_by_other_model:
                mmproj_paths.append(path)
    except Exception:
        log.exception("Failed to scan installed Neve mmproj files for %s", entry.get("id"))

    return mmproj_paths


def _path_is_inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _unlink_file_inside(path: Path, root: Path) -> bool:
    if not _path_is_inside(path, root):
        raise ValueError(f"Refusing to remove file outside {root}: {path}")
    if not path.is_file():
        return False
    path.unlink()
    return True


def _hf_file_size(file_info: dict) -> int:
    try:
        return int((file_info.get("lfs") or {}).get("size") or file_info.get("size") or 0)
    except Exception:
        return 0


def _hf_file_sha256(file_info: dict) -> Optional[str]:
    for value in ((file_info.get("lfs") or {}).get("oid"), file_info.get("oid")):
        if isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{64}", value):
            return value.lower()
    return None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_content_range_total(value: Optional[str]) -> int:
    if not value:
        return 0
    match = re.search(r"/(\d+)$", value)
    return int(match.group(1)) if match else 0


_HF_XET_DOWNLOAD_WORKER = r"""
import sys
from huggingface_hub import hf_hub_download
from tqdm.auto import tqdm

repo_id, repo_path, local_root, user_agent = sys.argv[1:5]

class Progress(tqdm):
    def __init__(self, *args, **kwargs):
        kwargs["disable"] = True
        super().__init__(*args, **kwargs)
        self.n = 0
        self.transfer_n = 0

    def report(self):
        print(f"NEVE_XET_PROGRESS:{max(int(self.n), self.transfer_n)}", flush=True)

    def update(self, n=1):
        self.n += n
        self.report()
        return True

    def update_transfer(self, n=1):
        self.transfer_n += n
        self.report()
        return True

    def set_postfix_str(self, *args, **kwargs):
        return None

    def set_transfer_postfix_str(self, *args, **kwargs):
        return None

    def close(self):
        return None

path = hf_hub_download(
    repo_id=repo_id,
    filename=repo_path,
    local_dir=local_root,
    user_agent=user_agent,
    tqdm_class=Progress,
)
print(f"NEVE_XET_DONE:{path}", flush=True)
"""


async def _terminate_xet_process(process: asyncio.subprocess.Process):
    if process.returncode is not None:
        return
    try:
        process.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(process.wait(), timeout=2.0)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()


def _cleanup_new_xet_incomplete_files(local_root: Path, existing: set[Path]):
    cache_dir = local_root / ".cache" / "huggingface" / "download"
    if not cache_dir.is_dir():
        return
    for path in cache_dir.rglob("*.incomplete"):
        if path in existing:
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.warning("Failed to remove interrupted hf-xet file: %s", path)


async def _xet_download_file(
    task_id: str,
    repo_id: str,
    repo_path: str,
    dest_path: Path,
    file_index: int,
    file_total: int,
    expected_size: int,
) -> bool:
    """Download through Hugging Face Xet. Return False when fallback is needed."""
    if expected_size < NEVE_DOWNLOAD_XET_MIN_SIZE:
        return False

    try:
        __import__("hf_xet")
        __import__("huggingface_hub")
    except ImportError:
        return False

    repo_parts = Path(repo_path).parts
    local_root = dest_path
    for _ in repo_parts:
        local_root = local_root.parent

    _set_task(
        task_id,
        status="downloading",
        current_file=repo_path,
        file_index=file_index,
        file_total=file_total,
        downloaded=0,
        total=expected_size,
        progress=0.0,
        current_tmp_path=None,
        current_dest_path=str(dest_path),
        resumed=False,
        transfer_backend="xet",
    )
    cache_dir = local_root / ".cache" / "huggingface" / "download"
    existing_incomplete = set(cache_dir.rglob("*.incomplete")) if cache_dir.is_dir() else set()
    process = None
    output_lines: list[str] = []
    try:
        executable = sys.executable
        worker_env = None
        if sys.platform == "win32" and sys.prefix != sys.base_prefix:
            import os

            native = getattr(sys, "_base_executable", None)
            if native and Path(native).is_file():
                # The Windows venv redirector starts a second process. Track the
                # actual interpreter so cancellation waits for the file owner.
                executable = native
                worker_env = {**os.environ, "__PYVENV_LAUNCHER__": sys.executable}
        spawning = asyncio.create_task(asyncio.create_subprocess_exec(
            executable,
            "-I",
            "-c",
            _HF_XET_DOWNLOAD_WORKER,
            repo_id,
            repo_path,
            str(local_root),
            NEVE_DOWNLOAD_HEADERS["User-Agent"],
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=worker_env,
        ))
        try:
            process = await asyncio.shield(spawning)
        except asyncio.CancelledError:
            process = await spawning
            raise
        last_progress_update = time.monotonic()
        last_progress_bytes = 0
        downloaded_path = None

        while True:
            if asyncio.current_task().cancelling():
                raise asyncio.CancelledError()
            if _is_download_cancel_requested(task_id):
                await _terminate_xet_process(process)
                raise _DownloadCancelled()

            try:
                line_bytes = await asyncio.wait_for(process.stdout.readline(), timeout=0.1)
            except asyncio.TimeoutError:
                if process.returncode is not None:
                    break
                continue

            if not line_bytes:
                if process.returncode is not None:
                    break
                await asyncio.sleep(0)
                continue

            line = line_bytes.decode("utf-8", errors="replace").strip()
            if line.startswith("NEVE_XET_PROGRESS:"):
                try:
                    downloaded = min(int(line.rsplit(":", 1)[1]), expected_size)
                except (TypeError, ValueError):
                    continue
                now = time.monotonic()
                if (
                    now - last_progress_update >= NEVE_DOWNLOAD_PROGRESS_INTERVAL
                    or downloaded - last_progress_bytes >= NEVE_DOWNLOAD_PROGRESS_BYTES
                ):
                    _set_task(
                        task_id,
                        downloaded=downloaded,
                        total=expected_size,
                        progress=(downloaded / expected_size) if expected_size > 0 else 0.0,
                    )
                    last_progress_update = now
                    last_progress_bytes = downloaded
            elif line.startswith("NEVE_XET_DONE:"):
                downloaded_path = Path(line.removeprefix("NEVE_XET_DONE:"))
            elif line:
                output_lines.append(line)

        return_code = await process.wait()
        _raise_if_download_cancelled(task_id)
        if return_code != 0:
            details = " | ".join(output_lines[-4:])
            raise RuntimeError(f"hf-xet terminou com codigo {return_code}: {details}")
        if downloaded_path is None:
            raise RuntimeError("hf-xet nao informou o arquivo concluido")
        if downloaded_path.resolve() != dest_path.resolve():
            raise RuntimeError(f"Destino inesperado retornado pelo Hugging Face: {downloaded_path}")
        return dest_path.is_file()
    except asyncio.CancelledError:
        if process is not None:
            await _terminate_xet_process(process)
        if _get_task(task_id).get("cancel_requested") and not _get_task(task_id).get("pause_requested"):
            _cleanup_new_xet_incomplete_files(local_root, existing_incomplete)
        raise
    except _DownloadCancelled:
        if process is not None:
            await _terminate_xet_process(process)
        _cleanup_new_xet_incomplete_files(local_root, existing_incomplete)
        raise
    except Exception:
        if process is not None:
            await _terminate_xet_process(process)
        _cleanup_new_xet_incomplete_files(local_root, existing_incomplete)
        if _is_download_cancel_requested(task_id):
            raise _DownloadCancelled()
        log.warning(
            "hf-xet failed for %s/%s; falling back to resumable HTTP",
            repo_id,
            repo_path,
            exc_info=True,
        )
        return False


async def _stream_download_file(
    task_id: str,
    repo_id: str,
    repo_path: str,
    dest_path: Path,
    file_index: int,
    file_total: int,
    expected_size: int = 0,
    expected_sha256: Optional[str] = None,
):
    """Stream a single file from HF to disk, updating task progress."""
    url = f"https://huggingface.co/{repo_id}/resolve/main/{repo_path}"
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".part")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    _raise_if_download_cancelled(task_id)

    if dest_path.exists():
        current_size = dest_path.stat().st_size
        size_ok = expected_size <= 0 or current_size == expected_size
        checksum_ok = not expected_sha256 or _sha256_file(dest_path) == expected_sha256
        if size_ok and checksum_ok:
            task = _get_task(task_id)
            downloaded_paths = list(task.get("downloaded_paths", []) or [])
            if str(dest_path) not in downloaded_paths:
                downloaded_paths.append(str(dest_path))
            _set_task(
                task_id,
                status="downloading",
                current_file=repo_path,
                file_index=file_index,
                file_total=file_total,
                downloaded=current_size,
                total=expected_size or current_size,
                progress=1.0,
                downloaded_paths=downloaded_paths,
                resumed=False,
                verified=True,
                checksum=expected_sha256,
            )
            return
        dest_path.unlink()

    used_xet = False
    if not tmp_path.exists():
        used_xet = await _xet_download_file(
            task_id,
            repo_id,
            repo_path,
            dest_path,
            file_index,
            file_total,
            expected_size,
        )

    if used_xet:
        _raise_if_download_cancelled(task_id)
        if expected_size > 0 and dest_path.stat().st_size != expected_size:
            dest_path.unlink(missing_ok=True)
            raise RuntimeError(
                f"Tamanho inválido para {repo_path}: "
                f"{dest_path.stat().st_size if dest_path.exists() else 0} de {expected_size} bytes"
            )
        actual_sha256 = _sha256_file(dest_path) if expected_sha256 else None
        if expected_sha256 and actual_sha256 != expected_sha256:
            dest_path.unlink(missing_ok=True)
            raise RuntimeError(f"Checksum inválido para {repo_path}")
        task = _get_task(task_id)
        downloaded_paths = list(task.get("downloaded_paths", []) or [])
        if str(dest_path) not in downloaded_paths:
            downloaded_paths.append(str(dest_path))
        _set_task(
            task_id,
            downloaded_paths=downloaded_paths,
            verified=True,
            checksum=actual_sha256 or expected_sha256,
            downloaded=expected_size or dest_path.stat().st_size,
            total=expected_size or dest_path.stat().st_size,
            progress=1.0,
        )
        return

    async with httpx.AsyncClient(timeout=None, follow_redirects=True) as client:
        resume_from = tmp_path.stat().st_size if tmp_path.exists() else 0
        if expected_size > 0 and resume_from > expected_size:
            tmp_path.unlink()
            resume_from = 0

        headers = dict(NEVE_DOWNLOAD_HEADERS)
        if resume_from > 0:
            headers["Range"] = f"bytes={resume_from}-"
        async with client.stream("GET", url, headers=headers) as r:
            if resume_from > 0 and r.status_code == 416 and expected_size and resume_from == expected_size:
                actual_sha256 = _sha256_file(tmp_path) if expected_sha256 else None
                if expected_sha256 and actual_sha256 != expected_sha256:
                    tmp_path.unlink()
                    raise RuntimeError(f"Checksum inválido para {repo_path}")
                tmp_path.replace(dest_path)
                task = _get_task(task_id)
                downloaded_paths = list(task.get("downloaded_paths", []) or [])
                if str(dest_path) not in downloaded_paths:
                    downloaded_paths.append(str(dest_path))
                _set_task(
                    task_id,
                    downloaded_paths=downloaded_paths,
                    verified=True,
                    checksum=actual_sha256 or expected_sha256,
                    downloaded=expected_size,
                    total=expected_size,
                    progress=1.0,
                )
                return

            r.raise_for_status()
            if resume_from > 0 and r.status_code != 206:
                resume_from = 0

            content_length = int(r.headers.get("content-length", 0))
            range_total = _parse_content_range_total(r.headers.get("content-range"))
            total = expected_size or range_total or (resume_from + content_length)
            downloaded = resume_from
            last_progress_update = time.monotonic()
            last_progress_bytes = downloaded
            file_mode = "ab" if resume_from > 0 else "wb"
            _set_task(
                task_id,
                status="downloading",
                current_file=repo_path,
                file_index=file_index,
                file_total=file_total,
                downloaded=downloaded,
                total=total,
                progress=(downloaded / total) if total > 0 else 0.0,
                current_tmp_path=str(tmp_path),
                current_dest_path=str(dest_path),
                resumed=resume_from > 0,
                expected_checksum=expected_sha256,
                transfer_backend="http",
            )
            with open(tmp_path, file_mode) as f:
                async for chunk in r.aiter_bytes(chunk_size=NEVE_DOWNLOAD_CHUNK_SIZE):
                    _raise_if_download_cancelled(task_id)
                    if not chunk:
                        continue
                    f.write(chunk)
                    downloaded += len(chunk)
                    now = time.monotonic()
                    should_update_progress = (
                        now - last_progress_update >= NEVE_DOWNLOAD_PROGRESS_INTERVAL
                        or downloaded - last_progress_bytes >= NEVE_DOWNLOAD_PROGRESS_BYTES
                        or (total > 0 and downloaded >= total)
                    )
                    if should_update_progress:
                        progress = (downloaded / total) if total > 0 else 0.0
                        _set_task(
                            task_id,
                            downloaded=downloaded,
                            total=total,
                            progress=progress,
                        )
                        last_progress_update = now
                        last_progress_bytes = downloaded
            _set_task(
                task_id,
                downloaded=downloaded,
                total=total,
                progress=(downloaded / total) if total > 0 else 0.0,
            )
    _raise_if_download_cancelled(task_id)
    if expected_size > 0 and tmp_path.stat().st_size != expected_size:
        raise RuntimeError(
            f"Tamanho inválido para {repo_path}: {tmp_path.stat().st_size} de {expected_size} bytes"
        )

    actual_sha256 = _sha256_file(tmp_path) if expected_sha256 else None
    if expected_sha256 and actual_sha256 != expected_sha256:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError(f"Checksum inválido para {repo_path}")

    tmp_path.replace(dest_path)
    task = _get_task(task_id)
    downloaded_paths = list(task.get("downloaded_paths", []) or [])
    downloaded_paths.append(str(dest_path))
    _set_task(
        task_id,
        downloaded_paths=downloaded_paths,
        verified=True,
        checksum=actual_sha256 or expected_sha256,
        downloaded=expected_size or dest_path.stat().st_size,
        total=expected_size or dest_path.stat().st_size,
        progress=1.0,
    )


async def _run_download_task(task_id: str, model_id: str, app=None):
    entry = _catalog_entry(model_id)
    if not entry:
        _set_task(task_id, status="error", error="Modelo não encontrado no catálogo")
        return
    repo_id = entry["repo"]
    try:
        _set_task(task_id, status="resolving", model_id=model_id, repo_id=repo_id, name=entry["name"])
        _raise_if_download_cancelled(task_id)
        from neveai.routers import hf_models
        models, encoders, _ = await hf_models.inventory(repo_id)
        _raise_if_download_cancelled(task_id)
        # Preserve the root-level catalog default; never select a draft or a lone shard.
        model = min((row for row in models if not row.get('component')),
                    key=lambda row: '/' in row['path'], default=None)
        if not model:
            _set_task(task_id, status="error", error=f"Nenhum modelo GGUF completo em {repo_id}")
            return
        encoder = min(encoders, key=lambda row: '/' in row['path'], default=None)
        filename = model['local_filename']
        _set_task(task_id, main_filename=filename)
        selected = await asyncio.to_thread(hf_models.missing_targets, hf_models.runtime(), repo_id,
                                           model, encoder, entry)
        _raise_if_download_cancelled(task_id)
        if selected:
            await hf_models.run_download(task_id, repo_id, selected, app,
                                         model['path'] + '|' + (encoder['path'] if encoder else ''),
                                         (entry, filename))
        else:
            _set_task(task_id, status="completed", message="Ja instalado", progress=1.0)
    except (asyncio.CancelledError, _DownloadCancelled):
        if not _get_task(task_id).get("cancel_requested"):
            _set_task(task_id, status="error", error="Download interrompido", resume_available=True)
            raise
        if _get_task(task_id).get("pause_requested"):
            _set_task(task_id, status="paused", resume_available=True)
            return
        _cleanup_download_artifacts(task_id)
        _set_task(
            task_id,
            status="cancelled",
            progress=0.0,
            downloaded=0,
            total=0,
            message="Download cancelado",
            current_tmp_path=None,
            current_dest_path=None,
        )
    except httpx.HTTPStatusError as e:
        _set_task(
            task_id,
            status="error",
            error=f"HTTP {e.response.status_code} ao baixar de {repo_id}",
            resume_available=True,
        )
    except Exception as e:
        log.exception(f"Erro no download do modelo {model_id}")
        _set_task(task_id, status="error", error=str(e), resume_available=True)


@router.get("/catalog")
def get_neve_catalog():
    """Only attribute local files to their recorded catalog install, not similar names."""
    installed = set()
    entries = {entry["id"]: entry for entry in NEVE_CATALOG}
    local = {_catalog_model_id(path.name): path.name for path in MODELS_DIR.glob("*.gguf")
             if path.is_file() and not path.is_symlink()}
    for record in Models.get_models_by_ids(list(local)) if local else ():
        if not record.meta:
            continue
        meta = record.meta.model_dump()
        entry = entries.get(meta.get("neve_catalog_id"))
        if not entry or meta.get("managed_by") != "neve_download":
            continue
        names = engram.split_names(local[record.id])
        if names and (local[record.id] != names[0] or not engram.installed_path(MODELS_DIR, names[1]).is_file()):
            continue
        installed.add(entry["id"])
        if meta.get("neve_catalog_defaults_version", 0) < NEVE_CATALOG_DEFAULTS_VERSION:
            _apply_catalog_model_defaults(entry, local[record.id])
    return {"models": [{**entry, "installed": entry["id"] in installed} for entry in NEVE_CATALOG]}


@router.get("/download/active")
async def get_active_download():
    """Return the active Neve catalog download, if any."""
    active = _find_active_download()
    return {"task": active[1] if active else None}


class DownloadModelRequest(BaseModel):
    model_id: str


@router.post("/download")
async def start_download(req: DownloadModelRequest, request: Request):
    """Start a background download of a Neve catalog model. Returns task_id."""
    if not _catalog_entry(req.model_id):
        raise HTTPException(status_code=404, detail="Modelo não encontrado no catálogo")

    active = _find_active_download()
    if active:
        return {"task_id": active[0], "active": True}

    lock = _get_model_download_lock(req.model_id)
    async with lock, _MODEL_FILES_LOCK:
        active = _find_active_download()
        if active:
            return {"task_id": active[0], "active": True}

        task_id = uuid.uuid4().hex
        _retire_paused_downloads(req.model_id)
        _set_task(task_id, status="queued", model_id=req.model_id, progress=0.0)
        _launch_download(task_id, _run_download_task(task_id, req.model_id, request.app))
        return {"task_id": task_id}


@router.post("/download/cancel/{task_id}")
async def cancel_download(task_id: str):
    """Request cancellation of an active Neve catalog download."""
    return await _stop_download(task_id, pause=False)


async def _stop_download(task_id: str, pause: bool):
    async with _get_model_download_lock("control:" + task_id):
        task = _get_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Tarefa nao encontrada")
        if task.get("status") in ("completed", "cancelled", "error", "resumed") or pause and task.get("status") == "paused":
            return {"task": task}
        runner = _DOWNLOAD_RUNNERS.get(task_id)
        _set_task(task_id, cancel_requested=True, pause_requested=pause,
                  status="pausing" if pause else "cancelling")
        if runner and not runner.done():
            runner.cancel()
            await asyncio.wait({runner}, timeout=10)
        else:
            if not pause:
                await asyncio.to_thread(_cleanup_download_artifacts, task_id)
            _set_task(task_id, status="paused" if pause else "cancelled", resume_available=pause)
        return {"task": _get_task(task_id)}


@router.post("/download/pause/{task_id}")
async def pause_download(task_id: str):
    return await _stop_download(task_id, pause=True)


@router.get("/download/paused")
async def paused_downloads():
    with _DOWNLOAD_TASKS_LOCK:
        return {"tasks": [{**task, "task_id": task_id} for task_id, task in _DOWNLOAD_TASKS.items()
                          if task.get("status") == "paused"]}


@router.get("/download/status/{task_id}")
async def stream_download_status(task_id: str):
    """SSE stream of download progress for a given task."""
    if not _get_task(task_id):
        raise HTTPException(status_code=404, detail="Tarefa não encontrada")

    async def event_gen():
        last_serialized = None
        while True:
            task = _get_task(task_id)
            if not task:
                break
            payload = json.dumps(task)
            if payload != last_serialized:
                yield f"data: {payload}\n\n"
                last_serialized = payload
            status = task.get("status")
            if status in ("completed", "error", "cancelled", "paused", "resumed"):
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(event_gen(), media_type="text/event-stream")
