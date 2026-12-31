from __future__ import annotations

import re

# NC (non-commercial) license indicators — must not match plain CC BY / CC0 / BY-SA alone.
NC_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)CC\s+BY[-\s]?NC"),
    re.compile(r"(?i)\bBY[-\s]?NC(?:[-\s]?(?:SA|ND))?\b"),
    re.compile(r"(?i)\bNC[-\s]?(?:SA|ND)\b"),
    re.compile(r"(?i)\bNON[-\s]?COMMERCIAL\b"),
    re.compile(r"非営利"),
)

LICENSE_FIELD_NAMES = (
    "license",
    "rights",
    "rights_statement",
    "usage_terms",
    "license_note",
    "copyright",
    "notes",
)


def _scan_text(fragment: str) -> str | None:
    text = (fragment or "").strip()
    if not text:
        return None
    for pattern in NC_PATTERNS:
        m = pattern.search(text)
        if m:
            return m.group(0)
    return None


def detect_nc_license(*sources: dict | None) -> tuple[str | None, str | None]:
    """
    Scan metadata fields for NC license markers.

    Returns (matched_substring, field_name) or (None, None).
    """
    for src in sources:
        if not src:
            continue
        for field in LICENSE_FIELD_NAMES:
            hit = _scan_text(str(src.get(field) or ""))
            if hit:
                return hit, field
    return None, None