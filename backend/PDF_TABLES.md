# Opt-in PDF tables: merged, ruled cells

**Available in read-only attachment chat on Windows.** Attach one PDF and explicitly ask about its table on one numbered page. A successful read adds a source containing the ruled table, labelled with the same filename and page, alongside normal retrieved text. There is no toggle or automatic table search. Upload processing, OCR and editable document payloads do not use this path.

## Asking in chat

- `Qual é o total da tabela da página 2?`
- `Na tabela da página 3, qual é o saldo?`
- `What is the total in the table on page 2?`
- `Compare the values in the table on page 2.`

The short PT/EN matcher considers only the current user message (up to 256 characters). A question about a page without a table, a page range, multiple page references, ambiguous files, or an edit request does not opt in. Normal chat retrieval still runs. The extractor supports one upright page with a single, fully ruled merged table and embedded text. It does not guess borderless columns or run OCR.

## Read scope

The chat handler rechecks the server's file record and read permissions (owner, admin, or an existing file read grant). Client-supplied paths, inline text, collection selectors and source labels do not authorize the read. Only a bounded, regular file in the local upload directory is opened; network drives and links are excluded. The original attachment and editable payload are not modified. A denied or missing record produces no file evidence on the matched path.

The table is supplementary: a true blank is an empty `td`; a covered slot belongs to its source cell via `rowspan` or `colspan`. Cell strings are escaped, not converted to numbers. Page numbers start at one in chat and in the helper; citation metadata uses the application's zero-based `page` convention. The standalone bytes API remains available:

```python
from neveai.retrieval.pdf_tables import extract_complex_table_html

table_html = extract_complex_table_html(pdf_bytes, page_number=chosen_page, enabled=True)
```

## Limits and provisioning

| Limit | Behavior |
| --- | --- |
| Input | At most 8 MiB and 100 source pages; only one page is inspected |
| Work | One extraction at a time per backend process, no queue, 5-second watchdog, 256 MiB Windows parser process commit limit |
| Table | At most 2,048 straight rule segments, 512 grid slots including spans, and 64 KiB of UTF-8 output |
| Direct chat context | Charge the HTML and its citation wrapper against the direct-file character limit **after** the stored text. Never truncate or displace original text to fit a table. |
| Indexed chat context | At most 1/8 of the direct-file limit, capped at 2,048 characters including the wrapper. Returned passages plus the supplement must also fit the smaller of the direct and fallback budgets. If either check fails, return normal retrieval without the table. |
| Storage and network | Bytes over local pipes; no document, result, or model cache; no document API, model download, or package installation at runtime |

Unsupported platforms, missing packages, failure to set the memory limit, busy workers, timeouts, and unsupported PDFs all yield `None`. Examples: password-protected or repaired documents, borderless tables, missing corners, externally inferred headers, word boxes crossing a rule, and images overlapping the grid. A visible grid still does not establish the author's intended meaning.

The tested Windows backend already contained PyMuPDF 1.26.6 and pywin32 312. No setup is needed there. For a Windows backend missing the pins, an operator can supply trusted compatible wheels **ahead of time**. From the repository root, with the backend Python active:

```powershell
python -m pip --isolated --disable-pip-version-check install --no-index --no-deps --find-links D:\offline-wheels -r backend/requirements-pdf-tables.txt
```

This optional profile is not referenced by the base installer. Non-Windows callers decline before launching a worker; no unverified memory-limit implementation is used.

## Evidence and alternatives

The extractor suite checks repeated subheaders, blanks, vertically merged IDs, out-of-order text, escaped markup and literal amounts such as `(R$ 0,75)`. It also checks the active memory limit, denies Python socket calls and file writes, and rejects a ragged grid that the default detector would complete incorrectly. The chat suite exercises the real attachment handler against disposable storage: PT/EN intent, owner/admin/shared and revoked permissions, page-labelled citations, retained partial-page metadata, no default extraction, context limits and the four-argument bridge. Run separately from the repository root:

```powershell
backend\neveai\venv\Scripts\python.exe -B -m unittest discover -s backend -p test_pdf_tables_opt_in.py -v
backend\neveai\venv\Scripts\python.exe -B -m pytest -q backend/tests/persistence/test_pdf_table_chat.py
```

On this Windows/Python 3.11 runtime, the 2,241-byte, three-page fpdf2 fixture produced 346 bytes of HTML. Ten fresh worker calls took 100-113 ms (median 104 ms); the parser's peak working set was under 47 MiB in five measurements. These are fixture measurements, not a general accuracy or latency claim. The existing pypdf layout output also retained the printed values, but represented the two header levels and the blank with spacing rather than cell associations.

**Docling/TableFormer is deferred.** Neither its runtime nor its weights were found in the project environment or the checked model caches. The published TableFormer weights alone are [145 MB for fast](https://huggingface.co/docling-project/docling-models/tree/main/model_artifacts/tableformer/fast) or [213 MB for accurate](https://huggingface.co/docling-project/docling-models/tree/main/model_artifacts/tableformer/accurate), excluding the rest of the pipeline. No weights were fetched and no inference claim is made. For a borderless table or scan, keep normal layout text/OCR; request the source spreadsheet when exact associations matter. Reconsider Docling only with pinned, independently provisioned [offline artifacts](https://docling-project.github.io/docling/usage/advanced_options/#model-prefetching-and-offline-usage) and representative labelled failures on which it can be evaluated.
