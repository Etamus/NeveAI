"""Read-only chat bridge for an explicit table request on one attached PDF page."""

import asyncio
import re
from threading import Lock

_READ_SLOT = Lock()

# These are intent cues, not a grammar for the whole question.
_PAGE = re.compile(r"\b(page|pagina|pag|pg|p)\.?\s*#?\s*([0-9]+)\b")
_JOIN = r"(?:[-\u2010-\u2015/,&;+.]|to|through|thru|and|or|e|ou|ate|a|ao|versus|vs\.?)"
_NON_READ = re.compile(
    r"\b(?:not|never|nao|ignore|instead|without|sem|don['\u2019]t|edit\w*|modif\w*|alter\w*|atualiz\w*|"
    r"updat\w*|delet\w*|remov\w*|apagu\w*|save|salv\w*|export\w*|writ\w*|escrev\w*|rewrite|"
    r"create|cri[ae]\w*|generate|ger[ae]\w*|insert\w*|insir\w*|replace|substitu\w*|convert\w*|"
    r"converta|correct|corrij\w*|add|adicion\w*|preench\w*|send|envi\w*|change the|format\w*|reord\w*|"
    r"then|depois|paragraphs?|paragrafos?|footnotes?|rodape)\b"
)
_READ = re.compile(
    r"(?:^|[:,]\s*)(?:(?:please|por favor),?\s+)?(?:(?:can|could|would) you (?:please )?|"
    r"pode(?:ria)? (?:por favor )?)?(?:read|compare|ler|leia|comparar|tell me|show|liste|mostre|informe|diga)\b"
)
_QUESTION = re.compile(r"\b(?:what|which|who|how (?:many|much)|qual|quais|quem|quant[oa]s?|o que)\b")
_DATA = re.compile(
    r"\b(?:totals?|tota(?:l|is)|subtotals?|saldos?|balances?|amounts?|valor(?:es)?|values?|"
    r"rows?|linhas?|columns?|colunas?|cells?|celulas?|entries|dados|custos?|costs?|prices?|precos?|"
    r"percent\w*|maior|menor|highest|lowest|diferenc\w*|differenc\w*|listed|consta\w*|mostra\w*|shows?)\b"
)


def requested_page(text):
    if not isinstance(text, str) or not 0 < len(text) <= 256 or "tab" not in text.lower():
        return None
    from unicodedata import combining, normalize

    text = " ".join("".join(c for c in normalize("NFD", text.casefold()) if not combining(c)).split())
    pages = list(_PAGE.finditer(text))
    tables = list(re.finditer(r"\b(?:table|tabela)\b", text))
    if len(pages) != 1 or len(tables) != 1 or _NON_READ.search(text):
        return None
    page, table = pages[0], tables[0]
    number = page[2]
    if (len(number) > 3 or not 1 <= int(number) <= 100
            or re.search(r"\b(?:pages?|paginas?|pags?|pp|tables|tabelas)\b", text[:page.start()] + " " + text[page.end():])
            or re.search(r"\d\s*" + _JOIN + r"\s*(?:the |a )?$", text[:page.start()])
            or re.match(r"\s*(?:" + _JOIN + r"\s*)*\d", text[page.end():])):
        return None
    # Do not combine an unrelated question with a separate mention of a table/page.
    sentence = (text[:page.start()] + "PAGE" + text[page.end():]).rstrip(".?! ")
    if re.search(r"[?!;]|\.(?=\s)", sentence) or re.search(r"\b(?:as a table|em (?:uma )?tabela|table of contents)\b", text):
        return None
    if table.end() <= page.start():
        link = text[table.end():page.start()].strip()
        if link and any(w not in {"on", "in", "at", "from", "of", "the", "shown", "pdf", "na", "da", "de",
                                  "desta", "do", "no", "presente", "exibida"} for w in link.split()):
            return None
    elif len(text[page.end():table.start()]) > 96 or not re.search(
        r"\b(?:in|from|of|read|compare|na|da|leia|ler|segundo) (?:the |this |a |esta )?$", text[:table.start()]
    ):
        return None
    refers_to_table = re.search(r"\b(?:in|from|of|according to|na|da|nesta|desta|segundo|conforme) (?:the |this |a |esta )?$",
                                text[:table.start()])
    if _READ.search(text) or (_QUESTION.search(text) and (refers_to_table or _DATA.search(text))):
        return int(number)
    return None


async def prepare_table_read(files, body, user, direct_limit, render_source=None):
    """Return retrieval-only refs and at most one supplement; never mutate the request."""
    meta = body.get("metadata") or {}
    messages = body.get("messages") or []
    if len(files) != 1 or len(meta.get("files") or []) != 1 or not messages or meta.get("task") or meta.get("continue_response"):
        return files, ()
    item, last = files[0], messages[-1]
    if item.get("type") != "file" or last.get("role") != "user" or not isinstance(item.get("id"), str):
        return files, ()
    hint = item.get("name")
    if isinstance(hint, str) and hint and not hint.casefold().endswith(".pdf"):
        return files, ()
    text = last.get("content")
    if isinstance(text, list) and len(text) == 1 and isinstance(text[0], dict) and text[0].get("type") == "text":
        text = text[0].get("text")
    page = requested_page(text)
    if page is None or not 0 < len(item["id"]) <= 128:
        return files, ()
    for scope in (last.get("files"), meta.get("file_generation_inputs")):
        if scope is not None and (len(scope) != 1 or not isinstance(scope[0], dict) or scope[0].get("id") != item["id"]):
            return files, ()
    if render_source is None:
        from neveai.utils.middleware import get_source_context
        render_source = get_source_context
    return await asyncio.to_thread(_authorized_table_read, item, page, user, direct_limit, render_source)


def _authorized_table_read(item, page, user, direct_limit, render_source):
    from neveai.models.files import Files
    from neveai.retrieval.pdf_pages import PAGE_MAP
    from neveai.utils.access_control.files import has_access_to_file

    try:
        record = Files.get_file_by_id(item["id"])
        if not record or not (record.user_id == user.id or user.role == "admin"
                              or has_access_to_file(record.id, "read", user)):
            return [], ()
    except Exception:
        return [], ()  # Never fall back to a client-supplied body after an ACL error.

    ref = {"type": "file", "id": record.id, "name": record.filename}
    if item.get("context") == "full":
        ref["context"] = "full"
    if not record.filename.casefold().endswith(".pdf"):
        return [item], ()
    data = record.data or {}
    if not isinstance(data.get("content"), str) or not data["content"].strip():
        return [ref], ()  # No stored original to accompany a supplement.
    meta = {key: fields[key] for fields in (record.meta, data.get("metadata")) if isinstance(fields, dict)
            for key in (PAGE_MAP, "partial_pages", "partial_page_count") if key in fields}
    stored_chars = len(data["content"])
    if stored_chars <= direct_limit:
        ref["file"] = {"data": {"content": data["content"], "metadata": meta}}
        budget = direct_limit - stored_chars
    else:
        budget = min(2048, direct_limit // 8)
    supplement = {"source": {"type": "file", "id": record.id, "name": record.filename}, "document": [""],
                  "metadata": [{"file_id": record.id, "name": record.filename, "source": record.filename,
                                "page": page - 1, "source_kind": "pdf_table",
                                **{k: meta[k] for k in ("partial_pages", "partial_page_count") if k in meta}}]}
    budget -= len(render_source([supplement]))  # Charge the actual citation wrapper, too.
    if budget < len("<table></table>") or not _READ_SLOT.acquire(blocking=False):
        return [ref], ()
    try:
        html = _read_local_table(record.path, page)
    except Exception:
        html = None  # Optional read failures leave the authorized original available.
    finally:
        _READ_SLOT.release()
    if not html or len(html) > budget:
        return [ref], ()
    supplement["document"] = [html]
    return [ref], (supplement,)


def fits_retrieved_passages(sources, supplement_chars, limit):
    remaining = limit - supplement_chars
    for source in sources:
        for doc in source.get("document", ()):
            if not isinstance(doc, str) or len(doc) > remaining:
                return False
            remaining -= len(doc)
    return bool(sources) and remaining >= 0


def _read_local_table(stored_path, page):
    import os
    import stat
    import sys
    from pathlib import Path

    if sys.platform != "win32" or not isinstance(stored_path, str):
        return None
    from neveai.config import UPLOAD_DIR
    from neveai.retrieval.pdf_tables import MAX_PDF_BYTES, extract_complex_table_html
    import win32file

    path, root = Path(stored_path), Path(UPLOAD_DIR).absolute()
    if (not path.is_absolute() or path.anchor.startswith("\\\\") or path.parent != root
            or path.is_reserved() or ":" in path.name or win32file.GetDriveType(path.anchor) not in
            (win32file.DRIVE_FIXED, win32file.DRIVE_REMOVABLE, win32file.DRIVE_RAMDISK)):
        return None
    # Reject junctions and links before traversing them, including network-backed targets.
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return None
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_PDF_BYTES:
        return None
    with path.open("rb") as stream:
        current = os.fstat(stream.fileno())
        if not os.path.samestat(info, current) or not 0 < current.st_size <= MAX_PDF_BYTES:
            return None
        pdf = stream.read(MAX_PDF_BYTES + 1)
    return extract_complex_table_html(pdf, page_number=page, enabled=True)
