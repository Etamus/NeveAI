"""Page pointers into the extracted PDF text; do not store another copy of that text."""

PAGE_MAP = "neve_pdf_page_lengths"


def page_map(docs):
    if not 1 <= len(docs) <= 2048:
        return {}
    lengths = []
    for index, doc in enumerate(docs):
        if doc.metadata.get("page") != index:
            return {}
        lengths.append(len(doc.page_content))
    fields = {PAGE_MAP: lengths}
    partial = docs[0].metadata.get("partial_pages")
    if partial:
        fields["partial_pages"] = partial
        if (count := docs[0].metadata.get("partial_page_count")) and type(count) is int:
            fields["partial_page_count"] = count
    return fields


def source_pages(texts, metadata):
    """Use offsets only for an intact full payload, not chunks or legacy extractions."""
    if not isinstance(metadata, dict) or PAGE_MAP not in metadata:
        return texts, [metadata.copy() if isinstance(metadata, dict) else {} for _ in texts]
    lengths = metadata[PAGE_MAP]
    meta = {key: value for key, value in metadata.items() if key != PAGE_MAP}
    if (len(texts) != 1 or not isinstance(texts[0], str) or not isinstance(lengths, list)
            or not 1 <= len(lengths) <= 2048 or any(type(n) is not int or n < 0 for n in lengths)
            or sum(lengths) + len(lengths) - 1 != len(texts[0])):
        return texts, [meta.copy() for _ in texts]
    start = 0
    documents, tags = [], []
    for page, size in enumerate(lengths):
        end = start + size
        if page + 1 < len(lengths) and texts[0][end:end + 1] != " ":
            return texts, [meta.copy()]
        if size and (part := texts[0][start:end]).strip():
            documents.append(part)
            tags.append({**meta, "page": page})
        start = end + 1
    return (documents, tags) if documents else (texts, [meta.copy()])
