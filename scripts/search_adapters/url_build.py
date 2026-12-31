from __future__ import annotations

import re
from urllib.parse import quote, urlencode, urlparse

from search_adapters.irdb_oai_constants import IRDB_OAI_BASE_URL

_CONTROL_ASCII = re.compile(r"[\x00-\x1f\x7f]")


class SearchAdapterUrlError(ValueError):
    """Raised when a built search URL fails validation."""


def sanitize_search_query(query: str) -> str:
    q = (query or "").strip()
    q = q.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return " ".join(q.split())


def encode_query_param(value: str) -> str:
    return quote(sanitize_search_query(value), safe="")


def validate_http_request_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise SearchAdapterUrlError(f"invalid URL scheme: {parsed.scheme!r}")
    if not parsed.netloc:
        raise SearchAdapterUrlError("URL missing netloc")
    if " " in url:
        raise SearchAdapterUrlError("URL contains unencoded space")
    if _CONTROL_ASCII.search(url):
        raise SearchAdapterUrlError("URL contains ASCII control characters")


def build_cinii_search_url(query: str) -> str:
    q = encode_query_param(query)
    url = f"https://cir.nii.ac.jp/opensearch/all?q={q}&format=json"
    validate_http_request_url(url)
    return url


_JSTAGE_FILETYPE_TOKEN = re.compile(r"(?i)^filetype:.+")


def sanitize_jstage_keyword(query: str) -> str:
    """Drop filetype: and -exclude tokens before J-STAGE keyword=."""
    q = sanitize_search_query(query)
    kept: list[str] = []
    for token in q.split():
        if _JSTAGE_FILETYPE_TOKEN.match(token):
            continue
        if token.startswith("-") and len(token) > 1:
            continue
        kept.append(token)
    return " ".join(kept)


def build_jstage_search_url(query: str, *, count: int = 100) -> str:
    """J-STAGE WebAPI article search (service=3); response is Atom/XML only (official manual)."""
    keyword = sanitize_jstage_keyword(query)
    capped = min(max(int(count), 1), 1000)
    params = {
        "service": "3",
        "keyword": keyword,
        "count": str(capped),
    }
    url = "https://api.jstage.jst.go.jp/searchapi/do?" + urlencode(params, quote_via=quote)
    validate_http_request_url(url)
    return url


def build_irdb_oai_list_records_url(
    *,
    metadata_prefix: str,
    oai_set: str | None = None,
) -> str:
    """OAI-PMH ListRecords; set must be a ListSets setSpec, never a fetcher cluster id."""
    params: dict[str, str] = {
        "verb": "ListRecords",
        "metadataPrefix": sanitize_search_query(metadata_prefix),
    }
    if oai_set and sanitize_search_query(oai_set):
        params["set"] = sanitize_search_query(oai_set)

    url = IRDB_OAI_BASE_URL + "?" + urlencode(params, quote_via=quote)
    validate_http_request_url(url)
    return url


def build_irdb_oai_resumption_url(resumption_token: str) -> str:
    params = {
        "verb": "ListRecords",
        "resumptionToken": resumption_token,
    }
    url = IRDB_OAI_BASE_URL + "?" + urlencode(params, quote_via=quote)
    validate_http_request_url(url)
    return url