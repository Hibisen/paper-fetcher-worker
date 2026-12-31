import argparse
import csv
import hashlib
import json
import os
import re
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from url_filter import (
    PERMANENT_REASONS,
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
DEFAULT_COOLDOWN_SEC = 7 * 86400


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


def load_entries(target: Path) -> list[dict]:
    data = json.loads(target.read_text(encoding="utf-8-sig"))
    if isinstance(data, dict) and isinstance(data.get("results"), list):
        return data["results"]
    if isinstance(data, dict) and data.get("paper_id"):
        return [
            {
                "paper_id": data["paper_id"],
                "cluster_id": data.get("cluster_id") or target.parent.name or "UNASSIGNED",
                "status": "ok",
                "payload": data,
            }
        ]
    return []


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


def log_url_skip(
    *,
    url: str,
    reason: str,
    dry_run: bool,
    paper_id: str = "",
    cluster_id: str = "",
    cache_entry_reason: str | None = None,
    retry_after: float | None = None,
) -> None:
    canon = canonical_skip_reason(cache_entry_reason or reason)
    if retry_after is None:
        retry_after = 0.0 if canon in PERMANENT_REASONS else time.time() + DEFAULT_COOLDOWN_SEC
    extra = {}
    if paper_id:
        extra["paper_id"] = paper_id
    if cluster_id:
        extra["cluster_id"] = cluster_id
    append_skip_log(
        url=url,
        reason=reason,
        retry_after=retry_after,
        dry_run=dry_run,
        log_path=SKIP_LOG,
        extra=extra or None,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("target", help="Report JSON or incoming paper JSON (or papers/incoming)")
    parser.add_argument(
        "--manifest",
        default=None,
        help=f"Manifest CSV path (default: env PAPERS_MANIFEST or {DEFAULT_MANIFEST})",
    )
    parser.add_argument("--min-chars", type=int, default=200)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    csv_path = resolve_manifest(args.manifest)
    cache = load_cache(csv_path, SKIP_LOG)

    target = Path(args.target)
    if target.is_dir():
        entries = []
        for f in sorted(target.rglob("*.json")):
            entries.extend(load_entries(f))
    else:
        entries = load_entries(target)

    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        rows = list(reader)

    row_by_id = {(r.get("paper_id") or "").strip(): r for r in rows}

    enriched: list[dict] = []
    for entry in entries:
        pid = (entry.get("paper_id") or "").strip()
        row = row_by_id.get(pid)
        enriched.append({**entry, "url": url_for_entry(entry, row)})

    now = time.time()
    accepted, url_stats = filter_items_by_url(enriched, cache, url_field="url", now=now)
    accepted_ids = {(e.get("paper_id") or "").strip() for e in accepted}
    url_skipped = 0
    for entry in enriched:
        pid = (entry.get("paper_id") or "").strip()
        if pid in accepted_ids:
            continue
        u = entry.get("url") or ""
        k = url_key(u)
        if not k:
            continue
        centry = cache.get(k)
        if not centry:
            continue
        bucket = skip_reason_for_cache_entry(centry, now)
        if bucket == "retry_allowed":
            continue
        url_skipped += 1
        log_url_skip(
            url=u,
            reason=bucket,
            cache_entry_reason=centry.reason,
            retry_after=centry.retry_after,
            dry_run=args.dry_run,
            paper_id=pid,
            cluster_id=(entry.get("cluster_id") or "").strip(),
        )
        print(f"[SKIP/URL] {pid}: {bucket} ({centry.reason})")

    print(
        "url_filter stats: "
        f"total={url_stats['total']} accepted={url_stats['accepted']} "
        f"skipped_promoted={url_stats['skipped_promoted']} "
        f"skipped_permanent={url_stats['skipped_permanent']} "
        f"skipped_cooldown={url_stats['skipped_cooldown']} no_url={url_stats['no_url']}"
    )

    summary = {"promoted": 0, "quarantined": 0, "missing_incoming": 0, "skipped_url": url_skipped}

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
                else:
                    log_url_skip(
                        url=entry_url,
                        reason=canonical_skip_reason(reason),
                        dry_run=args.dry_run,
                        paper_id=pid,
                        cluster_id=cluster,
                    )
                print(f"[SKIP/Q] {pid} ({cluster}): {reason}")
                continue
            payload = json.loads(incoming_path.read_text(encoding="utf-8-sig"))
            if not entry_url:
                entry_url = pick_url(payload)

        text = payload.get("text") or ""
        actual_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        reported_sha = (payload.get("sha256") or "").strip().lower()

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
                else:
                    log_url_skip(
                        url=entry_url,
                        reason=reason_str,
                        dry_run=args.dry_run,
                        paper_id=pid,
                        cluster_id=cluster,
                    )
            if any("short" in r for r in reasons):
                log_url_skip(
                    url=entry_url,
                    reason="short_or_empty",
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
        with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    print(
        f"Done (dry_run={args.dry_run}, manifest={csv_path}): "
        f"promoted={summary['promoted']}, quarantined={summary['quarantined']}, "
        f"missing_incoming={summary['missing_incoming']}, skipped_url={summary['skipped_url']}"
    )


if __name__ == "__main__":
    main()