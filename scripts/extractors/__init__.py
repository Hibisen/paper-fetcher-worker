from __future__ import annotations

from typing import Callable

from extractors.html_extractor import HtmlTextExtractor, extract_html_metadata, extract_html_text
from extractors.pdf_extractor import PdfTextExtractor, extract_pdf_text


def extract_document_text(
    content: bytes,
    content_type: str = "",
    *,
    html_extractor: Callable[[bytes], str] | None = None,
    pdf_extractor: Callable[[bytes], str] | None = None,
) -> tuple[str, dict[str, str]]:
    """Return (body_text, metadata_dict) for HTML or PDF bytes."""
    ct = (content_type or "").lower()
    is_pdf = "pdf" in ct or content[:5] == b"%PDF-"
    if is_pdf:
        extract = pdf_extractor or PdfTextExtractor()
        return extract(content), {}
    extract = html_extractor or HtmlTextExtractor()
    text = extract(content)
    meta = extract_html_metadata(content)
    return text, meta


__all__ = [
    "HtmlTextExtractor",
    "PdfTextExtractor",
    "extract_document_text",
    "extract_html_metadata",
    "extract_html_text",
    "extract_pdf_text",
]