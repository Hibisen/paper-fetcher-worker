from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from url_filter import pick_url

SCHEMA_VERSION = "1.0"
ALLOWED_TEXT_PATH_PREFIX = ".cache/extracted"
MIN_PROMOTED_BODY_CHARS = 300


def normalize_report_status(row: dict[str, Any]) -> str:
    raw = (row.get("fetch_status") or row.get("status") or "ok").strip()
    if raw == "skipped_prefilter":
        return "skipped_preFilter"
    return raw


def safe_resolve_text_path(rel_path: str, repo_root: Path) -> Path | None:
    """
    Resolve repository-relative text_path under `.cache/extracted/` only.
    Returns None when the path is unsafe or invalid.
    """
    rel = (rel_path or "").strip().replace("\\", "/")
    if not rel or rel.startswith(("/", "\\")):
        return None
    if ".." in Path(rel).parts:
        return None
    prefix = ALLOWED_TEXT_PATH_PREFIX.rstrip("/") + "/"
    if not rel.startswith(prefix) and rel != ALLOWED_TEXT_PATH_PREFIX.rstrip("/"):
        return None
    try:
        root = repo_root.resolve()
        full = (root / rel).resolve()
        if os.path.commonpath([str(root), str(full)]) != str(root):
            return None
        return full
    except (OSError, ValueError):
        return None


def read_body_text(row: dict[str, Any], repo_root: Path) -> tuple[str, str | None]:
    """
    Load body text from inline body_text or text_path.
    Returns (text, error_code). error_code set when text should be short_or_empty.
    """
    inline = row.get("body_text")
    if inline is not None and str(inline).strip():
        return str(inline), None
    path_rel = (row.get("text_path") or "").strip()
    if not path_rel:
        payload = row.get("payload")
        if isinstance(payload, dict) and (payload.get("text") or "").strip():
            return str(payload["text"]), None
        return "", "missing_body"
    resolved = safe_resolve_text_path(path_rel, repo_root)
    if resolved is None:
        return "", "unsafe_text_path"
    if not resolved.is_file():
        return "", "missing_text_path"
    try:
        return resolved.read_text(encoding="utf-8"), None
    except OSError:
        return "", "read_error"


def build_promote_payload(row: dict[str, Any], repo_root: Path) -> dict[str, Any] | None:
    text, err = read_body_text(row, repo_root)
    stripped = text.strip()
    if err or not stripped or len(stripped) < MIN_PROMOTED_BODY_CHARS:
        return None
    sha = (row.get("text_sha256") or "").strip().lower()
    if not sha:
        sha = hashlib.sha256(stripped.encode("utf-8")).hexdigest()
    cluster = (row.get("cluster_id") or "UNASSIGNED").strip() or "UNASSIGNED"
    pid = (row.get("paper_id") or "").strip()
    url = (row.get("url") or pick_url(row) or "").strip()
    payload: dict[str, Any] = {
        "paper_id": pid,
        "cluster_id": cluster,
        "source_url": url,
        "sha256": sha,
        "text": stripped,
    }
    title = row.get("title")
    if title:
        payload["title"] = title
    lic = row.get("license_raw")
    if lic:
        payload[row.get("license_field") or "license"] = lic
    return payload


def adapt_schema_result(row: dict[str, Any], repo_root: Path) -> dict[str, Any]:
    status = normalize_report_status(row)
    pid = (row.get("paper_id") or "").strip()
    cluster = (row.get("cluster_id") or "UNASSIGNED").strip() or "UNASSIGNED"
    url = (row.get("url") or pick_url(row) or "").strip()
    entry: dict[str, Any] = {
        "paper_id": pid,
        "cluster_id": cluster,
        "status": status,
        "url": url,
        "title": row.get("title") or "",
    }

    if status == "skipped_preFilter":
        entry["payload"] = None
        return entry

    if status == "license_nc":
        entry["payload"] = None
        entry["_license_match"] = (row.get("license_raw") or "").strip()
        entry["_license_field"] = (row.get("license_field") or "license").strip()
        return entry

    if status in ("fetch_error", "short_or_empty"):
        entry["payload"] = None
        entry["_error"] = (row.get("error") or status).strip()
        return entry

    if status == "ok":
        if isinstance(row.get("payload"), dict) and (row["payload"].get("text") or "").strip():
            entry["payload"] = row["payload"]
            entry["status"] = "ok"
            return entry
        payload = build_promote_payload(row, repo_root)
        if payload:
            entry["payload"] = payload
            entry["status"] = "ok"
        else:
            entry["status"] = "short_or_empty"
            entry["payload"] = None
            entry["_error"] = row.get("error") or "body_unusable"
        return entry

    entry["payload"] = row.get("payload")
    return entry


def adapt_legacy_result(row: dict[str, Any]) -> dict[str, Any]:
    """Legacy batch row: status ok may reference papers/incoming only."""
    entry = dict(row)
    entry["status"] = (row.get("status") or "ok").strip()
    entry["url"] = (row.get("url") or pick_url(row) or "").strip()
    if "payload" not in entry:
        entry["payload"] = None
    return entry


def load_report_document(data: dict[str, Any], repo_root: Path) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        return []
    if isinstance(data.get("results"), list):
        schema = (data.get("schema_version") or "").strip()
        rows = data["results"]
        if schema == SCHEMA_VERSION or any(
            isinstance(r, dict) and ("fetch_status" in r or "body_text" in r or "text_path" in r)
            for r in rows
        ):
            return [adapt_schema_result(r, repo_root) for r in rows if isinstance(r, dict)]
        return [adapt_legacy_result(r) for r in rows if isinstance(r, dict)]
    if data.get("paper_id"):
        return [
            {
                "paper_id": data["paper_id"],
                "cluster_id": data.get("cluster_id") or "UNASSIGNED",
                "status": "ok",
                "url": pick_url(data),
                "payload": data,
            }
        ]
    return []


def load_promote_entries(target: Path, repo_root: Path | None = None) -> list[dict[str, Any]]:
    repo_root = repo_root or Path.cwd()
    data = json.loads(target.read_text(encoding="utf-8-sig"))
    return load_report_document(data, repo_root)