from __future__ import annotations

import re
from urllib.parse import quote, urlencode, urlparse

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


def build_jstage_search_url(query: str) -> str:
    q = encode_query_param(query)
    url = f"https://api.jstage.jst.go.jp/searchapi/do/search?q={q}&format=json"
    validate_http_request_url(url)
    return url


def build_irdb_oai_list_records_url(*, cluster_id: str, query: str) -> str:
    params = {
        "verb": "ListRecords",
        "metadataPrefix": "irdb",
        "set": sanitize_search_query(cluster_id),
        "query": sanitize_search_query(query),
    }
    url = "https://irdb.nii.ac.jp/oai?" + urlencode(params, quote_via=quote)
    validate_http_request_url(url)
    return url


def build_irdb_oai_resumption_url(resumption_token: str) -> str:
    params = {
        "verb": "ListRecords",
        "metadataPrefix": "irdb",
        "resumptionToken": resumption_token,
    }
    url = "https://irdb.nii.ac.jp/oai?" + urlencode(params, quote_via=quote)
    validate_http_request_url(url)
    return url