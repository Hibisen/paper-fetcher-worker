from __future__ import annotations

import io
from typing import Callable


class PdfTextExtractor:
    """PDF text extraction; uses pypdf when installed."""

    def __call__(self, content: bytes) -> str:
        return extract_pdf_text(content)


def extract_pdf_text(content: bytes, *, reader_factory: Callable[[io.BytesIO], object] | None = None) -> str:
    if reader_factory is not None:
        reader = reader_factory(io.BytesIO(content))
        return _pages_text(reader)
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        raise RuntimeError("pypdf is required for PDF extraction")
    reader = PdfReader(io.BytesIO(content))
    return _pages_text(reader)


def _pages_text(reader: object) -> str:
    pages = getattr(reader, "pages", None)
    if not pages:
        return ""
    parts: list[str] = []
    for page in pages:
        extract = getattr(page, "extract_text", None)
        if callable(extract):
            parts.append(extract() or "")
    return "\n".join(parts).strip()