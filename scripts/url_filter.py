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
PERMANENT_REASONS = {
    "short_or_empty",
    "fetch_error",
    "blocked",
    "paywall",
    "not_found",
    "404",
    "license_nc",
}
PROMOTED_STATUSES = {"promoted", "done", "fetched"}
# Operational bucket labels — never stored in promote_skip.jsonl
SKIP_LOG_IGNORE_REASONS = {
    "skipped_promoted",
    "skipped_permanent",
    "skipped_cooldown",
    "already_in_csv",
}

DEFAULT_SKIP_LOG = Path("logs/promote_skip.jsonl")
DEFAULT_LICENSE_EXCLUDED_LOG = Path("logs/license_excluded.jsonl")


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


def dedupe_key(reason: str, url: str, paper_id: str = "") -> tuple[str, str]:
    pid = (paper_id or "").strip()
    k = url_key(url)
    if k:
        return ("url", f"{reason}|{k}")
    if pid:
        return ("paper", f"{reason}|{pid}")
    return ("none", f"{reason}|")


def load_jsonl_keys(log_path: Path, key_fn) -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    if not log_path.exists():
        return keys
    with log_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            keys.add(key_fn(rec))
    return keys


def _skip_dedupe_key(rec: dict) -> tuple[str, str]:
    reason = (rec.get("reason") or "").strip()
    return dedupe_key(reason, pick_url(rec), (rec.get("paper_id") or "").strip())


def _license_dedupe_key(rec: dict) -> tuple[str, str]:
    return dedupe_key("license_nc", pick_url(rec), (rec.get("paper_id") or "").strip())


@dataclass
class CacheEntry:
    status: str  # "promoted" | "skipped"
    reason: str
    retry_after: float  # epoch seconds (0 = permanent)
    hits: int = 1


@dataclass
class UrlFilterCache:
    by_url: dict[str, CacheEntry]
    excluded_paper_ids: set[str]


def append_skip_log(
    *,
    reason: str,
    log_path: Path | None = None,
    url: str = "",
    url_key_value: str | None = None,
    retry_after: float | None = None,
    dry_run: bool = False,
    extra: dict | None = None,
    dedupe: bool = True,
) -> dict | None:
    """
    Append a permanent/error skip record. Returns None when dedupe skips a duplicate.
    """
    log_path = log_path or DEFAULT_SKIP_LOG
    if reason in SKIP_LOG_IGNORE_REASONS:
        return None
    k = (url_key_value or "").strip() or url_key(url)
    paper_id = (extra or {}).get("paper_id", "") if extra else ""
    if dedupe and not dry_run:
        existing = load_jsonl_keys(log_path, _skip_dedupe_key)
        if dedupe_key(reason, url, str(paper_id)) in existing:
            return None
    record: dict = {
        "url": url or "",
        "url_key": k,
        "reason": reason,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "retry_after": float(
            retry_after if retry_after is not None else (0.0 if reason in PERMANENT_REASONS else 0.0)
        ),
        "permanent": reason in PERMANENT_REASONS,
    }
    if extra:
        record.update(extra)
    if not dry_run:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def append_license_excluded(
    *,
    paper_id: str,
    url: str,
    title: str = "",
    license_match: str = "",
    license_field: str = "",
    log_path: Path | None = None,
    dry_run: bool = False,
    dedupe: bool = True,
) -> dict | None:
    log_path = log_path or DEFAULT_LICENSE_EXCLUDED_LOG
    if dedupe and not dry_run:
        existing = load_jsonl_keys(log_path, _license_dedupe_key)
        if dedupe_key("license_nc", url, paper_id) in existing:
            return None
    record = {
        "paper_id": paper_id,
        "url": url,
        "url_key": url_key(url),
        "title": title,
        "license_match": license_match,
        "license_field": license_field,
        "reason": "license_nc",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if not dry_run:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def load_cache(
    papers_csv: Path,
    skip_jsonl: Path | None = None,
    license_excluded_jsonl: Path | None = None,
    default_cooldown_sec: int = 7 * 86400,
    now: float | None = None,
) -> UrlFilterCache:
    now = time.time() if now is None else now
    cache: dict[str, CacheEntry] = {}
    excluded_ids: set[str] = set()

    if papers_csv.exists():
        with papers_csv.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                url = pick_url(row)
                status = (row.get("status") or "").strip().lower()
                k = url_key(url)
                pid = (row.get("paper_id") or "").strip()
                if status in PROMOTED_STATUSES and k:
                    cache[k] = CacheEntry(status="promoted", reason="already_in_csv", retry_after=0.0)
                if status.startswith("quarantined:") and k:
                    sub = status.split(":", 1)[-1]
                    reason = "fetch_error" if "fetch" in sub else "short_or_empty" if "short" in sub else sub
                    if reason in PERMANENT_REASONS:
                        cache[k] = CacheEntry(status="skipped", reason=reason, retry_after=0.0)

    if skip_jsonl and skip_jsonl.exists():
        with skip_jsonl.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                reason = (rec.get("reason") or "fetch_error").strip()
                if reason in SKIP_LOG_IGNORE_REASONS:
                    continue
                url = pick_url(rec)
                k = (rec.get("url_key") or "").strip() or url_key(url)
                if not k:
                    continue
                prev = cache.get(k)
                hits = (prev.hits + 1) if prev else 1
                if prev and prev.status == "promoted":
                    continue
                if reason in PERMANENT_REASONS or rec.get("permanent") is True:
                    retry_after = 0.0
                else:
                    retry_after = float(rec.get("retry_after") or (now + default_cooldown_sec))
                cache[k] = CacheEntry(status="skipped", reason=reason, retry_after=retry_after, hits=hits)
                pid = (rec.get("paper_id") or "").strip()
                if pid and (reason in PERMANENT_REASONS or retry_after == 0.0):
                    excluded_ids.add(pid)

    if license_excluded_jsonl and license_excluded_jsonl.exists():
        with license_excluded_jsonl.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                url = pick_url(rec)
                k = (rec.get("url_key") or "").strip() or url_key(url)
                pid = (rec.get("paper_id") or "").strip()
                if pid:
                    excluded_ids.add(pid)
                if k:
                    cache[k] = CacheEntry(status="skipped", reason="license_nc", retry_after=0.0)

    return UrlFilterCache(by_url=cache, excluded_paper_ids=excluded_ids)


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
    cache: UrlFilterCache,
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
        "skipped_license_nc": 0,
        "no_url": 0,
    }

    for item in items:
        pid = (item.get("paper_id") or "").strip()
        if pid and pid in cache.excluded_paper_ids:
            uk = url_key(str(item.get(url_field, "")))
            ent = cache.by_url.get(uk)
            if ent and ent.reason == "license_nc":
                stats["skipped_license_nc"] += 1
            stats["skipped_permanent"] += 1
            continue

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

        entry = cache.by_url.get(k)
        if not entry:
            accepted.append(item)
            stats["accepted"] += 1
            continue

        if entry.reason == "license_nc":
            stats["skipped_license_nc"] += 1
            stats["skipped_permanent"] += 1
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
    cache: UrlFilterCache,
    url_field: str = "url",
    now: float | None = None,
) -> tuple[list[dict], dict[str, int]]:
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
        pid = (item.get("paper_id") or "").strip()
        if pid and pid in cache.excluded_paper_ids:
            stats["skipped_permanent"] += 1
            continue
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
        entry = cache.by_url.get(k)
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