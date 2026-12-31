from __future__ import annotations

import argparse
import csv
import json
import re
import time
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from url_filter import DEFAULT_LICENSE_EXCLUDED_LOG, filter_digest_items_by_url, load_cache, pick_url

DEFAULT_MANIFEST = "papers.csv"
SKIP_LOG = Path("logs/promote_skip.jsonl")
CITE_PATTERN = re.compile(r"\[([A-Z]{2,}-[A-Z0-9]+-\d{4,})\]")
HEADING_CITE = re.compile(r"^### \[([A-Z]{2,}-[A-Z0-9]+-\d{4,})\]\s*$")


def resolve_manifest(path: str | None) -> Path:
    raw = (path or DEFAULT_MANIFEST).strip()
    p = Path(raw)
    if not p.is_file():
        raise FileNotFoundError(f"Manifest not found: {p}")
    return p


def load_json_paper(path: Path) -> dict | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8-sig"))


def summarize_skip_log(skip_log: Path) -> Counter[str]:
    counts: Counter[str] = Counter()
    if not skip_log.is_file():
        return counts
    with skip_log.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            counts[rec.get("reason") or "unknown"] += 1
    return counts


def select_papers_for_digest(
    cluster: str,
    manifest_path: Path,
    papers_root: Path,
    cache,
    now: float,
) -> tuple[list[dict], dict[str, int]]:
    stats = {
        "manifest_rows": 0,
        "json_present": 0,
        "included": 0,
        "excluded_no_json": 0,
        "excluded_url_cache": 0,
    }
    included: list[dict] = []

    with manifest_path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    cluster_rows = [
        r
        for r in rows
        if (r.get("cluster_id") or "").strip() == cluster or (r.get("cluster") or "").strip() == cluster
    ]
    if not cluster_rows:
        cluster_rows = rows
    stats["manifest_rows"] = len(cluster_rows)

    candidates: list[dict] = []
    for row in cluster_rows:
        pid = (row.get("paper_id") or "").strip()
        if not pid:
            continue
        json_path = papers_root / cluster / f"{pid}.json"
        if not json_path.is_file():
            stats["excluded_no_json"] += 1
            continue
        stats["json_present"] += 1
        payload = load_json_paper(json_path)
        if not payload:
            stats["excluded_no_json"] += 1
            continue
        url = pick_url(row) or pick_url(payload)
        candidates.append(
            {
                "paper_id": pid,
                "cluster_id": cluster,
                "url": url,
                "payload": payload,
                "json_path": json_path,
            }
        )

    accepted, url_stats = filter_digest_items_by_url(candidates, cache, url_field="url", now=now)
    stats["excluded_url_cache"] = url_stats["skipped_permanent"] + url_stats["skipped_cooldown"]
    stats["included"] = len(accepted)
    return accepted, stats


def render_digest(cluster: str, papers: list[dict], stats: dict, skip_counts: Counter[str]) -> str:
    lines = [
        f"# Digest {cluster}",
        "",
        "## Metadata",
        f"- cluster: {cluster}",
        f"- manifest_rows: {stats['manifest_rows']}",
        f"- referenced_json: {stats['json_present']}",
        f"- included_in_digest: {stats['included']}",
        f"- excluded_missing_json: {stats['excluded_no_json']}",
        f"- excluded_by_url_cache: {stats['excluded_url_cache']}",
        f"- promote_skip_log_reasons: {dict(skip_counts)}",
        "",
        "## References",
    ]
    for p in sorted(papers, key=lambda x: x["paper_id"]):
        pid = p["paper_id"]
        url = p.get("url") or ""
        lines.append(f"- [{pid}]({url})" if url else f"- [{pid}]")

    lines.extend(["", "## Body"])
    for p in sorted(papers, key=lambda x: x["paper_id"]):
        pid = p["paper_id"]
        text = (p["payload"].get("text") or "").strip()
        excerpt = text[:500] + ("…" if len(text) > 500 else "")
        lines.extend([f"### [{pid}]", "", excerpt, ""])
    return "\n".join(lines).rstrip() + "\n"


def extract_citation_ids(markdown: str) -> set[str]:
    cited: set[str] = set()
    for match in CITE_PATTERN.finditer(markdown):
        cited.add(match.group(1))
    for line in markdown.splitlines():
        hm = HEADING_CITE.match(line.strip())
        if hm:
            cited.add(hm.group(1))
    return cited


def validate_citations(markdown: str, allowed_ids: set[str]) -> list[str]:
    invalid = [pid for pid in extract_citation_ids(markdown) if pid not in allowed_ids]
    return sorted(set(invalid))


def main() -> None:
    parser = argparse.ArgumentParser(description="Build cluster digest from promoted papers/ JSON only")
    parser.add_argument("cluster", help="Cluster id (e.g. JP-ENV or CLU-XXXX)")
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST)
    parser.add_argument("--papers-root", default="papers")
    parser.add_argument("--output-dir", default="digests")
    parser.add_argument("--skip-log", default=str(SKIP_LOG))
    args = parser.parse_args()

    manifest_path = resolve_manifest(args.manifest)
    cache = load_cache(manifest_path, Path(args.skip_log), DEFAULT_LICENSE_EXCLUDED_LOG)
    now = time.time()

    papers, stats = select_papers_for_digest(
        args.cluster,
        manifest_path,
        Path(args.papers_root),
        cache,
        now,
    )
    skip_counts = summarize_skip_log(Path(args.skip_log))
    allowed_ids = {p["paper_id"] for p in papers}
    body = render_digest(args.cluster, papers, stats, skip_counts)

    invalid = validate_citations(body, allowed_ids)
    if invalid:
        raise SystemExit(f"Digest cites unknown paper ids: {', '.join(invalid)}")

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{args.cluster}.md"
    out_path.write_text(body, encoding="utf-8")
    print(f"Wrote {out_path} (included={stats['included']}, json={stats['json_present']})")


if __name__ == "__main__":
    main()