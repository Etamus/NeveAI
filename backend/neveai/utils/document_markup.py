"""Visible text and its original byte ranges. Never serialize the surrounding markup."""

from bisect import bisect_right
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cached_property
from itertools import accumulate
from pathlib import Path
import re

from neveai.utils.generated_files import GeneratedFileError, _rtf_unicode_escape


class MarkupError(GeneratedFileError):
    pass


MAX_BYTES = 4_000_000
MAX_TOKENS = 200_000


@dataclass
class Run:
    # Each piece is (decoded text, start byte, end byte). Escapes are atomic.
    pieces: list
    codec: str
    uc: int = 1

    @cached_property
    def offsets(self):
        return list(accumulate(len(value) for value, _, _ in self.pieces))

    def boundary(self, index):
        i = bisect_right(self.offsets, index)
        if i == len(self.pieces):
            return self.pieces[-1][2]
        value, start, _ = self.pieces[i]
        inner = index - (self.offsets[i-1] if i else 0)
        if inner == 0:
            return start
        return start + (len(value[:inner].encode("utf-8")) if self.codec == "utf-8" else inner)

    def patches(self, old, new, fmt):
        if not new or re.search(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]", new):
            raise MarkupError("Use texto nao vazio sem quebras de linha ou controles neste trecho.")
        # Preserve the spelling of adjacent escapes, even in the selected run.
        left = 0
        while left < min(len(old), len(new)) and old[left] == new[left]:
            left += 1
        right = 0
        while right < min(len(old), len(new)) - left and old[-1-right] == new[-1-right]:
            right += 1
        before = old[left:len(old)-right]
        after = new[left:len(new)-right]
        if len(before) * len(after) > 2_000_000:
            raise MarkupError("Divida a substituicao em trechos menores.")
        # Two replacements in one run may surround a verbatim Unicode escape
        # or entity. Copy equal islands from the original bytes as well.
        for op, a, b, c, d in SequenceMatcher(None, before, after).get_opcodes():
            if op != "equal":
                yield self.boundary(left+a), self.boundary(left+b), self.encode(after[c:d], fmt)

    def encode(self, value, fmt):
        if fmt == "vtt":
            encoded = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").encode()
        else:
            def escape(c):
                if c in "\\{}":
                    return "\\" + c
                if ord(c) < 128:
                    return c
                return _rtf_unicode_escape(c).replace("?", "?" * self.uc or " ")
            encoded = "".join(escape(c) for c in value).encode("ascii")
        return encoded


_STAMP = rb"(?:[0-9]{2,9}:)?[0-5][0-9]:[0-5][0-9]\.[0-9]{3}"
_TIMING = re.compile(rb"(" + _STAMP + rb")[ \t]+-->[ \t]+(" + _STAMP + rb")(?:[ \t]+[^\r\n]*)?")
_ENTITY = {b"&amp;": "&", b"&lt;": "<", b"&gt;": ">", b"&nbsp;": "\xa0",
           b"&lrm;": "\u200e", b"&rlm;": "\u200f"}
_CUE_TOKEN = re.compile(rb"<[^<>\r\n]*>|&(?:amp|lt|gt|nbsp|lrm|rlm);|[^<&]+|&")


def _milliseconds(stamp):
    fields = stamp.replace(b".", b":").split(b":")
    hours, minutes, seconds, millis = map(int, ([b"0"] if len(fields) == 3 else []) + fields)
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def _vtt(data, emit, separator):
    data.decode("utf-8-sig")  # Validate skipped blocks too.
    if b"\0" in data:
        raise MarkupError("WebVTT contem dados binarios.")
    pos = 3 if data.startswith(b"\xef\xbb\xbf") else 0
    state = "signature"
    tokens = 0
    for line in re.finditer(rb"([^\r\n]*)(?:\r\n|[\r\n]|$)", data[pos:]):
        raw = line[1]
        if not line[0]:
            break
        offset = pos + line.start()
        tokens += 1
        if tokens > MAX_TOKENS:
            raise MarkupError("WebVTT excede o limite de leitura.")
        if state == "signature":
            if not re.fullmatch(rb"WEBVTT(?:[ \t].*)?", raw) or b"-->" in raw:
                raise MarkupError("Cabecalho WEBVTT invalido.")
            state = "header"
        elif not raw:
            if state == "id":
                raise MarkupError("Identificador WebVTT sem tempos.")
            state = "block"
        elif state in {"header", "metadata"}:
            if state == "header" and b"-->" in raw:
                raise MarkupError("Separe o cabecalho WEBVTT das legendas.")
        elif state == "block" and (raw in {b"STYLE", b"REGION", b"NOTE"} or raw.startswith((b"NOTE ", b"NOTE\t"))):
            state = "metadata"
        elif state in {"block", "id"}:
            timing = _TIMING.fullmatch(raw)
            if timing:
                if _milliseconds(timing[1]) >= _milliseconds(timing[2]):
                    raise MarkupError("Intervalo WebVTT invalido.")
                state = "payload"
            elif state == "block" and b"-->" not in raw:
                state = "id"
            else:
                raise MarkupError("Tempos WebVTT invalidos.")
        else:
            if b"-->" in raw:
                raise MarkupError("Linha de legenda WebVTT ambigua.")
            pieces = []
            i = 0
            while i < len(raw):
                m = _CUE_TOKEN.match(raw, i)
                tokens += 1
                if not m or tokens > MAX_TOKENS:
                    raise MarkupError("Marcacao WebVTT invalida ou excessiva.")
                i = m.end()
                if m[0].startswith(b"<"):
                    if pieces:
                        emit(Run(pieces, "utf-8"))
                        pieces = []
                else:
                    pieces.append((_ENTITY.get(m[0]) or m[0].decode(), offset+m.start(), offset+i))
            if pieces:
                emit(Run(pieces, "utf-8"))
            separator("\n")
    if state in {"signature", "id"}:
        raise MarkupError("WebVTT incompleto.")


_WORD = re.compile(rb"\\([a-zA-Z]{1,32})(-?\d{1,9})? ?")
_LITERAL = re.compile(rb"[^{}\\\x00-\x1f]+")
_HEX = re.compile(rb"\\'[0-9a-fA-F]{2}")
_SKIP = set(b"fonttbl colortbl stylesheet info pict object field fldinst fldrslt header footer "
            b"filetbl listtable listoverridetable generator xmlnstbl latentstyles datastore".split())
_FORMAT = set(b"rtf ansi deff deflang lang f fs cf highlight b i ul ulnone strike super sub nosupersub "
              b"plain pard pararsid rtlch ltrch rtlpar ltrpar ql qr qc qj li ri fi sa sb sl slmult "
              b"paperw paperh margl margr margt margb viewkind viewscale widctlpar widowctrl "
              b"deftab tx keep keepn kerning expndtw up dn chcbpat cb cgrid loch hich dbch af "
              b"sectd fet facingp formshade nouicompat".split())
_SYMBOL = {b"emdash": "\u2014", b"endash": "\u2013", b"bullet": "\u2022", b"lquote": "\u2018",
           b"rquote": "\u2019", b"ldblquote": "\u201c", b"rdblquote": "\u201d"}


def _rtf(data, emit, separator):
    if not re.match(rb"\{\\rtf1(?![0-9])", data):
        raise MarkupError("Cabecalho RTF invalido.")
    stack, pieces = [], []
    skip, hidden, uc, codec = False, False, 1, "cp1252"

    def flush():
        nonlocal pieces
        if pieces:
            emit(Run(pieces, codec, uc))
            pieces = []

    i = tokens = 0
    while i < len(data):
        start = i
        c = data[i:i+1]
        i += 1
        tokens += 1
        if tokens > MAX_TOKENS:
            raise MarkupError("RTF excede o limite de leitura.")
        if c == b"{":
            flush()
            if len(stack) >= 256:
                raise MarkupError("RTF com grupos excessivamente aninhados.")
            stack.append((skip, hidden, uc, codec))
        elif c == b"}":
            flush()
            skip, hidden, uc, codec = stack.pop()
            if not stack:
                if data[i:].strip(b"\r\n \t"):
                    raise MarkupError("Dados apos o grupo raiz RTF.")
                return
        elif c in b"\r\n":
            flush()
        elif c != b"\\":
            m = _LITERAL.match(data, start)
            if not m:
                raise MarkupError("Controle literal RTF nao suportado.")
            i = m.end()
            if not skip and not hidden:
                pieces.append((m[0].decode(codec), start, i))
        else:
            m = _WORD.match(data, start)
            if not m:
                sym = data[i:i+1]
                i += 1
                if sym == b"*":
                    flush()
                    skip = True
                    continue
                if sym == b"'":
                    m = _HEX.match(data, start)
                    if not m:
                        raise MarkupError("Escape hexadecimal RTF invalido.")
                    i = m.end()
                    value = bytes.fromhex(m[0][2:].decode()).decode(codec) if not skip and not hidden else ""
                elif sym in (b"{", b"}", b"\\", b"~", b"_", b"-"):
                    value = {b"~": "\xa0", b"_": "\u2011", b"-": "\xad"}.get(sym, sym.decode())
                elif skip:
                    continue
                else:
                    raise MarkupError("Escape RTF nao suportado.")
            else:
                word, arg = m.groups()
                i = m.end()
                n = int(arg) if arg else None
                if word == b"bin":
                    flush()
                    if not skip or n is None or not 0 <= n <= len(data)-i:
                        raise MarkupError("Bloco binario RTF invalido ou fora de destino protegido.")
                    i += n
                    continue
                if word == b"fcharset" and n not in {0, 1}:
                    raise MarkupError("Conjunto de caracteres da fonte RTF nao suportado.")
                if skip:
                    continue
                if word == b"u":
                    if n is None or not -32768 <= n <= 65535:
                        raise MarkupError("Escape Unicode RTF invalido.")
                    value = chr(n % 65536)
                    for _ in range(uc):
                        fallback = _HEX.match(data, i)
                        if fallback:
                            i = fallback.end()
                        elif data[i:i+2] in (b"\\{", b"\\}", b"\\\\"):
                            i += 2
                        elif i < len(data) and data[i] not in b"{}\\\r\n":
                            i += 1
                        else:
                            raise MarkupError("Fallback Unicode RTF nao suportado.")
                elif word in _SYMBOL:
                    value = _SYMBOL[word]
                else:
                    flush()
                    if word in _SKIP:
                        skip = True
                    elif word == b"ansicpg" and n in range(1250, 1259):
                        codec = f"cp{n}"
                    elif word == b"uc" and n in range(17):
                        uc = n
                    elif word == b"v":
                        hidden = n != 0
                    elif word == b"plain":
                        hidden = False
                    elif word in {b"par", b"line", b"tab"}:
                        if not hidden:
                            separator("\t" if word == b"tab" else "\n")
                    elif word not in _FORMAT:
                        raise MarkupError("Controle RTF nao suportado para leitura segura.")
                    continue
            if not hidden and not skip:
                if pieces and len(value) == 1 and 0xdc00 <= ord(value) <= 0xdfff:
                    prev, pstart, _ = pieces[-1]
                    if len(prev) == 1 and 0xd800 <= ord(prev) <= 0xdbff:
                        pieces[-1] = (chr(0x10000 + ((ord(prev)-0xd800) << 10) + ord(value)-0xdc00), pstart, i)
                        continue
                pieces.append((value, start, i))
    raise MarkupError("RTF com grupos incompletos.")


def inspect_markup(data, fmt, add=None):
    if len(data) > MAX_BYTES:
        raise MarkupError("RTF/WebVTT excede o limite de 4 MB.")
    visible = []
    count = 0

    def emit(run):
        nonlocal count
        value = "".join(p[0] for p in run.pieces)
        if re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]", value):
            raise MarkupError("Texto visivel contem caracteres invalidos.")
        count += 1
        if count > 20_000:
            raise MarkupError("RTF/WebVTT excede 20.000 trechos.")
        if add:
            add(f"run{count}", value, run, editable=True)
        visible.append(value)

    try:
        {"vtt": _vtt, "rtf": _rtf}[fmt](data, emit, visible.append)
    except UnicodeError as exc:
        raise MarkupError("Codificacao do documento invalida.") from exc
    return "".join(visible)


def read_markup(path, fmt):
    if not path:
        raise MarkupError("Original RTF/WebVTT indisponivel.")
    try:
        with Path(path).open("rb") as f:
            return inspect_markup(f.read(MAX_BYTES + 1), fmt)
    except OSError as exc:
        raise MarkupError("Original RTF/WebVTT indisponivel.") from exc


def is_markup_document(name):
    return Path(str(name or "")).suffix.lower() in {".vtt", ".rtf"}


def markup_record_payload(record, user):
    if not record or (user.role != "admin" and record.user_id != user.id):
        raise MarkupError("Original RTF/WebVTT indisponivel para este usuario.")
    if not is_markup_document(record.filename):
        raise MarkupError("Formato do original RTF/WebVTT nao confere.")
    fmt = Path(record.filename).suffix.lower()[1:]
    return read_markup(record.path, fmt), record.filename, {}


def patch_markup(snapshot, edits):
    patches = sorted(patch for e in edits for patch in
                     snapshot.references[e["id"]].patches(e["old_text"], e["new_text"], snapshot.format))
    chunks, pos = [], 0
    for start, end, replacement in patches:
        chunks.extend((snapshot.data[pos:start], replacement))
        pos = end
    return b"".join([*chunks, snapshot.data[pos:]])
