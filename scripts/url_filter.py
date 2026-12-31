from __future__ import annotations

import csv
import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

URL_FIELD_FALLBACK = ("url", "source_url", "pdf_url", "link")

DROP_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "ref",
    "fbclid",
    "gclid",
    "igshid",
}
PERMANENT_REASONS = {"short_or_empty", "blocked", "paywall", "not_found", "404"}
PROMOTED_STATUSES = {"promoted", "done", "fetched"}


def pick_url(row: dict) -> str:
    """Return the first non-empty URL from known CSV / payload column names."""
    for key in URL_FIELD_FALLBACK:
        val = (row.get(key) or "").strip()
        if val:
            return val
    return ""


def normalize_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    p = urlparse(raw)
    scheme = "https" if p.scheme in ("http", "https", "") else p.scheme.lower()
    netloc = p.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = p.path.rstrip("/") or "/"
    filtered_q = [
        (k, v) for k, v in parse_qsl(p.query, keep_blank_values=False) if k.lower() not in DROP_PARAMS
    ]
    query = urlencode(sorted(filtered_q))
    return urlunparse((scheme, netloc, path, "", query, ""))


def url_key(url: str) -> str:
    norm = normalize_url(url)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest() if norm else ""


@dataclass
class CacheEntry:
    status: str  # "promoted" | "skipped"
    reason: str  # "fetch_error" | "short_or_empty" | etc.
    retry_after: float  # epoch seconds (0 = permanent)
    hits: int = 1


def append_skip_log(
    *,
    reason: str,
    log_path: Path | None = None,
    url: str = "",
    url_key_value: str | None = None,
    retry_after: float | None = None,
    dry_run: bool = False,
    extra: dict | None = None,
) -> dict:
    """
  Append one JSONL record. Empty url_key is stored but must not be used for cache lookups.
    """
    log_path = log_path or Path("logs/promote_skip.jsonl")
    k = (url_key_value or "").strip() or url_key(url)
    now = time.time()
    record: dict = {
        "url": url or "",
        "url_key": k,
        "reason": reason,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "retry_after": float(retry_after if retry_after is not None else 0.0),
    }
    if extra:
        record.update(extra)
    if not dry_run:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def load_cache(
    papers_csv: Path,
    skip_jsonl: Path | None = None,
    default_cooldown_sec: int = 7 * 86400,
    now: float | None = None,
) -> dict[str, CacheEntry]:
    now = time.time() if now is None else now
    cache: dict[str, CacheEntry] = {}

    if papers_csv.exists():
        with papers_csv.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                url = pick_url(row)
                status = (row.get("status") or "").strip().lower()
                k = url_key(url)
                if not k:
                    continue
                if status in PROMOTED_STATUSES:
                    cache[k] = CacheEntry(status="promoted", reason="already_in_csv", retry_after=0.0)

    if skip_jsonl and skip_jsonl.exists():
        with skip_jsonl.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                url = pick_url(rec)
                k = (rec.get("url_key") or "").strip() or url_key(url)
                if not k:
                    continue
                reason = (rec.get("reason") or "fetch_error").strip()
                prev = cache.get(k)
                hits = (prev.hits + 1) if prev else 1
                if reason in PERMANENT_REASONS or rec.get("permanent") is True:
                    retry_after = 0.0
                else:
                    retry_after = float(rec.get("retry_after") or (now + default_cooldown_sec))
                cache[k] = CacheEntry(status="skipped", reason=reason, retry_after=retry_after, hits=hits)

    return cache


def skip_reason_for_cache_entry(entry: CacheEntry, now: float) -> str:
    if entry.status == "promoted":
        return "skipped_promoted"
    if entry.retry_after == 0.0:
        return "skipped_permanent"
    if now < entry.retry_after:
        return "skipped_cooldown"
    return "retry_allowed"


def filter_items_by_url(
    items: list[dict],
    cache: dict[str, CacheEntry],
    url_field: str = "url",
    now: float | None = None,
) -> tuple[list[dict], dict[str, int]]:
    now = time.time() if now is None else now
    accepted: list[dict] = []
    stats = {
        "total": len(items),
        "accepted": 0,
        "skipped_promoted": 0,
        "skipped_permanent": 0,
        "skipped_cooldown": 0,
        "no_url": 0,
    }

    for item in items:
        raw_url = item.get(url_field, "")
        if not (raw_url or "").strip():
            stats["no_url"] += 1
            accepted.append(item)
            stats["accepted"] += 1
            continue

        k = url_key(str(raw_url))
        if not k:
            stats["no_url"] += 1
            accepted.append(item)
            stats["accepted"] += 1
            continue

        entry = cache.get(k)
        if not entry:
            accepted.append(item)
            stats["accepted"] += 1
            continue

        bucket = skip_reason_for_cache_entry(entry, now)
        if bucket == "retry_allowed":
            accepted.append(item)
            stats["accepted"] += 1
        elif bucket == "skipped_promoted":
            stats["skipped_promoted"] += 1
        elif bucket == "skipped_permanent":
            stats["skipped_permanent"] += 1
        else:
            stats["skipped_cooldown"] += 1

    return accepted, stats


def filter_digest_items_by_url(
    items: list[dict],
    cache: dict[str, CacheEntry],
    url_field: str = "url",
    now: float | None = None,
) -> tuple[list[dict], dict[str, int]]:
    """
    For digest generation: exclude skipped (permanent/cooldown) URLs only.
    Promoted cache entries remain in the digest candidate set.
    """
    now = time.time() if now is None else now
    accepted: list[dict] = []
    stats = {
        "total": len(items),
        "accepted": 0,
        "skipped_permanent": 0,
        "skipped_cooldown": 0,
        "no_url": 0,
    }
    for item in items:
        raw_url = item.get(url_field, "")
        if not (raw_url or "").strip():
            stats["no_url"] += 1
            accepted.append(item)
            stats["accepted"] += 1
            continue
        k = url_key(str(raw_url))
        if not k:
            stats["no_url"] += 1
            accepted.append(item)
            stats["accepted"] += 1
            continue
        entry = cache.get(k)
        if not entry or entry.status != "skipped":
            accepted.append(item)
            stats["accepted"] += 1
            continue
        if entry.retry_after == 0.0:
            stats["skipped_permanent"] += 1
        elif now < entry.retry_after:
            stats["skipped_cooldown"] += 1
        else:
            accepted.append(item)
            stats["accepted"] += 1
    return accepted, stats