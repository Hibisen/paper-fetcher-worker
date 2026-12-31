import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from incoming_adapter import load_promote_entries
from license_nc import detect_nc_license
from url_filter import (
    DEFAULT_LICENSE_EXCLUDED_LOG,
    PERMANENT_REASONS,
    append_license_excluded,
    append_skip_log,
    filter_items_by_url,
    load_cache,
    pick_url,
    skip_reason_for_cache_entry,
    url_key,
)

DEFAULT_MANIFEST = "papers.csv"
LEGACY_MANIFEST = "manifests/papers.csv"
SKIP_LOG = Path("logs/promote_skip.jsonl")
DEFAULT_MIN_CHARS = 300


def resolve_manifest(cli_manifest: str | None) -> Path:
    raw = (cli_manifest or os.environ.get("PAPERS_MANIFEST") or DEFAULT_MANIFEST).strip()
    if not raw:
        raise ValueError("Manifest path must not be empty")
    path = Path(raw)
    normalized = path.as_posix()
    if normalized == LEGACY_MANIFEST or normalized.endswith("/manifests/papers.csv"):
        raise ValueError(
            f"{LEGACY_MANIFEST} is not supported; use root {DEFAULT_MANIFEST} only"
        )
    if not path.is_file():
        raise FileNotFoundError(f"Manifest not found: {path}")
    return path


def detect_mojibake(text: str) -> str | None:
    if "\ufffd" in text:
        return "replacement_char"
    jp_chars = len(re.findall(r"[\u3040-\u30ff\u4e00-\u9fff]", text))
    if len(text) >= 200 and jp_chars < 20:
        return "low_japanese_ratio"
    return None


def load_entries(target: Path, *, repo_root: Path | None = None) -> list[dict]:
    """Load promote entries via incoming report adapter (schema 1.0 + legacy)."""
    return load_promote_entries(target, repo_root=repo_root or Path.cwd())


def url_for_entry(entry: dict, row: dict | None) -> str:
    if row:
        u = pick_url(row)
        if u:
            return u
    payload = entry.get("payload") or {}
    if isinstance(payload, dict):
        u = pick_url(payload)
        if u:
            return u
    return (entry.get("url") or "").strip()


def canonical_skip_reason(reason_str: str) -> str:
    lowered = reason_str.lower()
    if "short" in lowered:
        return "short_or_empty"
    if "fetch" in lowered:
        return "fetch_error"
    return reason_str.split(",")[0]


def record_permanent_skip(
    *,
    reason: str,
    url: str,
    dry_run: bool,
    paper_id: str = "",
    cluster_id: str = "",
    log_path: Path | None = None,
) -> None:
    canon = canonical_skip_reason(reason)
    if canon not in PERMANENT_REASONS and canon not in {"fetch_error", "short_or_empty"}:
        canon = reason if reason in PERMANENT_REASONS else canon
    extra = {}
    if paper_id:
        extra["paper_id"] = paper_id
    if cluster_id:
        extra["cluster_id"] = cluster_id
    append_skip_log(
        url=url,
        reason=canon if canon in PERMANENT_REASONS else reason,
        dry_run=dry_run,
        log_path=log_path or SKIP_LOG,
        retry_after=0.0,
        extra=extra or None,
        dedupe=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("target", help="Report JSON or incoming paper JSON (or papers/incoming)")
    parser.add_argument(
        "--manifest",
        default=None,
        help=f"Manifest CSV path (default: env PAPERS_MANIFEST or {DEFAULT_MANIFEST})",
    )
    parser.add_argument(
        "--min-chars",
        type=int,
        default=DEFAULT_MIN_CHARS,
        help=f"Minimum promoted body length (default {DEFAULT_MIN_CHARS}, aligned with fetch_incoming)",
    )
    parser.add_argument(
        "--cluster",
        default=os.environ.get("PROMOTE_CLUSTER_ID", "").strip() or None,
        help="Process only this cluster_id (optional)",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    csv_path = resolve_manifest(args.manifest)
    cache = load_cache(csv_path, SKIP_LOG, DEFAULT_LICENSE_EXCLUDED_LOG)

    repo_root = Path.cwd()
    target = Path(args.target)
    if target.is_dir():
        entries = []
        for f in sorted(target.rglob("*.json")):
            entries.extend(load_entries(f, repo_root=repo_root))
    else:
        entries = load_entries(target, repo_root=repo_root)

    if args.cluster:
        entries = [
            e
            for e in entries
            if (e.get("cluster_id") or "").strip() == args.cluster
        ]
        if not entries:
            print(f"No entries for cluster={args.cluster}")
            return

    summary = {
        "promoted": 0,
        "quarantined": 0,
        "missing_incoming": 0,
        "license_nc": 0,
        "skipped_preFilter": 0,
        "logged_fetch_error": 0,
        "logged_short_or_empty": 0,
    }

    promote_queue: list[dict] = []
    for entry in entries:
        pid = (entry.get("paper_id") or "").strip()
        cluster = (entry.get("cluster_id") or "UNASSIGNED").strip() or "UNASSIGNED"
        st = (entry.get("status") or "").strip()
        entry_url = (entry.get("url") or "").strip()

        if st == "skipped_preFilter":
            summary["skipped_preFilter"] += 1
            print(f"[SKIP/PREFILTER] {pid} ({cluster})")
            continue
        if st == "license_nc":
            summary["license_nc"] += 1
            lic_match = (entry.get("_license_match") or "").strip()
            lic_field = (entry.get("_license_field") or "license").strip()
            if not lic_match:
                hit, fld = detect_nc_license(
                    {"license": entry.get("title") or "", "rights": entry.get("title") or ""}
                )
                lic_match = hit or lic_match
                if hit and fld:
                    lic_field = fld
            append_license_excluded(
                paper_id=pid,
                url=entry_url,
                title=str(entry.get("title") or ""),
                license_match=lic_match or "license_nc",
                license_field=lic_field,
                dry_run=args.dry_run,
            )
            print(f"[SKIP/NC/REPORT] {pid} ({cluster})")
            continue
        if st == "fetch_error":
            summary["logged_fetch_error"] += 1
            record_permanent_skip(
                reason="fetch_error",
                url=entry_url,
                dry_run=args.dry_run,
                paper_id=pid,
                cluster_id=cluster,
            )
            print(f"[SKIP/FETCH/REPORT] {pid} ({cluster}): {entry.get('_error', st)}")
            continue
        if st == "short_or_empty":
            summary["logged_short_or_empty"] += 1
            record_permanent_skip(
                reason="short_or_empty",
                url=entry_url,
                dry_run=args.dry_run,
                paper_id=pid,
                cluster_id=cluster,
            )
            print(f"[SKIP/SHORT/REPORT] {pid} ({cluster}): {entry.get('_error', st)}")
            continue
        promote_queue.append(entry)

    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        rows = list(reader)

    row_by_id = {(r.get("paper_id") or "").strip(): r for r in rows}

    enriched: list[dict] = []
    for entry in promote_queue:
        pid = (entry.get("paper_id") or "").strip()
        row = row_by_id.get(pid)
        enriched.append({**entry, "url": url_for_entry(entry, row)})

    import time as _time

    now = _time.time()
    accepted, url_stats = filter_items_by_url(enriched, cache, url_field="url", now=now)
    accepted_ids = {(e.get("paper_id") or "").strip() for e in accepted}
    for entry in enriched:
        pid = (entry.get("paper_id") or "").strip()
        if pid in accepted_ids:
            continue
        u = entry.get("url") or ""
        k = url_key(u)
        centry = cache.by_url.get(k) if k else None
        if centry:
            print(f"[SKIP/URL] {pid}: {centry.reason}")
            bucket = skip_reason_for_cache_entry(centry, now)
            if bucket == "skipped_permanent" and centry.reason in PERMANENT_REASONS:
                record_permanent_skip(
                    reason=centry.reason,
                    url=u,
                    dry_run=args.dry_run,
                    paper_id=pid,
                    cluster_id=(entry.get("cluster_id") or "").strip(),
                )

    print(
        "url_filter stats: "
        f"total={url_stats['total']} accepted={url_stats['accepted']} "
        f"skipped_promoted={url_stats['skipped_promoted']} "
        f"skipped_permanent={url_stats['skipped_permanent']} "
        f"skipped_cooldown={url_stats['skipped_cooldown']} "
        f"skipped_license_nc={url_stats.get('skipped_license_nc', 0)} "
        f"no_url={url_stats['no_url']}"
    )

    for entry in accepted:
        pid = (entry.get("paper_id") or "").strip()
        cluster = (entry.get("cluster_id") or "UNASSIGNED").strip() or "UNASSIGNED"
        rep_status = (entry.get("status") or "").strip()
        if not pid:
            continue

        row = row_by_id.get(pid)
        expected_sha = ((row.get("expected_sha256") if row else "") or "").strip().lower()
        entry_url = entry.get("url") or ""

        payload = entry.get("payload")
        if payload is None:
            incoming_path = Path("papers/incoming") / cluster / f"{pid}.json"
            if rep_status != "ok" or not incoming_path.exists():
                reason = rep_status if rep_status != "ok" else "missing_incoming_json"
                summary["missing_incoming" if not incoming_path.exists() else "quarantined"] += 1
                if row is not None:
                    row["status"] = f"quarantined:{reason}"
                canon = canonical_skip_reason(reason)
                if canon in {"fetch_error", "short_or_empty"}:
                    record_permanent_skip(
                        reason=canon,
                        url=entry_url,
                        dry_run=args.dry_run,
                        paper_id=pid,
                        cluster_id=cluster,
                    )
                print(f"[SKIP/Q] {pid} ({cluster}): {reason}")
                continue
            payload = json.loads(incoming_path.read_text(encoding="utf-8-sig"))
            if not entry_url:
                entry_url = pick_url(payload)

        nc_match, nc_field = detect_nc_license(row, payload if isinstance(payload, dict) else None)
        if nc_match:
            summary["license_nc"] += 1
            title = (row.get("title") if row else "") or (payload.get("title") if isinstance(payload, dict) else "")
            append_license_excluded(
                paper_id=pid,
                url=entry_url,
                title=str(title or ""),
                license_match=nc_match,
                license_field=nc_field or "",
                dry_run=args.dry_run,
            )
            print(f"[SKIP/NC] {pid} ({cluster}): {nc_match} in {nc_field}")
            continue

        text = (payload.get("text") or "") if isinstance(payload, dict) else ""
        actual_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        reported_sha = (payload.get("sha256") or "").strip().lower() if isinstance(payload, dict) else ""

        reasons = []
        if len(text.strip()) < args.min_chars:
            reasons.append(f"short_text({len(text.strip())})")
        if reported_sha and reported_sha != actual_sha:
            reasons.append("payload_sha_mismatch")
        if expected_sha and expected_sha != actual_sha:
            reasons.append("expected_sha_mismatch")
        mojibake = detect_mojibake(text)
        if mojibake:
            reasons.append(mojibake)

        if reasons:
            reason_str = ",".join(reasons)
            summary["quarantined"] += 1
            quarantine_path = Path("papers/quarantine") / cluster / f"{pid}.json"
            if not args.dry_run:
                quarantine_path.parent.mkdir(parents=True, exist_ok=True)
                quarantine_path.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                if row is not None:
                    row["status"] = f"quarantined:{reason_str}"
            if any("short" in r for r in reasons):
                record_permanent_skip(
                    reason="short_or_empty",
                    url=entry_url,
                    dry_run=args.dry_run,
                    paper_id=pid,
                    cluster_id=cluster,
                )
            print(f"[QUARANTINE] {pid} ({cluster}): {reason_str}")
            continue

        promoted_path = Path("papers") / cluster / f"{pid}.json"
        summary["promoted"] += 1
        if not args.dry_run:
            promoted_path.parent.mkdir(parents=True, exist_ok=True)
            promoted_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            if row is not None:
                row["status"] = "fetched"
                row["expected_sha256"] = actual_sha
        print(f"[PROMOTE] {pid} ({cluster}) sha256={actual_sha[:12]}...")

    if not args.dry_run:
        extra_keys = set()
        for row in rows:
            extra_keys.update(row.keys())
        out_fields = list(fieldnames)
        for key in sorted(extra_keys):
            if key not in out_fields:
                out_fields.append(key)
        with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=out_fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

    print(
        f"Done (dry_run={args.dry_run}, manifest={csv_path}): "
        f"promoted={summary['promoted']}, quarantined={summary['quarantined']}, "
        f"missing_incoming={summary['missing_incoming']}, license_nc={summary['license_nc']}, "
        f"skipped_preFilter={summary['skipped_preFilter']}, "
        f"logged_fetch_error={summary['logged_fetch_error']}, "
        f"logged_short_or_empty={summary['logged_short_or_empty']}"
    )


if __name__ == "__main__":
    main()