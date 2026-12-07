import logging
import ftfy
import sys

from pathlib import Path as _Path

from langchain_community.document_loaders import (BSHTMLLoader, Docx2txtLoader, OutlookMessageLoader, TextLoader, UnstructuredEPubLoader, UnstructuredODTLoader, UnstructuredPowerPointLoader, UnstructuredRSTLoader, UnstructuredXMLLoader)
from langchain_core.documents import Document


class ZipInventoryLoader:
    """List archive members without decompressing files or feeding binary bytes to a text detector."""
    def __init__(self, path):
        self.path = path

    def load(self):
        import zipfile

        with open(self.path, "rb") as source:
            # Bound ZipFile's central-directory allocation, including ZIP64 archives.
            end = zipfile._EndRecData(source)
            if not end:
                raise ValueError("Invalid ZIP archive")
            if end[zipfile._ECD_SIZE] > 8 * 1024 * 1024 or end[zipfile._ECD_ENTRIES_TOTAL] > 50000:
                raise ValueError("ZIP central directory exceeds the attachment limit")
            from neveai.retrieval.upload_progress import extraction_progress
            extraction_progress(8)
            with zipfile.ZipFile(source) as archive:
                items = archive.infolist()
                extraction_progress(17)
                rows = ["ZIP inventory (names and uncompressed sizes only):"]
                rows.extend(f"{i.filename!r}: {i.file_size} bytes" for i in items if not i.is_dir())
        return [Document(page_content="\n".join(rows), metadata={"source": str(self.path)})]


class PDFTextLoader:
    def __init__(self, path, mode, extract_images):
        if mode not in {"page", "single"}:
            raise ValueError("mode must be single or page")
        self.path, self.mode, self.extract_images = path, mode, extract_images

    def load(self):
        from neveai.utils.pdf_document_text import read_pdf_document

        result = read_pdf_document(self.path, strict=False, extract_images=self.extract_images)
        meta = {**result["metadata"], "source": str(self.path)}
        pages = result["pages"]
        if partial := result["partial_pages"]:
            meta["partial_pages"] = ",".join(map(str, partial[:200]))
            meta["partial_page_count"] = len(partial)
        if self.mode == "single":
            if result["ocr_pages"]:
                meta["ocr_pages"] = ",".join(map(str, result["ocr_pages"]))
            return [Document(page_content="\n\f".join(p["text"] for p in pages), metadata=meta)]
        return [
            Document(
                page_content=p["text"],
                metadata={**meta, "page": p["number"] - 1, "page_label": p["page_label"],
                          **{k: p[k] for k in ("ocr", "ocr_confidence", "extraction_issue") if k in p}},
            )
            for p in pages
        ]


class VisibleMarkupLoader:
    def __init__(self, path, fmt):
        self.path, self.fmt = path, fmt

    def load(self):
        from neveai.utils.document_markup import read_markup

        return [Document(page_content=read_markup(self.path, self.fmt), metadata={"source": self.path})]


class SQLiteLoader:
    def __init__(self, path, fmt):
        self.path, self.fmt = path, fmt

    def load(self):
        from neveai.utils.sqlite_documents import read_sqlite_context

        return [Document(page_content=read_sqlite_context(self.path, self.fmt), metadata={"source": self.path})]


class BinarySpreadsheetLoader:
    def __init__(self, file_path: str):
        self.file_path = file_path

    def load(self) -> list[Document]:
        from python_calamine import CalamineWorkbook

        docs = []
        with CalamineWorkbook.from_path(self.file_path) as workbook:
            for name in workbook.sheet_names:
                sheet = workbook.get_sheet_by_name(name)
                if not sheet.height:
                    continue
                header, batch = None, []
                for row in sheet.iter_rows():
                    values = [str(v) if v is not None else "" for v in row]
                    if not any(v.strip() for v in values):
                        continue
                    line = " | ".join(values).rstrip()
                    if header is None:
                        header = "Columns: " + line
                        continue
                    batch.append(line)
                    if len(batch) == FastSpreadsheetLoader.ROWS_PER_CHUNK:
                        docs.append(Document(page_content="\n".join([header, *batch]),
                                             metadata={"sheet": name, "source": self.file_path}))
                        batch = []
                if header is not None and (batch or not docs or docs[-1].metadata["sheet"] != name):
                    docs.append(Document(page_content="\n".join([header, *batch]),
                                         metadata={"sheet": name, "source": self.file_path}))
        if not docs:
            # Macro-only workbooks have no worksheet text to index. Only expose
            # literal display messages, never the program or computed values.
            from neveai.utils.macro_workbooks import workbook_display_messages

            docs.extend(Document(page_content=value, metadata={"source": self.file_path})
                        for value in workbook_display_messages(self.file_path))
        return docs


class FastSpreadsheetLoader:
    """Fast loader for XLSX, XLS and CSV files using pandas.

    Replaces the slow UnstructuredExcelLoader / CSVLoader for large files.
    Produces compact tabular Documents: one header line followed by CSV-style
    value rows (no repeated column names), so the normal text-splitter can
    handle them.  Each document is ~100 rows which keeps chunk count low and
    preserves full row context for RAG retrieval.
    """

    ROWS_PER_CHUNK = 100

    def __init__(self, file_path: str):
        self.file_path = file_path

    def load(self) -> list[Document]:
        import pandas as pd

        file_ext = _Path(self.file_path).suffix.lower()

        # ---- read into {sheet_name: DataFrame} ----------------------------
        if file_ext == ".csv":
            df = None
            for enc in ("utf-8", "utf-8-sig", "latin-1", "cp1252"):
                try:
                    df = pd.read_csv(self.file_path, encoding=enc, dtype=str)
                    break
                except UnicodeDecodeError:
                    continue
            if df is None:
                df = pd.read_csv(self.file_path, encoding="latin-1", dtype=str)
            dfs = {"Sheet1": df}
        else:
            engine = "openpyxl" if file_ext == ".xlsx" else "xlrd"
            with pd.ExcelFile(self.file_path, engine=engine) as xl:
                dfs = {sheet: xl.parse(sheet, dtype=str) for sheet in xl.sheet_names}

        # ---- convert to Documents ----------------------------------------
        docs: list[Document] = []
        for sheet_name, df in dfs.items():
            if df.empty:
                # A one-row sheet is parsed as column names with no data rows.
                if len(df.columns):
                    docs.append(Document(page_content=" | ".join(map(str, df.columns)),
                                         metadata={"source": self.file_path, "sheet": sheet_name, "rows": "1-1"}))
                continue
            df = df.fillna("")
            headers = [str(c) for c in df.columns]
            header_line = "Columns: " + " | ".join(headers)
            total = len(df)

            for start in range(0, total, self.ROWS_PER_CHUNK):
                batch = df.iloc[start : start + self.ROWS_PER_CHUNK]
                lines: list[str] = [header_line]

                # itertuples is ~10x faster than iterrows for large DataFrames
                for row in batch.itertuples(index=False, name=None):
                    vals = " | ".join(str(v) for v in row)
                    if vals.replace("|", "").strip():
                        lines.append(vals)

                if len(lines) > 1:  # more than just the header
                    docs.append(
                        Document(
                            page_content="\n".join(lines),
                            metadata={
                                "source": self.file_path,
                                "sheet": sheet_name,
                                "rows": f"{start + 1}-{min(start + self.ROWS_PER_CHUNK, total)}",
                            },
                        )
                    )

        return docs

from neveai.env import GLOBAL_LOG_LEVEL

logging.basicConfig(stream=sys.stdout, level=GLOBAL_LOG_LEVEL)
log = logging.getLogger(__name__)

known_source_ext = [
    "go",
    "py",
    "java",
    "sh",
    "bat",
    "ps1",
    "cmd",
    "js",
    "ts",
    "css",
    "cpp",
    "hpp",
    "h",
    "c",
    "cs",
    "sql",
    "log",
    "ini",
    "pl",
    "pm",
    "r",
    "dart",
    "dockerfile",
    "env",
    "php",
    "hs",
    "hsc",
    "lua",
    "nginxconf",
    "conf",
    "m",
    "mm",
    "plsql",
    "perl",
    "rb",
    "rs",
    "db2",
    "scala",
    "bash",
    "swift",
    "vue",
    "svelte",
    "ex",
    "exs",
    "erl",
    "tsx",
    "jsx",
    "hs",
    "lhs",
    "json",
    "yaml",
    "yml",
    "toml",
]


class Loader:
    def __init__(self, engine: str = "", **kwargs):
        self.engine = engine
        self.user = kwargs.get("user", None)
        self.kwargs = kwargs

    def load(
        self, filename: str, file_content_type: str, file_path: str
    ) -> list[Document]:
        loader = self._get_loader(filename, file_content_type, file_path)
        docs = loader.load()

        return [
            Document(
                page_content=ftfy.fix_text(doc.page_content), metadata=doc.metadata
            )
            for doc in docs
        ]

    def _is_text_file(self, file_ext: str, file_content_type: str) -> bool:
        return file_ext in known_source_ext or (
            file_content_type
            and file_content_type.find("text/") >= 0
            # Avoid text/html files being detected as text
            and not file_content_type.find("html") >= 0
        )

    def _get_loader(self, filename: str, file_content_type: str, file_path: str):
        file_ext = filename.split(".")[-1].lower()
        if file_ext == "pdf" or (file_content_type or "").partition(";")[0].strip().lower() == "application/pdf":
            return PDFTextLoader(file_path, self.kwargs.get("PDF_LOADER_MODE", "page"),
                                 self.kwargs.get("PDF_EXTRACT_IMAGES", False))
        legacy_ext = file_ext if file_ext in {"doc", "xls", "ppt"} else None
        if not legacy_ext and file_ext not in {"docx", "xlsx", "pptx", "xlsb", "xlsm", "csv"}:
            legacy_ext = {"application/msword": "doc", "application/vnd.ms-excel": "xls",
                          "application/vnd.ms-powerpoint": "ppt"}.get((file_content_type or "").split(";")[0].lower())
        if legacy_ext:
            from neveai.utils.legacy_office import LegacyLoader
            return LegacyLoader(file_path, legacy_ext)

        if file_ext in {"rtf", "vtt"}:
            return VisibleMarkupLoader(file_path, file_ext)
        if file_ext in {"db", "sqlite", "sqlite3"}:
            return SQLiteLoader(file_path, file_ext)
        if file_ext in {"xlsb", "xlsm"} or (file_content_type or "").lower() in {
            "application/vnd.ms-excel.sheet.binary.macroenabled.12",
            "application/vnd.ms-excel.sheet.macroenabled.12",
        }:
            return BinarySpreadsheetLoader(file_path)
        if file_ext == "csv":
            return FastSpreadsheetLoader(file_path)
        if file_ext == "rst":
            return UnstructuredRSTLoader(file_path, mode="elements")
        if file_ext == "xml":
            return UnstructuredXMLLoader(file_path)
        if file_ext in {"htm", "html"}:
            return BSHTMLLoader(file_path, open_encoding="unicode_escape")
        if file_ext == "md":
            return TextLoader(file_path, autodetect_encoding=True)
        if file_content_type == "application/epub+zip":
            return UnstructuredEPubLoader(file_path)
        if (
            file_content_type
            == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            or file_ext == "docx"
        ):
            return Docx2txtLoader(file_path)
        if file_content_type in {
            "application/vnd.ms-excel",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        } or file_ext in {"xls", "xlsx"}:
            return FastSpreadsheetLoader(file_path)
        if file_content_type in {
            "application/vnd.ms-powerpoint",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        } or file_ext in {"ppt", "pptx"}:
            return UnstructuredPowerPointLoader(file_path)
        if file_ext == "msg":
            return OutlookMessageLoader(file_path)
        if file_ext == "odt":
            return UnstructuredODTLoader(file_path)
        if file_ext == "zip" or file_content_type in {"application/zip", "application/x-zip-compressed"}:
            return ZipInventoryLoader(file_path)
        return TextLoader(file_path, autodetect_encoding=True)
