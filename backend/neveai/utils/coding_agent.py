"""Capture review context without changing the normal chat request."""
import asyncio
import re

from neveai.utils.generated_code_review import visible_answer

INTEGRATIONS = (
    "voice", "web_search", "deep_search", "guided_learning", "file_generation",
    "stable_diffusion", "music_generation", "video_generation", "model3d_generation",
    "artifact_edit", "code_interpreter", "code_execution",
)


def eligible(form, features):
    return not any(features.get(key) for key in INTEGRATIONS) and not any(
        form.get(key) for key in ("tool_ids", "tool_servers", "terminal_id", "skill_ids")
    )


def bounded_context(messages):
    history = []
    for m in messages:
        if m.get("role") not in ("user", "assistant") or not isinstance(m.get("content"), str):
            continue
        content = visible_answer(m["content"]) if m["role"] == "assistant" else m["content"]
        value = re.sub(r"```[\s\S]*?```", "[code]", content).strip()
        if value:
            history.append({"role": m["role"], "text": value[:350]})
    if len(history) > 6:
        return history[:1] + history[-5:]
    return history


def request_scope(messages, target, parent=None, user_id=None):
    latest = next((m for m in reversed(messages) if m.get("role") == "user"), {})
    goal = latest.get("content")
    if isinstance(goal, list):
        goal = "\n".join(p["text"] for p in goal if isinstance(p, dict)
                         and p.get("type") == "text" and isinstance(p.get("text"), str))
    if not isinstance(goal, str):
        return None
    current_files = latest.get("files") if latest.get("files") is not None else (parent or {}).get("files")
    if user_id and any(isinstance(f, dict) and f.get('pastedText') for f in current_files or []):
        from types import SimpleNamespace
        from neveai.utils.middleware import _inline_clipboard_turns

        scoped_turn = {**latest, "content": goal, "files": current_files}
        try:
            _inline_clipboard_turns([scoped_turn], None, SimpleNamespace(id=user_id))
        except ValueError:
            return None  # Normal attachment processing reports inaccessible files.
        goal = scoped_turn["content"] or ""
    if not goal.strip():
        return None
    index = next(i for i in range(len(messages) - 1, -1, -1) if messages[i] is latest)
    return goal, bounded_context(messages[:index]), None


async def configure_review(form, metadata, hint, runtime_id, user_id):
    # Older clients may supply a target. Only output from the current turn can be reviewed.
    language = hint.get("language")
    if language in ("pt-BR", "en", "en-US"):
        metadata["coding_language"] = language
    parent = metadata.get("parent_message") or {}
    scoped = await asyncio.to_thread(request_scope, form.get("messages") or [], None, parent, user_id)
    goal, history, _ = scoped or ("", [], None)
    if len(goal) > 16384:
        goal = goal[:8192] + "\n[...]\n" + goal[-8185:]
    metadata["coding_review"] = {"runtime_id": runtime_id, "instruction": goal, "project_context": history}
