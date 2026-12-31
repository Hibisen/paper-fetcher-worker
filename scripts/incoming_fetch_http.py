from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urlparse

DEFAULT_USER_AGENT = (
    "ChoiceForThePlanetIncomingFetcher/1.0 (+https://choicefortheplanet.com/jp/issue/)"
)
DEFAULT_TIMEOUT_SEC = 15.0
MIN_DOMAIN_INTERVAL_SEC = 1.0
RETRY_STATUS_CODES = {429, 500, 502, 503, 504}
NO_RETRY_STATUS_CODES = {403, 404}


@dataclass
class HttpResponse:
    status_code: int
    content: bytes
    headers: dict[str, str] = field(default_factory=dict)
    url: str = ""
    error: str | None = None


HttpTransport = Callable[[str], HttpResponse]

SleepFn = Callable[[float], None]
MonotonicFn = Callable[[], float]


class DomainRateLimiter:
    def __init__(
        self,
        min_interval: float = MIN_DOMAIN_INTERVAL_SEC,
        *,
        sleep_fn: SleepFn | None = None,
        monotonic_fn: MonotonicFn | None = None,
    ):
        self.min_interval = min_interval
        self.sleep_fn = sleep_fn or time.sleep
        self.monotonic_fn = monotonic_fn or time.monotonic
        self._last_by_domain: dict[str, float] = {}

    def wait(self, url: str) -> None:
        domain = urlparse(url).netloc.lower() or "_"
        now = self.monotonic_fn()
        prev = self._last_by_domain.get(domain, 0.0)
        delay = self.min_interval - (now - prev)
        if delay > 0:
            self.sleep_fn(delay)
        self._last_by_domain[domain] = self.monotonic_fn()


class RetryHttpClient:
    """
    Wraps a transport with per-domain rate limiting and limited retries.
    """

    def __init__(
        self,
        transport: HttpTransport,
        *,
        rate_limiter: DomainRateLimiter | None = None,
        max_retries: int = 2,
        backoff_base: float = 1.0,
        sleep_fn: SleepFn | None = None,
    ):
        self.transport = transport
        self.rate_limiter = rate_limiter or DomainRateLimiter(sleep_fn=sleep_fn)
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.sleep_fn = sleep_fn or time.sleep

    def fetch(self, url: str) -> HttpResponse:
        self.rate_limiter.wait(url)
        attempt = 0
        last: HttpResponse | None = None
        while attempt <= self.max_retries:
            try:
                resp = self.transport(url)
            except OSError as exc:
                return HttpResponse(0, b"", url=url, error=type(exc).__name__)
            except Exception as exc:
                return HttpResponse(0, b"", url=url, error=type(exc).__name__)

            last = resp
            if resp.error:
                return resp
            if resp.status_code in NO_RETRY_STATUS_CODES:
                return resp
            if resp.status_code in RETRY_STATUS_CODES and attempt < self.max_retries:
                self.sleep_fn(self.backoff_base * (2**attempt))
                attempt += 1
                continue
            return resp
        return last or HttpResponse(0, b"", url=url, error="empty")