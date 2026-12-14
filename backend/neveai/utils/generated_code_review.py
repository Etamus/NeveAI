"""Review the normal answer in place; never generate a second first draft."""
import logging
from pathlib import PurePosixPath
import re

from neveai.utils.artifact_edit import MAX_SOURCE, EditError, coding_language, edit_completion, emit_coding_step, preview_context

log = logging.getLogger(__name__)
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*([^\r\n]*)\r?\n", re.M)
LANGUAGES = {"html", "css", "js", "mjs", "cjs", "jsx", "ts", "tsx", "svg", "json"}
ALIASES = {"javascript": "js", "typescript": "ts", "htm": "html", "mjs": "js", "cjs": "js"}
NAMES = re.compile(r"(?:^|\s)([A-Za-z0-9_-][\w./-]*\.(?:html?|[mc]?js|jsx|tsx?|css|svg|json))(?=\s|$)", re.I | re.ASCII)
THOUGHT_PREFIX = re.compile(r"^\s*<details\b[^>]*\btype=[\"']reasoning[\"'][^>]*>[\s\S]*?</details>\s*", re.I)


def code_blocks(text):
    offset = 0
    while opening := FENCE.search(text, offset):
        marker, info = opening.groups()
        closing = re.compile(r"^ {0,3}" + re.escape(marker[0]) + r"{" + str(len(marker)) + r",}[ \t]*\r?$", re.M)
        end = closing.search(text, opening.end())
        if not end:
            break
        offset = end.end()
        fields = info.lower().split()
        if not fields:
            continue
        name = NAMES.search(info)
        language = ALIASES.get(fields[0], fields[0])
        if name and language not in LANGUAGES:
            extension = name.group(1).rsplit(".", 1)[-1].lower()
            language = ALIASES.get(extension, extension)
        if language in LANGUAGES:
            yield opening.end(), end.start(), name.group(1) if name else None, language


def visible_answer(text):
    while match := THOUGHT_PREFIX.match(text):
        text = text[match.end():]
    return text.strip()


def revision_guidance(text, source):
    """Keep proposed snippets as reference data, never as a replacement file."""
    if not isinstance(text, str):
        return ""
    text = visible_answer(text)
    if not text or len(text) > 12000 or source.strip() in text:
        return ""
    blocks = list(code_blocks(text))
    if not blocks or any(lang == "html" and re.search(r"</html\s*>", text[a:b], re.I)
                         for a, b, _, lang in blocks):
        return ""
    return text


def locate_review(output, recovery=None):
    language = PurePosixPath(recovery["name"]).suffix.lower().lstrip(".") if recovery else "html"
    language = ALIASES.get(language, language)
    for item in reversed(output):
        if item.get("type") != "message" or item.get("role") != "assistant":
            continue
        for part in reversed(item.get("content") or []):
            text = part.get("text")
            if part.get("type") != "output_text" or not isinstance(text, str) or not text.strip():
                continue
            if len(text.encode("utf-8")) > MAX_SOURCE:
                continue
            blocks = list(code_blocks(text))
            candidates = [b for b in blocks if b[3] == language]
            if recovery:
                if recovery.get("complete_html"):
                    candidates = [b for b in candidates if re.search(r"</html\s*>\s*$", text[b[0]:b[1]], re.I)]
                named = [b for b in candidates if b[2] and PurePosixPath(b[2]).name.casefold() == recovery["name"].casefold()]
                unnamed = [b for b in candidates if b[2] is None]
                block = named[0] if len(named) == 1 else unnamed[0] if len(candidates) == len(unnamed) == 1 else None
            else:
                block = candidates[-1] if candidates else None
            if not candidates and language == "html" and re.match(r"\s*(?:<!doctype html\b|<html[\s>])", text, re.I) and re.search(r"</html>\s*$", text, re.I):
                block = (0, len(text), None, "html")
            if not block:
                continue
            begin, end, named, _ = block
            target = {"name": recovery["name"] if recovery else PurePosixPath(named or "index.html").name, "source": text[begin:end]}
            entry = (recovery or {}).get("preview_entry") or named or target["name"]
            selected = (recovery or {}).get("preview_target") or entry
            siblings = list((recovery or {}).get("siblings", []))
            if recovery:
                siblings_by_path = {part["path"]: part["content"].strip() for part in siblings}
                if any(path and siblings_by_path.get(path) != text[a:b].strip()
                       for a, b, path, _ in blocks if a != begin):
                    # Do not validate a draft against older versions of files the reply also changed.
                    continue
            else:
                siblings = [{"path": name, "content": text[a:b]} for a, b, name, lang in blocks
                            if lang in {"js", "css"} and name]
            if siblings and (language == "html" or (recovery or {}).get("preview_entry")):
                target.update(preview_entry=entry, preview_target=selected,
                              preview_files=[{"path": selected, "content": target["source"]}, *siblings])
                try:
                    preview_context(target)
                except EditError:
                    continue
            return part, begin, end, target
    return None


async def apply_recovery_guidance(request, metadata, user_id, output, spec, recovery):
    original = recovery.get("source")
    if not original:
        return None
    part, guidance = next(((part, notes) for item in reversed(output)
                            if item.get("type") == "message" and item.get("role") == "assistant"
                            for part in reversed(item.get("content") or []) if part.get("type") == "output_text"
                            if (notes := revision_guidance(part.get("text"), original))), (None, ""))
    if not guidance:
        return None
    target = {"name": recovery["name"], "source": original, "workbench": True, "apply_guidance": True,
              "recovery_review": True, "revision_guidance": guidance, "instruction": spec["instruction"],
              "project_context": spec["project_context"], "verification": recovery.get("verification")}
    if recovery.get("siblings"):
        entry, selected = recovery["preview_entry"], recovery["preview_target"]
        target.update(preview_entry=entry, preview_target=selected,
                      preview_files=[{"path": selected, "content": original}, *recovery["siblings"]])
    revised, usage = await edit_completion(request, {"artifact_edit": target}, metadata, spec["runtime_id"],
                                           user_id, True, reviewing=True)
    if revised == original:
        return usage, False
    suffix = PurePosixPath(recovery["name"]).suffix.lower().lstrip(".")
    marker = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", revised)), default=0))
    part["text"] = f"{marker}{suffix} {recovery['name']}\n{revised.rstrip(chr(10))}\n{marker}"
    return usage, True


async def review_generated_code(request, metadata, user_id, output, finish_reason):
    """Mutate only the selected text part so prose, fences and artifact IDs survive."""
    spec = metadata.get("coding_review")
    if not spec:
        return None, False
    recovery = spec.get("recovery_target")
    found = locate_review(output, recovery) if finish_reason in (None, "stop", "end_turn") else None
    if not found:
        if recovery:
            usage = None
            if finish_reason in (None, "stop", "end_turn"):
                try:
                    applied = await apply_recovery_guidance(request, metadata, user_id, output, spec, recovery)
                    if applied:
                        usage, changed = applied
                        if changed:
                            return usage, True
                except Exception:
                    log.exception("Could not apply proposed fragments to the original file")
            pt = coding_language(request, metadata) == "pt-BR"
            await emit_coding_step(metadata, (
                "A resposta não trouxe uma versão completa do arquivo para verificar."
                if pt else "The answer did not include a complete version of the file to verify."
            ), reviewing=True, coding_phase="incomplete_recovery")
            return usage, False
        return None, False
    part, begin, end, target = found
    original = target["source"]
    if not original.strip():
        return None, False
    target.update(workbench=True, instruction=spec["instruction"], project_context=spec["project_context"])
    if recovery:
        target.update(recovery_review=True, verification=recovery.get("verification"))
    try:
        revised, usage = await edit_completion(request, {"artifact_edit": target}, metadata, spec["runtime_id"],
                                               user_id, True, reviewing=True)
    except Exception:
        # A failed optional check must not discard an already completed chat answer.
        # asyncio cancellation is not an Exception and still interrupts the turn.
        log.exception("Could not review generated code; preserving the normal answer")
        if recovery:
            pt = coding_language(request, metadata) == "pt-BR"
            await emit_coding_step(metadata, (
                "Não foi possível verificar a nova versão. A resposta do modelo foi preservada."
                if pt else "The new version could not be verified. The model's answer was kept."
            ), reviewing=True)
        return None, False
    if revised != original:
        # The closing Markdown fence must stay on a separate line.
        if original.endswith("\n") and not revised.endswith("\n"):
            revised += "\n"
        part["text"] = part["text"][:begin] + revised + part["text"][end:]
    return usage, revised != original
