"""Inspect standalone SQLite documents. SQLite never opens the uploaded path."""

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from neveai.utils.document_edits import DocumentEditError

MAX_BYTES = 8 * 1024 * 1024
MAX_CELLS = 8192
MAX_TEXT = 16_384
MAX_EDITS = 128
_NAME = r'(?:[a-z_][a-z_0-9]{0,63}|"[a-z_][a-z_0-9]{0,63}")'
_FLAGS = re.I | re.ASCII
_TABLE = re.compile(rf"CREATE\s+TABLE\s+({_NAME})\s*\(([^()]*)\)\s*", _FLAGS)
_COLUMN = re.compile(
    rf'({_NAME})\s+(TEXT|INTEGER|REAL|BLOB|NUMERIC)(\s+PRIMARY\s+KEY)?(?:\s+NOT\s+NULL)?',
    _FLAGS,
)


def _unsupported():
    return DocumentEditError("SQLite: somente tabelas simples sem indices, gatilhos ou expressoes sao aceitas.")


def _catalog(db):
    tables = {}
    # Do not query any user table, introspect a virtual table, or run a
    # constraint/integrity check until the entire catalog has passed.
    for kind, name, owner, sql in db.execute(
        "SELECT type,name,tbl_name,sql FROM main.sqlite_schema LIMIT 33"
    ):
        if (kind != "table" or not isinstance(name, str) or owner != name
                or name.lower().startswith("sqlite_") or len(tables) >= 32
                or not isinstance(sql, str) or len(sql) > 16_384):
            raise _unsupported()
        match = _TABLE.fullmatch(sql)
        if not match or match[1].strip('"') != name:
            raise _unsupported()
        columns = []
        for col in match[2].split(","):
            definition = _COLUMN.fullmatch(col.strip())
            if not definition or len(columns) >= 64:
                raise _unsupported()
            field, dtype, pk = definition.groups()
            field, dtype = field.strip('"'), dtype.upper()
            if field.lower() in {"_rowid_", "rowid", "oid"} or (pk and dtype != "INTEGER"):
                raise _unsupported()
            columns.append((field, dtype))
        tables[name] = columns
    return dict(sorted(tables.items()))


@contextmanager
def _copy(data, *, writable=False):
    if not (100 <= len(data) <= MAX_BYTES and data.startswith(b"SQLite format 3\x00")
            and data[18:20] == b"\x01\x01"):
        raise DocumentEditError("SQLite: envie um banco independente, sem WAL e de ate 8 MiB.")
    page_size = int.from_bytes(data[16:18], "big")
    page_size = 65536 if page_size == 1 else page_size
    if (page_size < 512 or page_size & (page_size - 1) or len(data) % page_size
            or int.from_bytes(data[28:32], "big") != len(data) // page_size):
        raise DocumentEditError("SQLite: tamanho ou contagem de paginas invalida.")
    with TemporaryDirectory() as folder:
        path = Path(folder) / "document.db"
        path.write_bytes(data)
        try:
            with closing(sqlite3.connect(path.as_uri() + ("?mode=rw" if writable else "?mode=ro"),
                                         uri=True, cached_statements=0)) as db:
                db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
                db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 64)
                db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_048_576)
                db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 16_384)
                db.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 32)
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA temp_store=MEMORY")
                db.execute("PRAGMA cell_size_check=ON")
                # Bound cumulative VM work across catalog checks and row scans.
                ticks = iter(range(4000))
                db.set_progress_handler(lambda: next(ticks, None) is None, 1000)
                if writable:
                    db.execute("PRAGMA journal_mode=MEMORY")
                    db.execute(f"PRAGMA max_page_count={MAX_BYTES // page_size}")

                allowed_reads = {"sqlite_master", "sqlite_schema"}
                allowed_update = None

                def authorize(op, table, col, schema, origin):
                    ok = not origin and (
                        op in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_TRANSACTION)
                        or (schema == "main" and (
                            (op == sqlite3.SQLITE_READ and table in allowed_reads)
                            or (op == sqlite3.SQLITE_UPDATE and (table, col) == allowed_update)
                        ))
                        or (op == sqlite3.SQLITE_PRAGMA and table == "quick_check" and col == "1")
                    )
                    return sqlite3.SQLITE_OK if ok else sqlite3.SQLITE_DENY

                db.set_authorizer(authorize)
                tables = _catalog(db)
                allowed_reads.update(tables)
                if db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                    raise DocumentEditError("SQLite: banco inconsistente.")

                def update(table, field, rowid, old, new):
                    nonlocal allowed_update
                    if not writable or (field, "TEXT") not in tables[table]:
                        raise DocumentEditError("SQLite: celula protegida.")
                    allowed_update = (table, field)
                    try:
                        changed = db.execute(
                            f'UPDATE main."{table}" SET "{field}"=? WHERE _rowid_=? AND "{field}"=?',
                            (new, rowid, old),
                        ).rowcount
                    finally:
                        allowed_update = None
                    if changed != 1:
                        raise DocumentEditError("SQLite: valor original divergente.")

                yield db, tables, update, path
        except (sqlite3.Error, UnicodeError) as exc:
            raise DocumentEditError("SQLite: banco invalido, nao suportado ou acima dos limites.") from exc


def inspect_sqlite(data, inventory, add):
    cells = chars = rows = 0
    with _copy(data) as (db, tables, _, _path):
        inventory["tables"] = {t: [c for c, _ in cols] for t, cols in tables.items()}
        for table, columns in tables.items():
            for rowid, *values in db.execute(f'SELECT _rowid_, * FROM main."{table}" ORDER BY _rowid_'):
                rows += 1
                for index, ((col, dtype), value) in enumerate(zip(columns, values, strict=True)):
                    editable = dtype == "TEXT" and isinstance(value, str)
                    if isinstance(value, bytes):
                        text, kind = f"[BLOB: {len(value)} bytes]", "blob"
                    elif value is None:
                        text, kind = "NULL", "null"
                    else:
                        text = str(value)
                        kind = {str: "text", int: "integer", float: "real"}[type(value)]
                    cells += 1
                    chars += len(text)
                    if cells > MAX_CELLS or chars > 512_000 or len(text) > MAX_TEXT:
                        raise DocumentEditError("SQLite: o banco excede os limites de celulas ou texto.")
                    add(f"{table}:{rowid}:{index}", text, (table, col, rowid), table=table,
                        rowid=rowid, column=col, value_type=kind, editable=editable)
    inventory.update(rows=rows, cells=cells)
    inventory["warnings"].append("Somente valores TEXT em colunas TEXT sao editaveis. BLOBs exibem apenas o tamanho.")


def edit_sqlite(data, references, edits):
    if len(edits) > MAX_EDITS:
        raise DocumentEditError("SQLite: no maximo 128 celulas por edicao.")
    with _copy(data, writable=True) as (db, _tables, update, path):
        for edit in edits:
            if (set(edit) - {"id", "old_text", "new_text", "value_type"}
                    or edit.get("value_type", "text") != "text" or len(edit["new_text"]) > MAX_TEXT):
                raise DocumentEditError("SQLite: somente substituicoes de texto delimitadas sao aceitas.")
            update(*references[edit["id"]], edit["old_text"], edit["new_text"])
        db.commit()
        return path.read_bytes()


def read_sqlite_context(path, fmt):
    from neveai.utils.document_edits import inspect_document_path

    snapshot = inspect_document_path(path, fmt)
    lines = [json.dumps({"tables": snapshot.inventory["tables"]}, ensure_ascii=False)]
    for item in snapshot.elements:
        lines.append(json.dumps([item["table"], item["rowid"], item["column"],
                                 item["value_type"], item["text"]], ensure_ascii=False))
    result = "\n".join(lines)
    if len(result) > 4_000_000:
        raise DocumentEditError("SQLite: o contexto excede 4 milhoes de caracteres.")
    return result
