"""Assemble source locally, preserving authored HTML outside the merge points."""
from html import escape
from html.parser import HTMLParser
from pathlib import PurePosixPath
import posixpath
import re
from urllib.parse import urlsplit


CONTINUATION = re.compile(r"\b(?:part(?:e)?\s+[2-9]\d*|continua(?:tion|[çc][ãa]o)|continued)\b", re.I)
DOCUMENT = re.compile(r"^\s*(?:<!doctype\s+html\b|<html[\s>])", re.I)
NEXT_DOCUMENT = re.compile(r"</html\s*>\s*(?:</think>\s*)?(?=<!doctype\s+html\b|<html[\s>])", re.I)
HTML_CLOSE = re.compile(r"</html\s*>", re.I)
CLASSIC = {"", "text/javascript", "application/javascript", "text/ecmascript", "application/ecmascript"}


class _SourceParser(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=False)
        self.lines = [0, *(m.end() for m in re.finditer("\n", source))]
        self.feed(source)
        self.close()

    def source_offset(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column


class WebMarkup(_SourceParser):
    def __init__(self, source):
        self.nodes = []
        self.closing = {}
        self.script = None
        super().__init__(source)

    def handle_starttag(self, tag, attrs):
        if tag not in ("script", "link", "base"):
            return
        start = self.source_offset()
        node = [tag, dict(attrs), start, start + len(self.get_starttag_text()), None]
        self.nodes.append(node)
        if tag == "script":
            self.script = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag == "script":
            self.script = None

    def handle_endtag(self, tag):
        start = self.source_offset()
        self.closing[tag] = start
        if tag == "script" and self.script:
            self.script[4] = start
            self.script = None


class _RevisionMarkup(_SourceParser):
    # HTMLParser already handles script, style and comments. Text in these
    # elements must not establish a document boundary either.
    CDATA_CONTENT_ELEMENTS = ("script", "style", "textarea", "title", "xmp", "iframe")

    def __init__(self, source):
        self.source = source
        self.latest = 0
        self.complete = 0
        super().__init__(source)

    def handle_endtag(self, tag):
        if tag != "html":
            return
        offset = self.source_offset()
        if closing := HTML_CLOSE.match(self.source, offset):
            self.complete = closing.end()
        if boundary := NEXT_DOCUMENT.match(self.source, offset):
            self.latest = boundary.end()


def latest_document_start(source):
    """Return the original offset, never concatenate independent page lifecycles."""
    if not DOCUMENT.match(source) or not NEXT_DOCUMENT.search(source):
        return 0
    try:
        markup = _RevisionMarkup(source)
    except (ValueError, AssertionError):
        return None
    if markup.latest and (markup.complete <= markup.latest or source[markup.complete:].strip()):
        return None
    return markup.latest


def local_path(url, entry):
    if not url or url.startswith("//"):
        return None
    try:
        url = urlsplit(url)
    except ValueError:
        return None
    if url.scheme or url.netloc or not url.path:
        return None
    path = url.path.lstrip("/") if url.path.startswith("/") else posixpath.join(posixpath.dirname(entry), url.path)
    path = posixpath.normpath(path)
    return None if path in ("", ".", "..") or path.startswith("../") else path


def source_parts(text, blocks):
    """Return a consolidated (source, filename), or decline an ambiguous merge.

    Blocks include the open/close fence positions, source positions, name and language.
    """
    if not 2 <= len(blocks) <= 32 or any(b[3] not in {"html", "js", "css"} for b in blocks):
        return None
    pages = [b for b in blocks if b[3] == "html"]
    if not pages:
        return None
    entry = pages[0][2] or "index.html"
    read = lambda block: text[block[0]:block[1]]
    html = read(pages[0])
    if latest_document_start(html) != 0:
        # Fall back to reviewing the last page with its named dependencies.
        # Consolidation would rewrite earlier revisions as well.
        return None
    if len(pages) > 1:
        if any(b[2] not in (None, pages[0][2]) or DOCUMENT.match(read(b)) for b in pages[1:]):
            return None  # Different documents and revisions are not continuations.
        for before, after in zip(pages, pages[1:]):
            if "html" in WebMarkup(html).closing or not CONTINUATION.search(text[before[5]:after[4]]):
                return None
            html += read(after)
        if "html" not in WebMarkup(html).closing:
            return None
    markup = WebMarkup(html)
    if any(tag == "base" for tag, *_ in markup.nodes):
        return None
    rest = [b for b in blocks if b[3] != "html"]
    named = {b[2]: b for b in rest if b[2]}
    if len(named) != sum(bool(b[2]) for b in rest):
        return None
    used = set()
    patches = []
    # Instructions naming a closing tag are stronger evidence than adjacency.
    gaps = {after: text[before[5]:after[4]] for before, after in zip(blocks, blocks[1:])}
    tail = [b for b in rest if not b[2] and b[0] > pages[-1][1] and CONTINUATION.search(gaps.get(b, ""))]
    for language, tag in (("js", "script"), ("css", "style")):
        pieces = [b for b in tail if b[3] == language and re.search(rf"</{tag}\s*>", gaps[b], re.I)]
        if pieces:
            if tag not in markup.closing or (tag == "script" and not any(
                t == tag and "src" not in attrs and (attrs.get("type") or "").lower() in CLASSIC | {"module"}
                and end == markup.closing[tag] for t, attrs, _, _, end in markup.nodes
            )):
                return None
            code = "".join(read(b) for b in pieces)
            if re.search(rf"</{tag}\b", code, re.I):
                return None
            offset = markup.closing[tag]
            patches.append((offset, offset, "\n" + code))
            used.update(pieces)
    deferred = []
    for tag, attrs, start, after, end in markup.nodes:
        if tag == "link" and "stylesheet" in (attrs.get("rel") or "").lower().split():
            kind, url = "css", attrs.get("href")
        elif tag == "script" and "src" in attrs and (attrs.get("type") or "").lower() in CLASSIC | {"module"}:
            kind, url = "js", attrs.get("src")
        else:
            continue
        path = local_path(url, entry)
        if not path:
            continue
        block = named.get(path)
        if not block:
            options = [b for b in rest if not b[2] and b[3] == kind and b not in used]
            block = options[0] if len(options) == 1 else None
        if not block or block[3] != kind:
            return None
        code = read(block)
        element = "style" if kind == "css" else "script"
        if re.search(rf"</{element}\b", code, re.I):
            return None
        if kind == "css":
            if set(attrs) - {"rel", "href", "media", "type", "title", "id"} or re.search(r"@import\b|url\s*\(", code, re.I):
                return None
            keep = {k: v for k, v in attrs.items() if k not in {"rel", "href"}}
        else:
            if end is None or set(attrs) - {"src", "type", "defer", "id", "nomodule"} or re.search(
                r"\bimport\s*(?:\(|[\w*{'\"])|\bexport\b[\s\S]*?\bfrom\s*['\"]", code
            ):
                return None
            after = html.index(">", end) + 1
            keep = {k: v for k, v in attrs.items() if k not in {"src", "defer"}}
        options = "".join(f' {k}="{escape(v, quote=True)}"' if v is not None else f" {k}" for k, v in keep.items())
        replacement = f"<{element}{options}>\n{code}</{element}>"
        if kind == "js" and "defer" in attrs and attrs.get("type") != "module":
            deferred.append(replacement)
            replacement = ""
        patches.append((start, after, replacement))
        used.add(block)
    for b in rest:
        if b in used:
            continue
        if sum(other[3] == b[3] for other in rest) != 1:
            return None
        tag = "style" if b[3] == "css" else "script"
        if tag == "script" and any(t == "script" and (attrs.get("type") or "").lower() in CLASSIC | {"module"}
                                   for t, attrs, *_ in markup.nodes):
            return None
        if tag == "style" and ("style" in markup.closing or any(
            t == "link" and "stylesheet" in (attrs.get("rel") or "").lower().split() for t, attrs, *_ in markup.nodes
        )):
            return None
        code = read(b)
        if re.search(rf"</{tag}\b", code, re.I) or b[3] == "js" and re.search(r"\b(?:import|export)\b", code):
            return None
        if b[3] == "css" and re.search(r"@import\b|url\s*\(", code, re.I):
            return None
        offset = markup.closing.get("head" if tag == "style" else "body", 0 if tag == "style" else len(html))
        patches.append((offset, offset, f"<{tag}>\n{code}</{tag}>\n"))
    if deferred:
        if "body" not in markup.closing:
            return None
        offset = markup.closing["body"]
        patches.append((offset, offset, "\n".join(deferred) + "\n"))
    for start, end, value in sorted(patches, key=lambda item: item[:2], reverse=True):
        html = html[:start] + value + html[end:]
    return html, PurePosixPath(entry).name
