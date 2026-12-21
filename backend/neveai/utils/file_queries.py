"""Small projections for file polling and content-free listings."""

import hashlib
import json
import re
import time
from collections import OrderedDict
from threading import Lock

from fastapi import HTTPException
from starlette.responses import JSONResponse, Response

from sqlalchemy import JSON, Text, and_, cast, func, literal, or_
from sqlalchemy.dialects.postgresql import JSONB

from neveai.constants import ERROR_MESSAGES
from neveai.models.files import File, FileModel, Files, previewable_revision
from neveai.models.chats import Chat, ChatMessage


# Only identities/timestamps survive a request, never chat bodies. Cache by owner
# and database; a cold worker or an evicted user can rebuild everything read-only.
_artifact_indexes = OrderedDict()
_artifact_lock = Lock()
_artifact_marker = re.compile(r"```|<(?:html|svg)", re.I)


def _saved_messages(payload):
    if not isinstance(payload, dict):
        return {}
    history = payload.get("history")
    messages = history.get("messages") if isinstance(history, dict) else None
    if isinstance(messages, dict) and messages:
        return {key: msg for key, msg in messages.items() if isinstance(msg, dict)}
    saved = {}
    if isinstance(payload.get("messages"), list):
        for i, msg in enumerate(payload["messages"]):
            if isinstance(msg, dict):
                mid = str(msg.get("id") or f"legacy-{i}")
                saved[mid] = msg
    return saved


def _legacy_sources(chat):
    for mid, msg in _saved_messages(chat.chat).items():
        if msg.get("role") != "assistant" or msg.get("done") is False:
            continue
        content = msg.get("content")
        if isinstance(content, str) and _artifact_marker.search(content):
            stamp = msg.get("timestamp")
            created = int(stamp) if isinstance(stamp, (int, float)) and 0 <= stamp < 10**16 else chat.created_at
            if created and created > 10_000_000_000:
                created //= 1000
            yield dict(id=f"{chat.id}-{mid}", chat_id=chat.id, created_at=created, updated_at=chat.updated_at), content


def _artifact_candidate(user_id, db):
    body = cast(ChatMessage.content, Text)
    string = (func.json_type(ChatMessage.content) == "text" if db.get_bind().dialect.name == "sqlite"
              else func.json_typeof(ChatMessage.content) == "string")
    return and_(ChatMessage.user_id == user_id, ChatMessage.role == "assistant", ChatMessage.done.is_(True),
                string, or_(body.contains("```"), body.ilike("%<html%"), body.ilike("%<svg%")))


def _changed_sources(user_id, ids, db):
    sources = {cid: {} for cid in ids}
    chats = db.query(Chat.id, Chat.created_at, Chat.updated_at, Chat.chat).filter(Chat.user_id == user_id, Chat.id.in_(ids))
    for chat in chats.yield_per(1):
        for row, _ in _legacy_sources(chat):
            sources[chat.id][row["id"]] = row
    # Every normalized row supersedes its legacy copy, even a draft or a
    # mismatched owner. Project the candidate flag, not the message content.
    rows = db.query(ChatMessage.id, ChatMessage.chat_id, ChatMessage.created_at, ChatMessage.updated_at,
                    _artifact_candidate(user_id, db).label("candidate")).join(Chat, Chat.id == ChatMessage.chat_id).filter(
        Chat.user_id == user_id, Chat.id.in_(ids))
    for mid, cid, created, updated, candidate in rows:
        if candidate:
            sources[cid][mid] = dict(id=mid, chat_id=cid, created_at=created, updated_at=updated)
        else:
            sources[cid].pop(mid, None)
    return sources


def artifact_source_rows(user_id, db):
    key = (db.get_bind(), user_id)
    with _artifact_lock:
        old = _artifact_indexes.get(key, {})
    revisions = db.query(Chat.id, Chat.created_at, Chat.updated_at, func.count(ChatMessage.id),
                         func.max(ChatMessage.updated_at)).outerjoin(ChatMessage, ChatMessage.chat_id == Chat.id).filter(
        Chat.user_id == user_id).group_by(Chat.id, Chat.created_at, Chat.updated_at)
    # Include saved revisions in the same lightweight index query. The file
    # content and any sibling files are needed only when rendering the preview.
    edits = db.query(Chat.id, File.created_at, File.updated_at, literal(None), literal(None),
                     File.id, File.filename, File.meta["display_name"].as_string(),
                     File.meta["content_type"].as_string(), File.meta["coding_project"]["entry"].as_string()).join(
        Chat, Chat.id == File.meta["chat_id"].as_string()).filter(
            Chat.user_id == user_id, File.user_id == user_id,
            File.meta["source"].as_string() == "artifact-edit", previewable_revision())
    index = revisions.add_columns(*(literal(None) for _ in range(5))).union_all(edits)
    now = int(time.time())
    current, changed, result = {}, {}, []
    for cid, created, updated, count, latest, fid, filename, title, mime, entry in index:
        if fid is not None:
            result.append(dict(id="edit:" + fid, chat_id=cid, created_at=created, updated_at=updated,
                               edit_file_id=fid, filename=filename, display_name=title,
                               content_type=mime, has_project=bool(entry)))
            continue
        revision = (created, updated, count, latest)
        if cid in old and old[cid][0] == revision:
            current[cid] = old[cid]
        else:
            changed[cid] = revision
    ids = list(changed)
    for offset in range(0, len(ids), 100):
        for cid, sources in _changed_sources(user_id, ids[offset:offset+100], db).items():
            current[cid] = (changed[cid], tuple(sources.values()))
    # Writes use second-resolution timestamps; don't reuse a still-changing second.
    with _artifact_lock:
        _artifact_indexes[key] = {cid: item for cid, item in current.items()
                                  if max(item[0][1] or 0, item[0][3] or 0) < now}
        _artifact_indexes.move_to_end(key)
        if len(_artifact_indexes) > 8:
            _artifact_indexes.popitem(last=False)
    result.extend(dict(row) for _, rows in current.values() for row in rows)
    return sorted(result,
                  key=lambda row: (row["created_at"] or 0, row["id"]), reverse=True)


def artifact_source_content(user_id, source_id, db):
    owned = db.query(ChatMessage).join(Chat, Chat.id == ChatMessage.chat_id).filter(
        Chat.user_id == user_id, ChatMessage.id == source_id)
    row = owned.with_entities(ChatMessage.content).filter(_artifact_candidate(user_id, db)).first()
    if row:
        return row.content
    if owned.with_entities(ChatMessage.id).first():
        return None
    # IDs can contain hyphens on both sides. Only inspect matching owned parents.
    chats = db.query(Chat.id, Chat.created_at, Chat.updated_at, Chat.chat).filter(
        Chat.user_id == user_id, func.substr(source_id, 1, func.length(Chat.id) + 1) == Chat.id + "-")
    for chat in chats:
        for row, content in _legacy_sources(chat):
            if row["id"] == source_id:
                return content
    return None


def artifact_source_response(user_id, source_id, db):
    content = artifact_source_content(user_id, source_id, db)
    if content is None:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
    return {"content": content}


def file_process_state(id, db):
    if db.bind.dialect.name == "sqlite":
        has_status = func.json_type(File.data, "$.status").is_not(None)
    elif db.bind.dialect.name == "postgresql":
        has_status = cast(File.data, JSONB).has_key("status")
    else:
        has_status = File.data["status"].as_string().is_not(None)
    row = db.query(
        File.id, File.user_id,
        has_status.label("has_status"),
        File.data["status"].label("status"),
        File.data["error"].label("error"),
    ).filter(File.id == id).first()
    return dict(row._mapping) if row else None


def files_without_content(user_id=None, filename=None, skip=0, limit=None, db=None):
    dialect = db.bind.dialect.name
    if dialect == "sqlite":
        data = func.json_remove(File.data, "$.content")
    elif dialect == "postgresql":
        data = cast(cast(File.data, JSONB).op("-")("content"), JSON)
    else:
        data = File.data
    columns = [column for column in File.__table__.columns if column.name != "data"]
    query = db.query(*columns, data.label("data"))
    if user_id is not None:
        query = query.filter(File.user_id == user_id)
    if filename is not None:
        pattern = Files._glob_to_like_pattern(filename)
        if pattern != "%":
            query = query.filter(File.filename.ilike(pattern, escape="\\"))
        query = query.order_by(File.created_at.desc(), File.id.desc())
    query = query.offset(skip)
    if limit is not None:
        query = query.limit(limit)
    result = []
    for row in query.all():
        item = dict(row._mapping)
        if isinstance(item["data"], str):
            item["data"] = json.loads(item["data"])
        if isinstance(item["data"], dict):
            item["data"] = {k: v for k, v in item["data"].items() if k != "content"}
        result.append(FileModel.model_validate(item))
    return result


def generated_files_response(rows, validator):
    result = JSONResponse(rows)
    tag = '"' + hashlib.sha256(result.body).hexdigest() + '"'
    headers = {"ETag": tag, "Cache-Control": "private, no-cache", "Vary": "Authorization, Cookie"}
    validators = validator.split(",")
    if any(value.strip().removeprefix("W/") in (tag, "*") for value in validators):
        return Response(status_code=304, headers=headers)
    result.headers.update(headers)
    return result
