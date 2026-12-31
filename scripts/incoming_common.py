from __future__ import annotations

import hashlib
import json
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from license_nc import detect_nc_license
from url_filter import (
    DEFAULT_LICENSE_EXCLUDED_LOG,
    DEFAULT_SKIP_LOG,
    load_cache,
    normalize_url,
    skip_reason_for_cache_entry,
    url_key,
)

DEFAULT_QUERY_BANK = Path("config/query_bank.yaml")
DEFAULT_QUERY_HISTORY = Path("logs/query_history.jsonl")


def normalize_text_nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", (text or "").strip())


def normalize_url_incoming(url: str) -> str:
    """URL normalize for incoming pipeline (delegates to url_filter)."""
    return normalize_url(url)


def load_query_bank(path: Path | None = None) -> dict[str, Any]:
    path = path or DEFAULT_QUERY_BANK
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid query bank: {path}")
    return data


def query_fingerprint(cluster_id: str, axis: str, query_text: str) -> str:
    raw = f"{cluster_id}|{axis}|{normalize_text_nfkc(query_text)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load_query_history(path: Path | None = None) -> list[dict]:
    path = path or DEFAULT_QUERY_HISTORY
    if not path.is_file():
        return []
    rows: list[dict] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def append_query_history(
    record: dict,
    path: Path | None = None,
    *,
    dry_run: bool = False,
) -> None:
    path = path or DEFAULT_QUERY_HISTORY
    if dry_run:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _cluster_config(bank: dict[str, Any], cluster_id: str) -> dict[str, Any]:
    rotation = bank.get("cluster_rotation") or {}
    cfg = rotation.get(cluster_id)
    if not cfg:
        raise KeyError(f"Unknown cluster in query_bank: {cluster_id}")
    return cfg


def apply_global_excludes(query_text: str, bank: dict[str, Any]) -> str:
    terms = bank.get("global_exclude_terms") or []
    base = normalize_text_nfkc(query_text)
    if not terms:
        return base
    negatives = " ".join(f"-{normalize_text_nfkc(t).replace(' ', '')}" for t in terms if t)
    return f"{base} {negatives}".strip()


def _template_queries(cluster_id: str, bank: dict[str, Any]) -> list[tuple[str, str]]:
    cfg = _cluster_config(bank, cluster_id)
    topic = cfg.get("topic") or cluster_id
    enabled = {a.strip() for a in (cfg.get("enabled_axes") or [])}
    axes = bank.get("axes") or {}
    out: list[tuple[str, str]] = []
    for axis_key in cfg.get("axis_order") or []:
        axis_key = str(axis_key).strip()
        if axis_key not in enabled:
            continue
        axis = axes.get(axis_key) or {}
        for tpl in axis.get("templates") or []:
            q = str(tpl).format(topic=topic)
            out.append((axis_key, apply_global_excludes(q, bank)))
    return out


def _last_use_by_fingerprint(history: list[dict]) -> dict[str, float]:
    last: dict[str, float] = {}
    for rec in history:
        fp = rec.get("query_key") or rec.get("fingerprint")
        if not fp:
            continue
        ts = rec.get("timestamp_epoch")
        if ts is None:
            ts = datetime.fromisoformat(rec["timestamp"]).timestamp()
        last[fp] = max(last.get(fp, 0.0), float(ts))
    return last


def select_next_query(
    cluster_id: str,
    bank: dict[str, Any] | None = None,
    history: list[dict] | None = None,
    *,
    now: float | None = None,
    history_path: Path | None = None,
) -> dict | None:
    """
    Pick the next query for cluster rotation, respecting per-cluster cooldown.
    Returns None when every candidate is still on cooldown.
    """
    now = time.time() if now is None else now
    bank = bank or load_query_bank()
    history = history if history is not None else load_query_history(history_path)
    cfg = _cluster_config(bank, cluster_id)
    cooldown_h = float(
        cfg.get("query_cooldown_hours") or bank.get("default_query_cooldown_hours") or 168
    )
    cooldown_sec = cooldown_h * 3600
    last_use = _last_use_by_fingerprint(history)

    for axis, query_text in _template_queries(cluster_id, bank):
        fp = query_fingerprint(cluster_id, axis, query_text)
        prev = last_use.get(fp, 0.0)
        if now - prev >= cooldown_sec:
            return {
                "cluster_id": cluster_id,
                "axis": axis,
                "query": query_text,
                "query_key": fp,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "timestamp_epoch": now,
            }
    return None


def record_query_use(selected: dict, *, history_path: Path | None = None, dry_run: bool = False) -> None:
    append_query_history(selected, path=history_path, dry_run=dry_run)


@dataclass
class PrefilterDecision:
    accept: bool
    reason: str
    detail: str = ""


def prefilter_url_candidate(
    *,
    url: str,
    paper_id: str = "",
    papers_csv: Path,
    skip_log: Path | None = None,
    license_log: Path | None = None,
    license_sources: list[dict] | None = None,
    now: float | None = None,
) -> PrefilterDecision:
    """
    Apply license NC check and url_filter cache (promoted / permanent skip / cooldown).
    """
    now = time.time() if now is None else now
    skip_log = skip_log or DEFAULT_SKIP_LOG
    license_log = license_log or DEFAULT_LICENSE_EXCLUDED_LOG
    norm_url = normalize_url_incoming(url)

    for src in license_sources or []:
        hit, field = detect_nc_license(src)
        if hit:
            return PrefilterDecision(False, "license_nc", f"{hit} in {field}")

    if not norm_url and not paper_id:
        return PrefilterDecision(True, "ok", "no_url")

    cache = load_cache(papers_csv, skip_log, license_log, now=now)
    pid = (paper_id or "").strip()
    if pid and pid in cache.excluded_paper_ids:
        return PrefilterDecision(False, "skipped_permanent", "excluded_paper_id")

    k = url_key(norm_url)
    if not k:
        return PrefilterDecision(True, "ok", "empty_url_key")

    entry = cache.by_url.get(k)
    if not entry:
        return PrefilterDecision(True, "ok", "not_in_cache")

    if entry.reason == "license_nc":
        return PrefilterDecision(False, "license_nc", "url_in_license_log")

    bucket = skip_reason_for_cache_entry(entry, now)
    if bucket == "retry_allowed":
        return PrefilterDecision(True, "ok", "cooldown_elapsed")
    return PrefilterDecision(False, bucket, entry.reason)


def list_queries_for_cluster(cluster_id: str, bank: dict[str, Any] | None = None) -> list[dict]:
    """Expand all template queries for a cluster (offline inspection / tests)."""
    bank = bank or load_query_bank()
    return [
        {"cluster_id": cluster_id, "axis": axis, "query": q, "query_key": query_fingerprint(cluster_id, axis, q)}
        for axis, q in _template_queries(cluster_id, bank)
    ]