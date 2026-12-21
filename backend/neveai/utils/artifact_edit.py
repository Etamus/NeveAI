"""Code revisions, isolated from regular chat and from the original files."""
import asyncio
import base64
import contextlib
import hashlib
import io
import json
import logging
import mimetypes
import os
import re
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from uuid import uuid4

from neveai.utils.project_agent_usage import project_call_usage
from neveai.utils.project_agent_stream import AgentContextLimit, TaskClock, completion_stream
from neveai.utils.local_inference import inference
from neveai.utils.response import carry_usage_speed
from neveai.utils.shared_context import SharedContextReading

ROOT = Path(__file__).resolve().parents[3]
RUNTIME = ROOT / "backend" / "project_agent"
MAX_SOURCE = 4 * 1024 * 1024
MAX_SCREENSHOT = 3 * 1024 * 1024
MAX_PACKET = 32 * 1024 * 1024
MIN_TASK_TOKENS = 131072
MAX_TASK_TOKENS = 524288
IDLE_LIMIT = 480
TASK_LIMIT = 45 * 60
SANDBOX_CPU_SECONDS = 480
RESERVED_BASENAMES = {"CON", "PRN", "AUX", "NUL", *(f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10))}
log = logging.getLogger(__name__)


class EditError(ValueError):
    pass


class _DocumentTitle(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.inside = self.finished = False

    def handle_starttag(self, tag, attrs):
        if tag == "title" and not self.finished:
            self.inside = True

    def handle_endtag(self, tag):
        if tag == "title" and self.inside:
            self.inside, self.finished = False, True

    def handle_data(self, data):
        if self.inside:
            self.parts.append(data)


def revision_identity(name, source):
    # Only replace the previewer's synthetic names, never an author's filename.
    if not re.fullmatch(r"artifact(?:-\d+)?\.(?:html?|svg)", name, re.I):
        return name, {}
    parser = _DocumentTitle()
    try:
        parser.feed(source[:65536])
    except (ValueError, AssertionError):
        return name, {}
    if not parser.finished:
        return name, {}
    title = " ".join("".join(parser.parts).split())
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', " ", title)
    stem = " ".join(stem.split()).encode("utf-8")[:164].decode("utf-8", "ignore").strip(" .")
    if not stem:
        return name, {}
    if stem.partition(".")[0].upper() in RESERVED_BASENAMES:
        stem = "_" + stem
    return stem + Path(name).suffix, {"display_name": stem, "edit_source_name": name}


def edit_target(target):
    if isinstance(target, dict) and target.get("mode") == "create":
        raise EditError("Para criar um artefato novo, envie o pedido no chat.")
    if not isinstance(target, dict):
        raise EditError("Arquivo para edição ausente.")
    name, source = target.get("name"), target.get("source")
    if (not isinstance(name, str) or not name.strip() or len(name.encode("utf-8")) > 180
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith((".", " "))
            or name.split(".")[0].upper() in RESERVED_BASENAMES):
        raise EditError("Nome de arquivo inválido.")
    if not isinstance(source, str) or "\x00" in source or not 0 < len(source.encode("utf-8")) <= MAX_SOURCE:
        raise EditError("A edição requer um arquivo de texto de até 4 MiB.")
    return name, source


SOURCE_EXTENSIONS = frozenset({
    "html", "htm", "css", "js", "jsx", "ts", "tsx", "mjs", "cjs", "svg", "json",
    "py", "go", "java", "rs", "cpp", "cs", "rb", "php", "sh", "ps1",
})


def edit_instruction(target):
    instruction = target.get("instruction")
    if target.get("mode") != "edit" or not isinstance(instruction, str) or not instruction.strip() or len(instruction.encode()) > 16384:
        raise EditError("Descreva a alteração em até 16 KiB.")
    if Path(target["name"]).suffix.lower()[1:] not in SOURCE_EXTENSIONS:
        raise EditError("Selecione um arquivo de código compatível para editar.")
    return {"mode": "edit", "instruction": instruction}


def preview_context(target):
    files = target.get("preview_files")
    if files is None:
        return {}
    if not isinstance(files, list) or not 1 <= len(files) <= 32:
        raise EditError("Conjunto de arquivos da prévia inválido.")
    parts, size = {}, 0
    for item in files:
        path = item.get("path") if isinstance(item, dict) else None
        data = item.get("content") if isinstance(item, dict) else None
        if (not isinstance(path, str) or len(path) > 240 or path in parts
                or any(not re.fullmatch(r"[\w .@()+-]+", p) or p in {".", ".."} for p in path.split("/"))
                or not isinstance(data, str) or "\x00" in data):
            raise EditError("Arquivo da prévia inválido.")
        size += len(data.encode())
        if size > MAX_SOURCE:
            raise EditError("A prévia excede 4 MiB.")
        parts[path] = data
    entry, selected = target.get("preview_entry"), target.get("preview_target")
    if not isinstance(entry, str) or not isinstance(selected, str) or entry not in parts or parts.get(selected) != target["source"]:
        raise EditError("O arquivo selecionado não corresponde à versão da prévia.")
    return {"preview_files": parts, "preview_entry": entry, "preview_target": selected}


def node_executable():
    if sys.platform != "win32":
        raise EditError("Sandbox de edição indisponível nesta plataforma.")
    node = ROOT / "tools/nodejs/node.exe"
    marker = RUNTIME / "node_modules/.neve-runtime/ready.json"
    try:
        expected = {"schema":1,"platform":"win32-x64",
                    "lockSha256":hashlib.sha256((RUNTIME/"package-lock.json").read_bytes()).hexdigest(),
                    "packageSha256":hashlib.sha256((RUNTIME/"package.json").read_bytes()).hexdigest()}
        if node.is_file() and json.loads(marker.read_bytes()) == expected:
            return node
    except (OSError, ValueError):
        pass
    raise EditError("Runtime local de edição indisponível. Verifique a instalação.")


def save_output(data, name, mime, source, user_id, chat_id, **extra):
    from neveai.config import UPLOAD_DIR
    from neveai.models.files import FileForm, Files
    fid = str(uuid4())
    path = Path(UPLOAD_DIR) / (fid + "_" + name)
    with path.open("xb") as stream:
        stream.write(data)
    meta = {"name": name, "content_type": mime, "size": len(data), "source": source,
            "chat_id": chat_id, "data": {"source": source}, **extra}
    try:
        if not Files.insert_new_file(user_id, FileForm(id=fid, filename=name, path=str(path), meta=meta)):
            raise EditError("Não foi possível salvar o arquivo editado.")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return {**extra, "source": source, "id": fid, "name": name, "type": "file", "size": len(data),
            "content_type": mime, "generated": True, "url": f"/api/v1/files/{fid}/content"}


def screenshot_reference(value, user_id, chat_id):
    from PIL import Image

    if not isinstance(value, dict) or value.get("mimeType") != "image/png":
        return None
    encoded = value.get("base64")
    if not isinstance(encoded, str) or len(encoded) > MAX_SCREENSHOT * 4 // 3:
        return None
    png = base64.b64decode(encoded, validate=True)
    if len(png) < 33 or png[:8] != b"\x89PNG\r\n\x1a\n" or png[16:24] != b"\x00\x00\x03\xc0\x00\x00\x02\x80":
        return None
    with Image.open(io.BytesIO(png), formats=["PNG"]) as frame:
        out = io.BytesIO()
        frame.convert("RGB").save(out, format="WEBP", quality=80)
    image = out.getvalue()
    if not image or len(image) > 512 * 1024:
        return None
    if chat_id.startswith("local:"):
        return {"inline": base64.b64encode(image).decode("ascii")}
    file = save_output(image, "browser-check.webp", "image/webp", "coding-check-screenshot", user_id, chat_id)
    return {"file_id": file["id"]}


def _job(pid):
    import win32api
    import win32job
    job = win32job.CreateJobObject(None, "")
    kind = win32job.JobObjectExtendedLimitInformation
    limits = win32job.QueryInformationJobObject(job, kind)
    basic = limits["BasicLimitInformation"]
    basic["LimitFlags"] |= (win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | win32job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS |
                            win32job.JOB_OBJECT_LIMIT_JOB_MEMORY | win32job.JOB_OBJECT_LIMIT_JOB_TIME)
    basic["ActiveProcessLimit"] = 32
    basic["PerJobUserTimeLimit"] = SANDBOX_CPU_SECONDS * 10000000
    limits["JobMemoryLimit"] = 2 * 1024**3
    win32job.SetInformationJobObject(job, kind, limits)
    handle = win32api.OpenProcess(0x0100 | 0x0001, False, pid)
    try:
        win32job.AssignProcessToJobObject(job, handle)
    finally:
        handle.Close()
    return job


async def drive(start, infer, step, node):
    if sys.platform != "win32":
        raise EditError("O isolamento de edição não está disponível nesta plataforma.")
    from neveai.config import CACHE_DIR
    scratch_root = CACHE_DIR / "project-agent"
    scratch_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch_root, prefix="task-", ignore_cleanup_errors=True) as scratch:
        return await _worker(start, infer, step, node, scratch)


async def _worker(start, infer, step, node, scratch):
    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR") if key in os.environ}
    env.update(TMP=scratch, TEMP=scratch, HOME=scratch, USERPROFILE=scratch, LOCALAPPDATA=scratch, APPDATA=scratch)
    proc = await asyncio.create_subprocess_exec(str(node), "--no-global-search-paths", "--max-old-space-size=384", str(RUNTIME / "run.mjs"),
        cwd=str(RUNTIME), env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW, limit=MAX_PACKET)
    job = None
    async def send(payload):
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
        if len(data) > MAX_PACKET:
            raise EditError("O arquivo excedeu o limite de transporte de edição.")
        proc.stdin.write(data + b"\n")
        await proc.stdin.drain()
    try:
        # The trusted entrypoint waits for start: no task, child or user source before assignment.
        job = _job(proc.pid)
        await send(start)
        calls = 0
        for _ in range(192):
            line = await proc.stdout.readline()
            if not line or len(line) > MAX_PACKET:
                raise EditError("O processo de edição parou antes de concluir.")
            event = json.loads(line)
            if event.get("type") == "step":
                if event.get("screenshot") is not None:
                    await step(str(event["text"])[:320], screenshot=event["screenshot"])
                else:
                    await step(str(event["text"])[:320])
            elif event.get("type") == "inference":
                calls += 1
                import httpx
                try:
                    if calls > 36:
                        raise EditError("A tarefa atingiu o limite de chamadas à LLM.")
                    reply = await infer(event["body"])
                except (EditError, httpx.HTTPError) as exc:
                    # Let the correction worker report the failure without publishing a partial edit.
                    detail = str(exc) if isinstance(exc, EditError) else ""
                    await send({"type":"completion","id":event["id"],"error":detail[:240] or (
                        "Inferência local indisponível." if start.get("lang") == "pt-BR" else "Local inference unavailable.")})
                else:
                    await send({"type": "completion", "id": event["id"], "body": reply})
            elif event.get("type") == "result":
                return event
            else:
                raise EditError("O editor recebeu uma resposta inválida do processo local.")
        raise EditError("A tarefa atingiu o limite de etapas de edição.")
    finally:
        if job:
            job.Close()
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                proc.kill()
        await proc.wait()


def edit_language(variables, accept_language):
    # Prefer the resolved interface language, even when it differs from the browser.
    selected = (variables or {}).get("{{USER_LANGUAGE}}")
    for tag in [selected, *accept_language.split(",")]:
        base = str(tag or "").strip().lower().split(";")[0].replace("_", "-").split("-")[0]
        if base in {"pt", "en"}:
            return "pt-BR" if base == "pt" else "en"
    return "pt-BR"


def coding_language(request, metadata):
    return edit_language({"{{USER_LANGUAGE}}": metadata["coding_language"]} if metadata.get("coding_language")
                         else metadata.get("variables"), request.headers.get("accept-language", ""))


async def emit_coding_step(metadata, description, done=True, *, reviewing=False, screenshot=None, emitter=None, coding_phase=None):
    if not metadata.get("chat_id") or not metadata.get("message_id"):
        return
    if emitter is None:
        from neveai.socket.main import get_event_emitter
        emitter = get_event_emitter(metadata)
    if not emitter:
        return
    seq = metadata["coding_step"] = metadata.get("coding_step", 0) + 1
    data = {"action": "artifact_edit", "step": seq, "description": description, "done": done,
            "placement": "after_content" if reviewing else "before_content"}
    if coding_phase:
        data["coding_phase"] = coding_phase
    if screenshot:
        data["screenshot"] = screenshot
    try:
        await emitter({"type": "status", "data": data})
    except Exception:
        log.warning("Could not report coding agent status", exc_info=True)


def coding_task_budget(context_window):
    return max(MIN_TASK_TOKENS, min(context_window * 8, MAX_TASK_TOKENS))


def coding_limit_kind(cap, context_room, budget_room):
    if cap == context_room or context_room <= 0:
        return "context"
    if cap == budget_room or budget_room <= 0:
        return "budget"
    return None


def coding_budget_charge(data, prompt_tokens, output_cap):
    usage = data.get("usage") or {}
    prompt = usage.get("prompt_tokens")
    prompt = max(prompt_tokens, prompt) if type(prompt) is int else prompt_tokens
    details = usage.get("prompt_tokens_details") or {}
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    timings = data.get("timings") or {}
    if cached is None:
        fresh, cache_count = timings.get("prompt_n"), timings.get("cache_n")
        if type(fresh) is type(cache_count) is int and fresh >= 0 and fresh + cache_count == prompt:
            cached = cache_count
    cached = cached if type(cached) is int and 0 <= cached <= prompt else 0
    output = usage.get("completion_tokens", timings.get("predicted_n"))
    output = output if type(output) is int and output >= 0 else output_cap
    return prompt - cached + output


def revision_parts(start, result, source):
    """Only accept changed siblings already admitted to this workspace."""
    files = start.get("preview_files", {})
    selected = start.get("preview_target")
    changes = result.get("files", {})
    if not isinstance(changes, dict) or not all(path in files and path != selected and isinstance(text, str)
            and text != files[path] and "\x00" not in text and text.strip() for path, text in changes.items()):
        raise EditError("A edição retornou arquivos inválidos.")
    size = len(source.encode("utf-8"))
    parts = []
    for path, previous in files.items():
        if path != selected:
            text = changes.get(path, previous)
            size += len(text.encode("utf-8"))
            parts.append({"path": path, "content": text})
    if size > MAX_SOURCE:
        raise EditError("A prévia excede 4 MiB.")
    return parts, bool(changes)


def saved_browser_checks(value):
    if not isinstance(value, list):
        return []
    result = []
    for entry in value[-3:]:
        if not isinstance(entry, dict) or not isinstance(entry.get("checks"), list) or not 1 <= len(entry["checks"]) <= 63:
            continue
        if all(isinstance(check, dict) for check in entry["checks"]) and len(json.dumps(entry, ensure_ascii=True)) <= 8192:
            result.append(entry)
    return result


async def edit_completion(request, form, metadata, model_id, user_id, background, *, reviewing=False):
    import httpx
    from neveai.routers.llamacpp import model_manager
    from neveai.socket.main import get_event_emitter
    info = model_manager._loaded.get(model_id)
    port = model_manager._ports.get(model_id)
    if not info or not port or not model_manager.is_model_loaded(model_id):
        raise EditError("Selecione e carregue uma LLM local para usar o editor.")
    lang = coding_language(request, metadata)
    pt = lang == "pt-BR"
    name, source = edit_target(form.get("artifact_edit"))
    target = form["artifact_edit"]
    evidence = ({"mode":"review", "instruction":target["instruction"]}
                if reviewing else edit_instruction(target))
    chat_id = metadata.get("chat_id")
    emitter = get_event_emitter(metadata) if chat_id and metadata.get("message_id") else None
    async def step(text, done=False, *, screenshot=None):
        if emitter:
            reference = None
            if screenshot is not None and metadata.get("coding_screenshots", 0) < 2:
                try:
                    reference = await asyncio.to_thread(screenshot_reference, screenshot, user_id, chat_id)
                    if reference:
                        metadata["coding_screenshots"] = metadata.get("coding_screenshots", 0) + 1
                except Exception:
                    log.warning("Could not attach the browser check screenshot", exc_info=True)
            await emit_coding_step(metadata, text, done or bool(reference), reviewing=reviewing,
                                   screenshot=reference, emitter=emitter)

    limit_kind = None
    context_notice = ("A resposta atingiu o limite de tokens antes de terminar." if pt
                      else "The response reached the token limit before finishing.")

    async def report_limit():
        kind = (result or {}).get("limit") or limit_kind
        if kind == "context":
            await step(context_notice, True)
        elif kind == "budget":
            await step(("A revisão atingiu o limite de tokens." if pt else "The review reached its token limit.") if reviewing
                       else ("A edição atingiu o limite de tokens." if pt else "The edit reached its token limit."), True)

    async def report_failure():
        await step(("O código original foi preservado." if pt else "The original code was preserved.") if reviewing
                   else ("A edição não foi concluída. O arquivo original foi preservado." if pt
                         else "The edit did not complete. The original file was preserved."), True)
        await report_limit()

    result = None
    # Aggregate usage across turns, not the capacity of one prompt or a generation target.
    task_budget = coding_task_budget(info.n_ctx)
    if reviewing:
        task_budget = min(task_budget, metadata.get("coding_review_remaining", task_budget))
        if task_budget < 128:
            limit_kind = "budget"
            await report_failure()
            return source, None
    remaining = task_budget
    last_usage = None
    inference_call = metadata.get("coding_inference_call", 0)
    control = await model_manager.get_reasoning_control(model_id)
    clock = TaskClock(IDLE_LIMIT, TASK_LIMIT)
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False,
                                 timeout=httpx.Timeout(IDLE_LIMIT, connect=5)) as client:
        async def infer(body):
            nonlocal remaining, last_usage, inference_call, limit_kind
            limit_kind = None
            if not model_manager.is_model_loaded(model_id) or model_manager._ports.get(model_id) != port:
                raise EditError("O modelo selecionado foi alterado." if pt else "The selected model changed.")
            payload = {k:body[k] for k in ("messages","tools","tool_choice","temperature","response_format") if k in body}
            # No media/file URLs or tool server addresses are accepted by this bridge.
            if any(not isinstance(m.get("content"), (str,type(None))) for m in payload["messages"]):
                raise EditError("Esta tarefa requer entrada de texto." if pt else "This task requires text input.")
            effort = max(0,min(2048,int(body.get("thinking_budget_tokens",256))))
            opts = ({"reasoning_effort": "high" if effort >= 1024 else "low"} if control in {"effort","glm_effort","qwen4_effort","inkling_effort","glimmer_effort"}
                    else {"reasoning_effort":"medium" if effort >= 1024 else "low"} if control == "bonsai_effort"
                    else {"reasoning_effort":"high" if effort >= 1024 else "none"} if control == "mistral_effort"
                    else {"enable_thinking":effort > 0} if control == "toggle" else {})
            template = {k:v for k,v in payload.items() if k in {"messages","tools","tool_choice"}}
            template.update(add_generation_prompt=True,chat_template_kwargs=opts)
            rendered = await client.post("/apply-template",json=template)
            rendered.raise_for_status()
            tokens = await client.post("/tokenize",json={"content":rendered.json()["prompt"],"add_special":True,"parse_special":True})
            tokens.raise_for_status()
            count = len(tokens.json()["tokens"])
            ceiling = 8192 if payload.get("tools") else 24576
            budget_room = remaining - count - 32
            context_room = info.n_ctx - count - 32
            cap = min(ceiling, budget_room, context_room, int(body.get("max_tokens",4096)))
            if cap <= 0:
                limit_kind = coding_limit_kind(cap, context_room, budget_room)
                if limit_kind == "context":
                    raise EditError("A entrada da edição excede a janela de contexto." if pt else "Coding prompt exceeds the context window.")
                raise EditError("O orçamento de tokens da edição acabou." if pt else "Coding task token budget exhausted.")
            inference_call += 1
            metadata["coding_inference_call"] = inference_call
            payload.update(model=model_id,cache_prompt=True,max_tokens=cap,thinking_budget_tokens=min(cap,effort),chat_template_kwargs=opts)
            sent_at = 0
            meter = SharedContextReading()

            async def emit_usage(data, *, final=False):
                nonlocal last_usage, sent_at
                snapshot = carry_usage_speed(project_call_usage(data, count, info.n_ctx), metadata.get("coding_last_usage"))
                snapshot["coding_inference_call"] = inference_call
                now = asyncio.get_running_loop().time()
                if not final and (not snapshot.get("output_tokens") or now - sent_at < 0.2):
                    return
                meter.update(user_id, chat_id, model_id, snapshot)
                if meter.peak:
                    snapshot["peak_context_tokens"] = meter.peak
                # Report the live window, not cumulative tokens from previous calls.
                if snapshot != last_usage:
                    last_usage = snapshot
                    metadata["coding_last_usage"] = snapshot
                    sent_at = now
                    if emitter:
                        await emitter({"type":"chat:completion", "data":{"model":model_id, "usage":snapshot}})

            try:
                payload["stream"] = True
                async with inference(info, payload, "coding", chat_id) as call:
                    data = await completion_stream(client, call.payload, clock.progress, pt, emit_usage)
                    call.observe(data)
                await emit_usage(data, final=True)
                if data["choices"][0].get("finish_reason") == "length":
                    limit_kind = coding_limit_kind(cap, context_room, budget_room)
            except AgentContextLimit as exc:
                limit_kind = "context"
                raise EditError(context_notice) from exc
            except ValueError as exc:
                raise EditError("Resposta incompleta ou inválida do modelo local." if pt else "Incomplete or invalid local model response.") from exc
            finally:
                meter.close()
            remaining -= (charge := coding_budget_charge(data, count, cap))
            if reviewing:
                metadata["coding_review_remaining"] = remaining
            data["neve_budget_charge"] = charge
            return data
        start = {"type":"start", **evidence, **preview_context(form["artifact_edit"]), "model":model_id, "source":source, "filename":name,
                 "workbench":True,
                 "language":str(form["artifact_edit"].get("language", ""))[:64], "lang":lang,
                 "contextWindow":info.n_ctx, "maxTokens":task_budget}
        if reviewing:
            start["verify_request"] = True
        if reviewing and target.get("consolidated"):
            start["consolidated_review"] = True
        if isinstance(form["artifact_edit"].get("project_context"), list):
            start["project_context"] = [
                {"role":m["role"], "text":m["text"][:350]}
                for m in form["artifact_edit"]["project_context"][:6]
                if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("text"), str)
            ]
        if isinstance(target.get("revision_guidance"), str) and target["revision_guidance"]:
            start["revision_guidance"] = target["revision_guidance"][:12000]
        if not reviewing and (checks := saved_browser_checks(target.get("regression_checks"))):
            start["regression_checks"] = checks
        try:
            if reviewing:
                await step("Revisando o código gerado." if pt else "Reviewing the generated code.")
            else:
                await step("Abrindo uma cópia do arquivo para edição local." if pt else "Opening a separate copy of the file for editing.")
            worker = asyncio.create_task(drive(start, infer, step, node_executable()))
            try:
                while not worker.done():
                    expiry = clock.expired()
                    if expiry == "total":
                        raise EditError("A tarefa atingiu o limite total de 45 minutos." if pt else "The task reached its 45-minute time limit.")
                    if expiry == "idle":
                        raise EditError("O editor ficou 8 minutos sem progresso." if pt else "The editor made no progress for 8 minutes.")
                    if not background and await request.is_disconnected():
                        raise asyncio.CancelledError()
                    await asyncio.wait({worker},timeout=0.25)
                result = worker.result()
            finally:
                if not worker.done():
                    worker.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await worker
        except (EditError, FileNotFoundError, TimeoutError, httpx.HTTPError, OSError, ValueError) as exc:
            await report_failure()
            if reviewing:
                return source, last_usage
            raise EditError(str(exc)[:320] or ("A tarefa excedeu o tempo disponível." if pt else "Edit timed out.")) from exc
    revised = result.get("source")
    if reviewing:
        if (result.get("ok") is not True or not isinstance(revised, str)
                or (target.get("consolidated") and result.get("browser") != "passed")):
            await report_failure()
            return source, last_usage
        if target.get("consolidated"):
            target["review_browser_passed"] = True
        await step(("O código passou pelas verificações executadas." if revised == source else "Correção aplicada à resposta original.")
                   if pt else ("The code passed the checks that ran." if revised == source else "Applied the correction to the original answer."), True)
        return revised, last_usage
    parts, changed_siblings = revision_parts(start, result, revised) if result.get("ok") is True and isinstance(revised, str) else ([], False)
    if result.get("ok") is not True or not isinstance(revised, str) or (revised == source and not changed_siblings):
        if isinstance(result.get("verification"), dict):
            metadata["coding_retry_test"] = result["verification"]
        await step("Nenhuma alteração foi salva." if pt else "No changes were saved.", True)
        await report_limit()
        raise EditError(str(result.get("reason") or ("Não foi possível aplicar a edição." if pt else "Could not apply the edit."))[:600])
    edit_target({"name":name, "source":revised})
    name, identity = revision_identity(name, revised)
    if parts:
        identity["coding_project"] = {"entry":start["preview_entry"], "target":start["preview_target"], "siblings":parts,
                                      "bundled":True}
    if checks := saved_browser_checks(result.get("regression_checks")):
        identity["coding_regressions"] = checks
    mime = mimetypes.guess_type(name)[0] or "text/plain"
    saved = await asyncio.to_thread(save_output, revised.encode("utf-8"), name, mime, "artifact-edit", user_id, chat_id, **identity)
    if emitter:
        if chat_id.startswith("local:"):
            await emitter({"type":"chat:message:files", "data":{"files":[saved]}})
        else:
            metadata.setdefault("pending_generated_files", []).append(saved)
        text = "Arquivo editado." if pt else "File edited."
    else:
        text = "[" + ("Baixar arquivo editado" if pt else "Download edited file") + "](" + saved["url"] + ")"
    await step("Nova versão do arquivo salva." if pt else "Saved the revised file.", True)
    return {"id":"edit-"+uuid4().hex, "model":model_id, "object":"chat.completion",
            **({"usage": last_usage} if last_usage is not None else {}),
            "choices":[{"index":0, "finish_reason":"stop", "message":{"role":"assistant","content":text}}]}
