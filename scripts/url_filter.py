from __future__ import annotations

import csv
import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

DROP_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "ref", "fbclid", "gclid", "igshid",
}
PERMANENT_REASONS = {"short_or_empty", "blocked", "paywall", "not_found", "404"}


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
        (k, v) for k, v in parse_qsl(p.query, keep_blank_values=False)
        if k.lower() not in DROP_PARAMS
    ]
    query = urlencode(sorted(filtered_q))
    return urlunparse((scheme, netloc, path, "", query, ""))


def url_key(url: str) -> str:
    norm = normalize_url(url)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest() if norm else ""


@dataclass
class CacheEntry:
    status: str          # "promoted" | "skipped"
    reason: str          # "fetch_error" | "short_or_empty" | etc.
    retry_after: float   # epoch seconds (0 = permanent)
    hits: int = 1


def load_cache(
    papers_csv: Path,
    skip_jsonl: Path | None = None,
    default_cooldown_sec: int = 7 * 86400,
    now: float | None = None,
) -> dict[str, CacheEntry]:
    now = time.time() if now is None else now
    cache: dict[str, CacheEntry] = {}

    # 1. 正本 papers.csv から昇格済み URL を登録
    if papers_csv.exists():
        with papers_csv.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                url = row.get("url") or row.get("source_url") or ""
                status = (row.get("status") or "").strip().lower()
                k = url_key(url)
                if k and status in {"promoted", "done", ""}:
                    cache[k] = CacheEntry(status="promoted", reason="already_in_csv", retry_after=0.0)

    # 2. スキップログから除外 URL を集約（後勝ちで最新状態を反映）
    if skip_jsonl and skip_jsonl.exists():
        with skip_jsonl.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                url = rec.get("url") or rec.get("source_url") or ""
                k = rec.get("url_key") or url_key(url)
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


def filter_items_by_url(
    items: list[dict],
    cache: dict[str, CacheEntry],
    url_field: str = "url",
    now: float | None = None,
) -> tuple[list[dict], dict[str, int]]:
    now = time.time() if now is None else now
    accepted: list[dict] = []
    stats = {"total": len(items), "accepted": 0, "skipped_promoted": 0, "skipped_permanent": 0, "skipped_cooldown": 0}

    for item in items:
        k = url_key(item.get(url_field, ""))
        if not k:
            accepted.append(item)
            stats["accepted"] += 1
            continue

        entry = cache.get(k)
        if not entry:
            accepted.append(item)
            stats["accepted"] += 1
            continue

        if entry.status == "promoted":
            stats["skipped_promoted"] += 1
        elif entry.retry_after == 0.0:
            stats["skipped_permanent"] += 1
        elif now < entry.retry_after:
            stats["skipped_cooldown"] += 1
        else:
            # クールダウン経過 → 再試行を許可
            accepted.append(item)
            stats["accepted"] += 1

    return accepted, stats
