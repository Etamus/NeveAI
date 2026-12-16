import logging
import os
import shutil
import uuid
import json
from pathlib import Path
from typing import Optional
from urllib.parse import quote
import asyncio

from fastapi import (
    BackgroundTasks,
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
    Query,
)

from fastapi.responses import FileResponse, StreamingResponse
from PIL.Image import DecompressionBombError
from sqlalchemy.orm import Session
from neveai.utils.db_work import session_route, db_work
from neveai.utils.file_queries import (
    artifact_source_response, artifact_source_rows, file_process_state, files_without_content, generated_files_response,
)
from neveai.internal.db import get_session, SessionLocal

from neveai.constants import ERROR_MESSAGES
from neveai.retrieval.vector.factory import VECTOR_DB_CLIENT

from neveai.models.users import Users
from neveai.models.files import (
    File as StoredFile,
    FileForm,
    FileModel,
    FileModelResponse,
    FileUpdateForm,
    Files,
)
import neveai.models.chats
from neveai.models.knowledge import Knowledges
import neveai.models.groups
import neveai.models.access_grants


from neveai.routers.retrieval import ProcessFileForm, process_file
from neveai.routers.audio import transcribe

from neveai.storage.provider import Storage


from neveai.config import BYPASS_ADMIN_ACCESS_CONTROL, CACHE_DIR
from neveai.utils.auth import get_admin_user, get_verified_user
from neveai.utils.misc import calculate_sha256_string, strict_match_mime_type
from neveai.utils.file_thumbnails import get_image_thumbnail
from pydantic import BaseModel

log = logging.getLogger(__name__)

router = APIRouter()


from neveai.utils.access_control.files import has_access_to_file


def _clear_directory_contents(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for item in directory.iterdir():
        if item.is_dir() and not item.is_symlink():
            shutil.rmtree(item)
        else:
            item.unlink(missing_ok=True)


def _clear_generated_media_cache() -> None:
    from neveai.routers.music_generation import ACE_STEP_TEMP_DIR
    from neveai.routers.stable_diffusion import IMAGE_INPUT_DIR, IMAGE_OUTPUT_DIR
    from neveai.routers.video_generation import COMFYUI_INPUT, COMFYUI_OUTPUT, COMFYUI_TEMP

    for directory in (
        IMAGE_OUTPUT_DIR,
        IMAGE_INPUT_DIR,
        ACE_STEP_TEMP_DIR,
        COMFYUI_OUTPUT,
        COMFYUI_INPUT,
        COMFYUI_TEMP,
    ):
        _clear_directory_contents(directory)

############################
# Upload File
############################


def _is_text_file(file_path: str, chunk_size: int = 8192) -> bool:
    """Check if a file is likely a text file by reading a chunk and validating UTF-8.

    This catches files whose extensions are mis-mapped by mimetypes/browsers
    (e.g. TypeScript .ts → video/mp2t) without maintaining an extension whitelist.
    """
    try:
        resolved = Storage.get_file(file_path)
        with open(resolved, "rb") as f:
            chunk = f.read(chunk_size)
        if not chunk:
            return False
        # Null bytes are a strong indicator of binary content
        if b"\x00" in chunk:
            return False
        chunk.decode("utf-8")
        return True
    except (UnicodeDecodeError, Exception):
        return False


CLIPBOARD_FILENAME = "Texto colado.txt"


def _store_clipboard_upload(file_item, metadata, db) -> bool:
    if not (isinstance(metadata, dict) and metadata.get("pastedText") is True
            and file_item.filename == CLIPBOARD_FILENAME
            and file_item.meta.get("content_type") == "text/plain"):
        return False

    try:
        # TextLoader normalizes text. The clipboard is also the original user prompt.
        with open(Storage.get_file(file_item.path), encoding="utf-8", newline="") as stream:
            content = stream.read()
    except (OSError, UnicodeError):
        return False
    if not content or "\x00" in content:
        return False

    from neveai.retrieval.upload_progress import extraction_progress
    extraction_progress(25)
    digest = calculate_sha256_string(content)
    extraction_progress(75)
    saved = Files.update_file_by_id(file_item.id, FileUpdateForm(
        hash=digest,
        data={"content": content, "status": "completed"},
        meta={"clipboard_index": "deferred"},
    ), db=db)
    if not saved:
        raise RuntimeError("Could not store clipboard text")
    return True


def clipboard_retrieval_records(file_ids, full_context, user, db):
    """Only project server-written markers; never load unrelated document bodies."""
    index = StoredFile.meta["clipboard_index"].as_string()
    rows = db.query(StoredFile.id, StoredFile.user_id, index).filter(
        StoredFile.id.in_(file_ids), StoredFile.filename == CLIPBOARD_FILENAME,
        index.in_(("deferred", "indexed")),
    ).all()
    records = {}
    for file_id, owner, state in rows:
        if owner != user.id and user.role != "admin" and not has_access_to_file(file_id, "read", user, db=db):
            records[file_id] = None
        elif state == "deferred" or full_context:
            record = Files.get_file_by_id(file_id, db=db)
            records[file_id] = (state, (record.data or {}).get("content")) if record else None
        else:
            records[file_id] = (state, None)
    return records


AVI_TYPES = {"video/avi", "video/x-msvideo", "video/msvideo", "video/vnd.avi", "application/x-troff-msvideo"}
VIDEO_CONTAINERS = {
    "mp4": ("mov", {"video/mp4", "video/x-m4v"}, {".mp4", ".m4v"}),
    "mov": ("mov", {"video/quicktime"}, {".mov"}),
    "webm": ("matroska", {"video/webm"}, {".webm"}),
    "mkv": ("matroska", {"video/x-matroska", "video/matroska"}, {".mkv"}),
    "avi": ("avi", AVI_TYPES, {".avi"}),
}


def _video_attachment_content(request, path, metadata, user, label, container):
    import av

    try:
        with av.open(path, format=container, options={"protocol_whitelist": "file"}) as media:
            video = next(iter(media.streams.video), None)
            audio = next(iter(media.streams.audio), None)
            if not video and not audio:
                raise ValueError("No media streams")
            parts = [label.upper()]
            if media.duration:
                parts.append(f"{media.duration / av.time_base:.2f} s")
            if video:
                parts.append(f"Video: {video.codec_context.name} {video.width}x{video.height}")
            if audio:
                parts.append(f"Audio: {audio.codec_context.name} {audio.rate} Hz")
    except (av.FFmpegError, ValueError, EOFError) as exc:
        if label == "avi":
            raise ValueError("Could not read this AVI file.") from exc
        raise ValueError("Could not read this video file.") from exc
    if audio:
        transcript = transcribe(request, path, metadata, user, container_format=container)
        if transcript.get("text"):
            parts.append(transcript["text"])
    return "\n".join(parts)


def process_uploaded_file(
    request,
    file,
    file_path,
    file_item,
    file_metadata,
    user,
    db: Optional[Session] = None,
):
    def _process_handler(db_session):
        try:
            content_type = file.content_type
            mime = (content_type or "").partition(";")[0].strip().lower()
            suffix = os.path.splitext(file_item.filename)[1].lower()
            for label, (container, aliases, suffixes) in VIDEO_CONTAINERS.items():
                if mime not in aliases and not (mime in {"", "application/octet-stream"} and suffix in suffixes):
                    continue
                supported = getattr(request.app.state.config, "STT_SUPPORTED_CONTENT_TYPES", [])
                if supported and not any(strict_match_mime_type(supported, alias) for alias in aliases):
                    reported_mime = mime if mime.startswith("video/") else sorted(aliases)[0]
                    raise ValueError(f"File type {reported_mime} is not supported for processing")
                content = _video_attachment_content(
                    request, Storage.get_file(file_path), file_metadata, user, label, container
                )
                process_file(request, ProcessFileForm(file_id=file_item.id, content=content), user=user, db=db_session)
                return

            # Detect mis-labeled text files (e.g. .ts → video/mp2t)
            if content_type and content_type.startswith(("image/", "video/")):
                if _is_text_file(file_path):
                    content_type = "text/plain"

            if content_type:
                stt_supported_content_types = getattr(
                    request.app.state.config, "STT_SUPPORTED_CONTENT_TYPES", []
                )

                if strict_match_mime_type(stt_supported_content_types, content_type):
                    file_path_processed = Storage.get_file(file_path)
                    result = transcribe(
                        request, file_path_processed, file_metadata, user
                    )

                    process_file(
                        request,
                        ProcessFileForm(
                            file_id=file_item.id, content=result.get("text", "")
                        ),
                        user=user,
                        db=db_session,
                    )
                elif not content_type.startswith(("image/", "video/")):
                    if _store_clipboard_upload(file_item, file_metadata, db_session):
                        return
                    process_file(
                        request,
                        ProcessFileForm(file_id=file_item.id),
                        user=user,
                        db=db_session,
                    )
                else:
                    raise Exception(
                        f"File type {content_type} is not supported for processing"
                    )
            else:
                log.info(
                    f"File type {file.content_type} is not provided, but trying to process anyway"
                )
                process_file(
                    request,
                    ProcessFileForm(file_id=file_item.id),
                    user=user,
                    db=db_session,
                )

        except Exception as e:
            log.error(f"Error processing file: {file_item.id}")
            Files.update_file_data_by_id(
                file_item.id,
                {
                    "status": "failed",
                    "error": str(e.detail) if hasattr(e, "detail") else str(e),
                },
                db=db_session,
            )

    from neveai.retrieval.upload_progress import track
    with track(file_item.id):
        if db:
            _process_handler(db)
        else:
            with SessionLocal() as db_session:
                _process_handler(db_session)


@router.post("/", response_model=FileModelResponse)
@session_route
def upload_file(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    metadata: Optional[dict | str] = Form(None),
    process: bool = Query(True),
    process_in_background: bool = Query(True),
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    return upload_file_handler(
        request,
        file=file,
        metadata=metadata,
        process=process,
        process_in_background=process_in_background,
        user=user,
        background_tasks=background_tasks,
        db=db,
    )


def upload_file_handler(
    request: Request,
    file: UploadFile = File(...),
    metadata: Optional[dict | str] = Form(None),
    process: bool = Query(True),
    process_in_background: bool = Query(True),
    user=Depends(get_verified_user),
    background_tasks: Optional[BackgroundTasks] = None,
    db: Optional[Session] = None,
):
    log.info(f"file.content_type: {file.content_type} {process}")

    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except json.JSONDecodeError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.DEFAULT("Invalid metadata format"),
            )
    file_metadata = metadata if metadata else {}

    try:
        unsanitized_filename = file.filename
        filename = os.path.basename(unsanitized_filename)

        file_extension = os.path.splitext(filename)[1]
        # Remove the leading dot from the file extension
        file_extension = file_extension[1:] if file_extension else ""

        if process and request.app.state.config.ALLOWED_FILE_EXTENSIONS:
            allowed_extensions = [
                ext for ext in request.app.state.config.ALLOWED_FILE_EXTENSIONS if ext
            ]

            if file_extension not in allowed_extensions:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=ERROR_MESSAGES.DEFAULT(
                        f"File type {file_extension} is not allowed"
                    ),
                )

        # replace filename with uuid
        id = str(uuid.uuid4())
        name = filename
        filename = f"{id}_{filename}"
        content_size, file_path = Storage.upload_file(
            file.file,
            filename,
            {
                "NeveAI-User-Email": user.email,
                "NeveAI-User-Id": user.id,
                "NeveAI-User-Name": user.name,
                "NeveAI-File-Id": id,
            },
        )

        file_item = Files.insert_new_file(
            user.id,
            FileForm(
                **{
                    "id": id,
                    "filename": name,
                    "path": file_path,
                    "data": {
                        **({"status": "pending"} if process else {}),
                    },
                    "meta": {
                        "name": name,
                        "content_type": (
                            file.content_type
                            if isinstance(file.content_type, str)
                            else None
                        ),
                        "size": content_size,
                        "data": file_metadata,
                    },
                }
            ),
            db=db,
        )

        if process:
            if background_tasks and process_in_background:
                background_tasks.add_task(
                    process_uploaded_file,
                    request,
                    file,
                    file_path,
                    file_item,
                    file_metadata,
                    user,
                )
                return {"status": True, **file_item.model_dump()}
            else:
                process_uploaded_file(
                    request,
                    file,
                    file_path,
                    file_item,
                    file_metadata,
                    user,
                    db=db,
                )
                return {"status": True, **file_item.model_dump()}
        else:
            if file_item:
                return file_item
            else:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=ERROR_MESSAGES.DEFAULT("Error uploading file"),
                )

    except HTTPException as e:
        raise e
    except Exception as e:
        log.exception(e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.DEFAULT("Error uploading file"),
        )


############################
# List Files
############################


@router.get("/", response_model=list[FileModelResponse])
@session_route
def list_files(
    user=Depends(get_verified_user),
    content: bool = Query(True),
    db: Session = Depends(get_session),
):
    if not content:
        user_id = None if user.role == "admin" and BYPASS_ADMIN_ACCESS_CONTROL else user.id
        return files_without_content(user_id=user_id, db=db)
    if user.role == "admin" and BYPASS_ADMIN_ACCESS_CONTROL:
        files = Files.get_files(db=db)
    else:
        files = Files.get_files_by_user_id(user.id, db=db)

    return files


############################
# Search Files
############################


@router.get("/generated")
@session_route
def list_generated_files(
    request: Request,
    kind: str = Query("all", pattern="^(all|image|video|audio|document)$"),
    query: str = Query("", max_length=200),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=1000),
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    rows = Files.get_generated_files(user.id, kind, query, skip, limit, db=db)
    return generated_files_response(rows, request.headers.get("if-none-match", ""))


@router.get("/artifact-sources")
@session_route
def artifact_source_index(user=Depends(get_verified_user), db: Session = Depends(get_session)):
    return artifact_source_rows(user.id, db)


@router.get("/artifact-sources/{source_id}")
@session_route
def artifact_source(source_id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)):
    return artifact_source_response(user.id, source_id, db)


@router.get("/search", response_model=list[FileModelResponse])
@session_route
def search_files(
    filename: str = Query(
        ...,
        description="Filename pattern to search for. Supports wildcards such as '*.txt'",
    ),
    content: bool = Query(True),
    skip: int = Query(0, ge=0, description="Number of files to skip"),
    limit: int = Query(
        100, ge=1, le=1000, description="Maximum number of files to return"
    ),
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    """
    Search for files by filename with support for wildcard patterns.
    Uses SQL-based filtering with pagination for better performance.
    """
    # Determine user_id: null for admin with bypass (search all), user.id otherwise
    user_id = (
        None if (user.role == "admin" and BYPASS_ADMIN_ACCESS_CONTROL) else user.id
    )

    # Use optimized database query with pagination
    query_files = Files.search_files if content else files_without_content
    files = query_files(
        user_id=user_id,
        filename=filename,
        skip=skip,
        limit=limit,
        db=db,
    )

    if not files:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No files found matching the pattern.",
        )

    return files


############################
# Delete All Files
############################


@router.delete("/all")
@session_route
def delete_all_files(
    user=Depends(get_admin_user), db: Session = Depends(get_session)
):
    result = Files.delete_all_files(db=db)
    if result:
        try:
            Storage.delete_all_files()
            VECTOR_DB_CLIENT.reset()
            _clear_generated_media_cache()
        except Exception as e:
            log.exception(e)
            log.error("Error deleting files")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.DEFAULT("Error deleting files"),
            )
        return {"message": "All files deleted successfully"}
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ERROR_MESSAGES.DEFAULT("Error deleting files"),
        )


############################
# Get File By Id
############################


@router.get("/{id}", response_model=Optional[FileModel])
@session_route
def get_file_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    file = Files.get_file_by_id(id, db=db)

    if not file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )

    if (
        file.user_id == user.id
        or user.role == "admin"
        or has_access_to_file(id, "read", user, db=db)
    ):
        if file.filename.lower().endswith('.pdf') and file.path and file.data:
            from neveai.retrieval.pdf_layout import repair_pdf_content
            content = file.data.get('content', '')
            if isinstance(content, str):
                repaired = repair_pdf_content(file.path, content)
                if repaired != content:
                    file = file.model_copy(update={'data': {**file.data, 'content': repaired}})
        return file
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )


def _authorized_file_process_state(id, user, db):
    state = file_process_state(id, db)
    if state:
        state["allowed"] = (
            state["user_id"] == user.id or user.role == "admin"
            or has_access_to_file(id, "read", user, db=db)
        )
    return state


@router.get("/{id}/process/status")
async def get_file_process_status(
    id: str,
    stream: bool = Query(False),
    user=Depends(get_verified_user),
):
    file = await db_work(_authorized_file_process_state, id, user)

    if not file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )

    if (
        file["user_id"] == user.id
        or user.role == "admin"
        or file["allowed"]
    ):
        if stream:
            MAX_FILE_PROCESSING_DURATION = 3600 * 2

            async def event_stream(file_id):
                from neveai.retrieval.upload_progress import events
                from contextlib import aclosing
                async with aclosing(events(file_id, lambda: db_work(file_process_state, file_id), MAX_FILE_PROCESSING_DURATION)) as updates:
                    async for event in updates:
                        yield f"data: {json.dumps(event)}\n\n"

            return StreamingResponse(
                event_stream(file["id"]),
                media_type="text/event-stream",
            )
        else:
            return {"status": file["status"] if file["has_status"] else "pending"}
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )


############################
# Get File Data Content By Id
############################


@router.get("/{id}/data/content")
@session_route
def get_file_data_content_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    file = Files.get_file_by_id(id, db=db)

    if not file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )

    if (
        file.user_id == user.id
        or user.role == "admin"
        or has_access_to_file(id, "read", user, db=db)
    ):
        return {"content": file.data.get("content", "")}
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )


############################
# Update File Data Content By Id
############################


class ContentForm(BaseModel):
    content: str


@router.post("/{id}/data/content/update")
@session_route
def update_file_data_content_by_id(
    request: Request,
    id: str,
    form_data: ContentForm,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    file = Files.get_file_by_id(id, db=db)

    if not file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )

    if (
        file.user_id == user.id
        or user.role == "admin"
        or has_access_to_file(id, "write", user, db=db)
    ):
        try:
            process_file(
                request,
                ProcessFileForm(file_id=id, content=form_data.content),
                user=user,
                db=db,
            )
            file = Files.get_file_by_id(id=id, db=db)
        except Exception as e:
            log.exception(e)
            log.error(f"Error processing file: {file.id}")

        # Propagate content change to all knowledge collections referencing
        # this file.  Without this the old embeddings remain in the knowledge
        # collection and RAG returns both stale and current data (#20558).
        knowledges = Knowledges.get_knowledges_by_file_id(id, db=db)
        for knowledge in knowledges:
            try:
                # Remove old embeddings for this file from the KB collection
                VECTOR_DB_CLIENT.delete(
                    collection_name=knowledge.id, filter={"file_id": id}
                )
                # Re-add from the now-updated file-{file_id} collection
                process_file(
                    request,
                    ProcessFileForm(file_id=id, collection_name=knowledge.id),
                    user=user,
                    db=db,
                )
            except Exception as e:
                log.warning(
                    f"Failed to update knowledge {knowledge.id} after "
                    f"content change for file {id}: {e}"
                )

        return {"content": file.data.get("content", "")}
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )


############################
# Get File Content By Id
############################


@router.get("/{id}/thumbnail")
@session_route
def get_file_thumbnail_by_id(
    id: str,
    user=Depends(get_verified_user),
    db: Session = Depends(get_session),
):
    file = Files.get_file_by_id(id, db=db)
    if not file or not (
        file.user_id == user.id
        or user.role == "admin"
        or has_access_to_file(id, "read", user, db=db)
    ):
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)

    if not file.path:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
    mime = (file.meta or {}).get("content_type") or ""
    if not isinstance(mime, str) or not mime.startswith("image/"):
        raise HTTPException(status_code=415, detail="Image thumbnail unavailable")
    try:
        source = Path(Storage.get_file(file.path))
        thumbnail = get_image_thumbnail(source, CACHE_DIR / "library-thumbnails")
        return FileResponse(
            thumbnail,
            media_type="image/webp",
            headers={"Cache-Control": "private, max-age=3600", "Vary": "Cookie, Authorization"},
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=ERROR_MESSAGES.NOT_FOUND)
    except (OSError, ValueError, DecompressionBombError):
        log.debug("Image thumbnail unavailable for file %s", id, exc_info=True)
        raise HTTPException(status_code=415, detail="Image thumbnail unavailable")


@router.get("/{id}/content")
@session_route
def get_file_content_by_id(
    id: str,
    user=Depends(get_verified_user),
    attachment: bool = Query(False),
    db: Session = Depends(get_session),
):
    file = Files.get_file_by_id(id, db=db)

    if not file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )

    if (
        file.user_id == user.id
        or user.role == "admin"
        or has_access_to_file(id, "read", user, db=db)
    ):
        try:
            file_path = Storage.get_file(file.path)
            file_path = Path(file_path)

            # Check if the file already exists in the cache
            if file_path.is_file():
                # Handle Unicode filenames
                filename = file.meta.get("name", file.filename)
                encoded_filename = quote(filename)  # RFC5987 encoding

                content_type = file.meta.get("content_type")
                filename = file.meta.get("name", file.filename)
                encoded_filename = quote(filename)
                headers = {}

                if attachment:
                    headers["Content-Disposition"] = (
                        f"attachment; filename*=UTF-8''{encoded_filename}"
                    )
                else:
                    if content_type == "application/pdf" or filename.lower().endswith(
                        ".pdf"
                    ):
                        headers["Content-Disposition"] = (
                            f"inline; filename*=UTF-8''{encoded_filename}"
                        )
                        content_type = "application/pdf"
                    elif content_type != "text/plain":
                        headers["Content-Disposition"] = (
                            f"attachment; filename*=UTF-8''{encoded_filename}"
                        )

                return FileResponse(file_path, headers=headers, media_type=content_type)

            else:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=ERROR_MESSAGES.NOT_FOUND,
                )
        except HTTPException as e:
            raise e
        except Exception as e:
            log.exception(e)
            log.error("Error getting file content")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.DEFAULT("Error getting file content"),
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )


@router.get("/{id}/content/html")
@session_route
def get_html_file_content_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    file = Files.get_file_by_id(id, db=db)

    if not file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )

    file_user = Users.get_user_by_id(file.user_id, db=db)
    if not file_user.role == "admin":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )

    if (
        file.user_id == user.id
        or user.role == "admin"
        or has_access_to_file(id, "read", user, db=db)
    ):
        try:
            file_path = Storage.get_file(file.path)
            file_path = Path(file_path)

            # Check if the file already exists in the cache
            if file_path.is_file():
                log.info(f"file_path: {file_path}")
                return FileResponse(file_path)
            else:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=ERROR_MESSAGES.NOT_FOUND,
                )
        except HTTPException as e:
            raise e
        except Exception as e:
            log.exception(e)
            log.error("Error getting file content")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.DEFAULT("Error getting file content"),
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )


@router.get("/{id}/content/{file_name}")
@session_route
def get_file_content_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    file = Files.get_file_by_id(id, db=db)

    if not file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )

    if (
        file.user_id == user.id
        or user.role == "admin"
        or has_access_to_file(id, "read", user, db=db)
    ):
        file_path = file.path

        # Handle Unicode filenames
        filename = file.meta.get("name", file.filename)
        encoded_filename = quote(filename)  # RFC5987 encoding
        headers = {
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}"
        }

        if file_path:
            file_path = Storage.get_file(file_path)
            file_path = Path(file_path)

            # Check if the file already exists in the cache
            if file_path.is_file():
                return FileResponse(file_path, headers=headers)
            else:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=ERROR_MESSAGES.NOT_FOUND,
                )
        else:
            # File path doesn’t exist, return the content as .txt if possible
            file_content = file.content.get("content", "")
            file_name = file.filename

            # Create a generator that encodes the file content
            def generator():
                yield file_content.encode("utf-8")

            return StreamingResponse(
                generator(),
                media_type="text/plain",
                headers=headers,
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )


############################
# Delete File By Id
############################


@router.delete("/{id}")
@session_route
def delete_file_by_id(
    id: str, user=Depends(get_verified_user), db: Session = Depends(get_session)
):
    file = Files.get_file_by_id(id, db=db)

    if not file:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )

    if (
        file.user_id == user.id
        or user.role == "admin"
        or has_access_to_file(id, "write", user, db=db)
    ):

        # Clean up KB associations and embeddings before deleting
        knowledges = Knowledges.get_knowledges_by_file_id(id, db=db)
        for knowledge in knowledges:
            # Remove KB-file relationship
            Knowledges.remove_file_from_knowledge_by_id(knowledge.id, id, db=db)
            # Clean KB embeddings (same logic as /knowledge/{id}/file/remove)
            try:
                VECTOR_DB_CLIENT.delete(
                    collection_name=knowledge.id, filter={"file_id": id}
                )
                if file.hash:
                    VECTOR_DB_CLIENT.delete(
                        collection_name=knowledge.id, filter={"hash": file.hash}
                    )
            except Exception as e:
                log.debug(f"KB embedding cleanup for {knowledge.id}: {e}")

        result = Files.delete_file_by_id(id, db=db)
        if result:
            try:
                Storage.delete_file(file.path)
                VECTOR_DB_CLIENT.delete(collection_name=f"file-{id}")
            except Exception as e:
                log.exception(e)
                log.error("Error deleting files")
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=ERROR_MESSAGES.DEFAULT("Error deleting files"),
                )
            return {"message": "File deleted successfully"}
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=ERROR_MESSAGES.DEFAULT("Error deleting file"),
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=ERROR_MESSAGES.NOT_FOUND,
        )
