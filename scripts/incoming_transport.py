from __future__ import annotations

import logging
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

from incoming_fetch_http import (
    DEFAULT_TIMEOUT_SEC,
    DEFAULT_USER_AGENT,
    DomainRateLimiter,
    HttpResponse,
    HttpTransport,
    RetryHttpClient,
)

logger = logging.getLogger(__name__)

SearchStringTransport = Callable[[str], str]

SEARCH_EMPTY_PAYLOADS: dict[str, str] = {
    "cinii": '{"items": []}',
    "jstage": (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
        "<opensearch:totalResults>0</opensearch:totalResults></feed>"
    ),
    "irdb_oai": '<?xml version="1.0" encoding="UTF-8"?><ListRecords></ListRecords>',
}

# When INCOMING_REQUIRE_<NAME>_KEY=1, the adapter needs the corresponding env var.
SEARCH_ADAPTER_API_KEYS: dict[str, str] = {
    "cinii": "CINII_API_KEY",
    "jstage": "JSTAGE_API_KEY",
    "irdb_oai": "IRDB_OAI_API_KEY",
}


@dataclass
class TransportBundle:
    live: bool
    search_transport_map: dict[str, SearchStringTransport] = field(default_factory=dict)
    body_transport: HttpTransport | None = None
    body_client: RetryHttpClient | None = None


def _truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def live_http_enabled(cli_live: bool | None = None) -> bool:
    if cli_live is not None:
        return cli_live
    return _truthy("INCOMING_LIVE_HTTP")


def _require_key_flag(source: str) -> bool:
    env = f"INCOMING_REQUIRE_{source.upper()}_KEY"
    return _truthy(env)


def search_adapter_enabled(source: str) -> bool:
    key_var = SEARCH_ADAPTER_API_KEYS.get(source)
    if not key_var:
        return True
    if not _require_key_flag(source):
        return True
    if os.environ.get(key_var, "").strip():
        return True
    logger.warning(
        "%s search disabled: %s is required (set %s=1) but %s is unset",
        source,
        key_var,
        f"INCOMING_REQUIRE_{source.upper()}_KEY",
        key_var,
    )
    return False


def _request_headers(source: str | None = None) -> dict[str, str]:
    headers = {"User-Agent": DEFAULT_USER_AGENT}
    if source:
        key_var = SEARCH_ADAPTER_API_KEYS.get(source)
        if key_var:
            token = os.environ.get(key_var, "").strip()
            if token:
                headers["Authorization"] = f"Bearer {token}"
    return headers


def urllib_http_get(url: str, *, source: str | None = None, timeout: float = DEFAULT_TIMEOUT_SEC) -> HttpResponse:
    req = urllib.request.Request(url, headers=_request_headers(source))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            status = getattr(resp, "status", 200) or 200
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return HttpResponse(int(status), body, headers=hdrs, url=url)
    except urllib.error.HTTPError as exc:
        body = exc.read() if exc.fp else b""
        hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        return HttpResponse(exc.code, body, headers=hdrs, url=url, error=None)
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        return HttpResponse(0, b"", url=url, error=type(reason).__name__)
    except OSError as exc:
        return HttpResponse(0, b"", url=url, error=type(exc).__name__)


def _live_search_transport(source: str) -> SearchStringTransport:
    def transport(url: str) -> str:
        resp = urllib_http_get(url, source=source)
        if resp.error or resp.status_code >= 400:
            logger.warning("%s search HTTP error url=%r status=%s err=%s", source, url, resp.status_code, resp.error)
            return SEARCH_EMPTY_PAYLOADS[source]
        logger.info("%s search HTTP status=%s", source, resp.status_code)
        charset = "utf-8"
        for k, v in resp.headers.items():
            if k == "content-type" and "charset=" in v.lower():
                charset = v.lower().split("charset=")[-1].split(";")[0].strip() or charset
                break
        return resp.content.decode(charset, errors="replace")

    return transport


def _empty_search_transport(source: str, *, reason: str) -> SearchStringTransport:
    empty = SEARCH_EMPTY_PAYLOADS[source]

    def transport(url: str) -> str:
        logger.warning("%s search skipped (%s) url=%r", source, reason, url)
        return empty

    return transport


def build_search_transport_map(*, live: bool) -> dict[str, SearchStringTransport]:
    out: dict[str, SearchStringTransport] = {}
    for source in SEARCH_EMPTY_PAYLOADS:
        if not live:
            out[source] = _empty_search_transport(source, reason="offline mode")
            continue
        if not search_adapter_enabled(source):
            out[source] = _empty_search_transport(source, reason="API key not configured")
            continue
        out[source] = _live_search_transport(source)
    return out


def build_body_transport(*, live: bool) -> HttpTransport | None:
    if not live:
        return None

    def transport(url: str) -> HttpResponse:
        return urllib_http_get(url, source=None)

    return transport


def build_body_client(*, live: bool) -> RetryHttpClient | None:
    body = build_body_transport(live=live)
    if body is None:
        return None
    limiter = DomainRateLimiter(min_interval=1.0)
    return RetryHttpClient(body, rate_limiter=limiter, max_retries=2)


def build_transport_bundle(*, live: bool | None = None) -> TransportBundle:
    enabled = live_http_enabled(live)
    search_map = build_search_transport_map(live=enabled)
    body_client = build_body_client(live=enabled)
    return TransportBundle(
        live=enabled,
        search_transport_map=search_map,
        body_transport=body_client.transport if body_client else None,
        body_client=body_client,
    )