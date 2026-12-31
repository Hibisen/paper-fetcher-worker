from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Callable

STRIP_TAGS = frozenset({"script", "style", "noscript", "nav", "footer", "header"})
BODY_PRIORITY_TAGS = ("article", "main")


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._capture_depth = 0
        self._chunks: list[str] = []
        self._in_body_zone = False
        self._zone_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        if tag_l in STRIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag_l in BODY_PRIORITY_TAGS and not self._in_body_zone:
            self._in_body_zone = True
            self._zone_depth = 1
            return
        if self._in_body_zone:
            self._zone_depth += 1
        self._capture_depth += 1

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in STRIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if self._in_body_zone:
            self._zone_depth -= 1
            if self._zone_depth <= 0:
                self._in_body_zone = False
        if self._capture_depth:
            self._capture_depth -= 1
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth or not data.strip():
            return
        if self._in_body_zone or self._capture_depth:
            self._chunks.append(data)

    def text(self) -> str:
        raw = "".join(self._chunks)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


class HtmlTextExtractor:
    """Default HTML body extractor (stdlib only)."""

    def __call__(self, content: bytes) -> str:
        return extract_html_text(content)


def extract_html_text(content: bytes) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(content.decode("utf-8", errors="replace"))
        parser.close()
    except Exception:
        return ""
    text = parser.text()
    if len(text) >= 80:
        return text
    parser2 = _TextExtractor()
    parser2.feed(content.decode("utf-8", errors="replace"))
    parser2.close()
    return parser2.text()


def extract_html_metadata(content: bytes) -> dict[str, str]:
    """Pull license-related meta tags when present."""
    text = content.decode("utf-8", errors="replace")
    meta: dict[str, str] = {}
    for name in ("license", "copyright", "rights", "dc.rights"):
        m = re.search(
            rf'<meta[^>]+name=["\']{re.escape(name)}["\'][^>]+content=["\']([^"\']+)["\']',
            text,
            flags=re.I,
        )
        if m:
            meta[name.replace(".", "_")] = m.group(1).strip()
    m = re.search(
        r'<meta[^>]+property=["\']og:license["\'][^>]+content=["\']([^"\']+)["\']',
        text,
        flags=re.I,
    )
    if m:
        meta["license"] = m.group(1).strip()
    return meta