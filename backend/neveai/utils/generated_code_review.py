"""Review the normal answer in place; never generate a second first draft."""
import logging
from pathlib import PurePosixPath
import re
from neveai.utils.artifact_edit import SOURCE_EXTENSIONS
from neveai.utils.web_code_assembly import DOCUMENT, latest_document_start, source_parts

from neveai.utils.artifact_edit import EditError, coding_language, edit_completion, edit_target, emit_coding_step, preview_context

log = logging.getLogger(__name__)
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*([^\r\n]*)\r?\n", re.M)
LANGUAGES = SOURCE_EXTENSIONS
ALIASES = {"javascript": "js", "typescript": "ts", "htm": "html", "mjs": "js", "cjs": "js",
           "python": "py", "rust": "rs", "c++": "cpp", "c#": "cs", "csharp": "cs", "ruby": "rb",
           "bash": "sh", "powershell": "ps1", "golang": "go"}
NAMES = re.compile(r"(?:^|\s)([A-Za-z0-9_-][\w./-]*\.(?:" + "|".join(sorted(LANGUAGES)) + r"))(?=\s|$)", re.I | re.ASCII)
THOUGHT_PREFIX = re.compile(r"^\s*<details\b[^>]*\btype=[\"']reasoning[\"'][^>]*>[\s\S]*?</details>\s*", re.I)
RAW_HTML_END = re.compile(r"</html\s*>(?P<orphan>\s*\n[ \t]*(?:`{3,}|~{3,}))?\s*\Z", re.I)


def fenced_blocks(text):
    offset = 0
    while opening := FENCE.search(text, offset):
        marker, info = opening.groups()
        closing = re.compile(r"^ {0,3}" + re.escape(marker[0]) + r"{" + str(len(marker)) + r",}[ \t]*\r?$", re.M)
        end = closing.search(text, opening.end())
        if not end:
            break
        offset = end.end()
        fields = info.lower().split()
        name = NAMES.search(info)
        language = ALIASES.get(fields[0], fields[0]) if fields else ""
        if name and language not in LANGUAGES:
            extension = name.group(1).rsplit(".", 1)[-1].lower()
            language = ALIASES.get(extension, extension)
        yield opening.end(), end.start(), name.group(1) if name else None, language, opening.start(), end.end()


def code_blocks(text):
    for block in fenced_blocks(text):
        if block[3] in LANGUAGES:
            yield block[:4]


def consolidated_review(text):
    blocks = list(fenced_blocks(text))
    if len(blocks) < 2 or FENCE.search(text, blocks[-1][5]):
        return None
    try:
        assembled = source_parts(text, blocks)
    except (ValueError, AssertionError):
        return None
    if not assembled:
        return None
    source, name = assembled
    if name == "index.html":
        # Respect a filename supplied next to the first code block, not inside the HTML.
        names = re.findall(r"`([\w.-]+\.html?)`", text[:blocks[0][4]], re.I)
        name = names[-1] if names else name
    target = {"source": source, "name": name, "consolidated": True}
    try:
        edit_target(target)
    except EditError:
        return None
    return blocks[0][4], blocks[-1][5], target


def visible_answer(text):
    while match := THOUGHT_PREFIX.match(text):
        text = text[match.end():]
    return text.strip()


def review_targets(output):
    """Return spans in reverse order so patches never displace other files."""
    for item in reversed(output):
        if item.get("type") != "message" or item.get("role") != "assistant":
            continue
        for part in reversed(item.get("content") or []):
            text = part.get("text")
            if part.get("type") != "output_text" or not isinstance(text, str) or not text.strip():
                continue
            prefix = 0
            while thought := THOUGHT_PREFIX.match(text):
                prefix += thought.end()
                text = text[thought.end():]
            if raw_end := DOCUMENT.match(text) and RAW_HTML_END.search(text):
                end = raw_end.start("orphan") if raw_end.group("orphan") else len(text)
                blocks = [(0, end, None, "html")]
            elif re.fullmatch(r"\s*<svg\b[\s\S]*</svg\s*>\s*", text, re.I):
                blocks = [(0, len(text), None, "svg")]
            elif assembled := consolidated_review(text):
                start, end, target = assembled
                yield part, prefix + start, prefix + end, target
                continue
            else:
                blocks = list(code_blocks(text))
            seen = set()
            for begin, end, named, kind in reversed(blocks):
                # Unnamed JSON is frequently response data rather than a file.
                if kind == "json" and not named:
                    continue
                if not text[begin:end].strip():
                    continue
                if kind == "html":
                    revision = latest_document_start(text[begin:end])
                    if revision is None:
                        continue
                    begin += revision
                fallback = "index.html" if kind == "html" else "code." + kind
                name = named or fallback
                # When the answer contains successive versions, only publish the last.
                if named:
                    if name in seen:
                        continue
                    seen.add(name)
                target = {"name": PurePosixPath(name).name, "source": text[begin:end]}
                if named and kind in {"js", "css"}:
                    target["dependency_path"] = named
                if kind == "html":
                    deps = {path: text[a:b] for a, b, path, lang in blocks if lang in {"js", "css"} and path}
                    siblings = [{"path": path, "content": content} for path, content in deps.items()]
                    if siblings:
                        target.update(preview_entry=name, preview_target=name,
                                      preview_files=[{"path": name, "content": target["source"]}, *siblings])
                try:
                    edit_target(target)
                    preview_context(target)
                except EditError:
                    continue
                yield part, prefix + begin, prefix + end, target


def locate_review(output):
    """Select one unambiguous entry point for offline replay tools."""
    targets = list(review_targets(output))
    entry = next((t for t in targets if t[-1]["name"].lower().endswith((".html", ".htm"))), None)
    return entry or (targets[0] if len(targets) == 1 else None)


async def review_generated_code(request, metadata, user_id, output, finish_reason):
    spec = metadata.get("coding_review")
    if not spec or finish_reason not in (None, "stop", "end_turn"):
        return None, False
    usage = None
    pending = []
    dependencies = {}
    try:
        # Verify dependencies first, then test each page with the revised sources.
        # Apply the replacements only after all workers finish, in reverse offset order.
        targets = list(review_targets(output))
        for index, (part, begin, end, target) in sorted(enumerate(targets),
                key=lambda item: "preview_files" in item[1][-1]):
            original = target["source"]
            for file in target.get("preview_files", []):
                file["content"] = dependencies.get((id(part), file["path"]), file["content"])
            target.update(workbench=True, instruction=spec["instruction"] or "Check the generated code for errors.",
                          project_context=spec["project_context"])
            revised, latest = await edit_completion(request, {"artifact_edit": target}, metadata,
                                                    spec["runtime_id"], user_id, True, reviewing=True)
            usage = latest or usage
            if target.get("consolidated"):
                if not target.get("review_browser_passed"):
                    continue
                marker = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", revised)), default=0))
                revised = f"{marker}html {target['name']}\n{revised.rstrip(chr(10))}\n{marker}"
            elif revised == original:
                continue
            elif original.endswith("\n") and not revised.endswith("\n"):
                revised += "\n"
            if path := target.get("dependency_path"):
                dependencies[id(part), path] = revised
            pending.append((index, revised))
    except Exception:
        log.exception("Could not review generated code; preserving the normal answer")
        if metadata.get("message_id"):
            pt = coding_language(request, metadata) == "pt-BR"
            await emit_coding_step(metadata, "O código original foi preservado." if pt
                                   else "The original code was preserved.", reviewing=True)
        return usage, False
    for index, revised in sorted(pending):
        part, begin, end, _ = targets[index]
        part["text"] = part["text"][:begin] + revised + part["text"][end:]
    return usage, bool(pending)
