from __future__ import annotations

import argparse
import csv
import json
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from url_filter import DEFAULT_LICENSE_EXCLUDED_LOG, filter_digest_items_by_url, load_cache, pick_url

DEFAULT_MANIFEST = "papers.csv"
SKIP_LOG = Path("logs/promote_skip.jsonl")
LICENSE_LOG = DEFAULT_LICENSE_EXCLUDED_LOG
DEFAULT_OUTPUT_DIR = Path("digests/clusters")
INDEX_PATH = Path("digests/index.md")
DEFAULT_MAX_CHARS = 10_000
CITE_PATTERN = re.compile(r"\[([A-Z]{2,}-[A-Z0-9]+-\d{4,})\]")
HEADING_CITE = re.compile(r"^### \[([A-Z]{2,}-[A-Z0-9]+-\d{4,})\]\s*$")
PAPER_ID_PATTERN = re.compile(r"\b[A-Z]{2,}-[A-Z0-9]+-\d{4,}\b")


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


def summarize_jsonl_reasons(path: Path) -> Counter[str]:
    counts: Counter[str] = Counter()
    if not path.is_file():
        return counts
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            counts[rec.get("reason") or "unknown"] += 1
    return counts


def cluster_paper_ids(manifest_path: Path, cluster: str) -> set[str]:
    with manifest_path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    return {
        (r.get("paper_id") or "").strip()
        for r in rows
        if (r.get("cluster_id") or "").strip() == cluster or (r.get("cluster") or "").strip() == cluster
    }


def skip_summary_for_cluster(skip_log: Path, license_log: Path, cluster_ids: set[str]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for path, label in ((skip_log, "promote_skip"), (license_log, "license_excluded")):
        if not path.is_file():
            continue
        with path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                pid = (rec.get("paper_id") or "").strip()
                if cluster_ids and pid and pid not in cluster_ids:
                    continue
                reason = rec.get("reason") or label
                summary[reason] = summary.get(reason, 0) + 1
    return summary


def discover_clusters(papers_root: Path) -> list[str]:
    skip = {"incoming", "quarantine"}
    clusters: list[str] = []
    if not papers_root.is_dir():
        return clusters
    for child in sorted(papers_root.iterdir()):
        if not child.is_dir() or child.name in skip:
            continue
        if any(child.glob("*.json")):
            clusters.append(child.name)
    return clusters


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

    with manifest_path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    cluster_rows = [
        r
        for r in rows
        if (r.get("cluster_id") or "").strip() == cluster or (r.get("cluster") or "").strip() == cluster
    ]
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


def paper_body_section(p: dict) -> str:
    pid = p["paper_id"]
    text = (p["payload"].get("text") or "").strip()
    return f"### [{pid}]\n\n{text}\n"


def chunk_papers(papers: list[dict], max_chars: int) -> list[list[dict]]:
    ordered = sorted(papers, key=lambda x: x["paper_id"])
    chunks: list[list[dict]] = []
    current: list[dict] = []
    current_len = 0
    for p in ordered:
        section = paper_body_section(p)
        if current and current_len + len(section) > max_chars:
            chunks.append(current)
            current = []
            current_len = 0
        current.append(p)
        current_len += len(section)
    if current:
        chunks.append(current)
    return chunks


def render_article(
    article_id: str,
    cluster: str,
    papers: list[dict],
    stats: dict,
    skip_summary: dict[str, int],
) -> str:
    paper_ids = sorted(p["paper_id"] for p in papers)
    lines = [
        f"# {article_id}",
        "",
        "## Metadata",
        f"- article_id: {article_id}",
        f"- cluster: {cluster}",
        f"- level: L1",
        f"- paper_ids: {', '.join(paper_ids)}",
        f"- included_in_article: {len(papers)}",
        f"- manifest_rows_cluster: {stats['manifest_rows']}",
        f"- excluded_missing_json: {stats['excluded_no_json']}",
        f"- excluded_url_cache: {stats['excluded_url_cache']}",
        f"- skip_log_summary: {skip_summary}",
        f"- skip_log_detail: {SKIP_LOG.as_posix()}",
        "",
        "## References",
    ]
    for pid in paper_ids:
        p = next(x for x in papers if x["paper_id"] == pid)
        url = p.get("url") or ""
        lines.append(f"- [{pid}]({url})" if url else f"- [{pid}]")
    lines.extend(["", "## Body"])
    for p in papers:
        lines.append(paper_body_section(p).rstrip())
        lines.append("")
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


def read_index_entries(index_path: Path) -> list[dict]:
    if not index_path.is_file():
        return []
    entries: list[dict] = []
    for line in index_path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|") or line.startswith("| article_id") or line.startswith("| ---"):
            continue
        parts = [p.strip() for p in line.strip("|").split("|")]
        if len(parts) < 4:
            continue
        entries.append(
            {
                "article_id": parts[0],
                "cluster": parts[1],
                "paper_ids": parts[2],
                "skip_summary": parts[3],
            }
        )
    return entries


def write_index(entries: list[dict], index_path: Path) -> None:
    merged: dict[str, dict] = {e["article_id"]: e for e in read_index_entries(index_path)}
    for e in entries:
        merged[e["article_id"]] = e
    combined = list(merged.values())
    lines = [
        "# Digest index",
        "",
        f"- generated_at: {datetime.now(timezone.utc).isoformat()}",
        "",
        "| article_id | cluster | paper_ids | excluded_skip_summary |",
        "| --- | --- | --- | --- |",
    ]
    for e in sorted(combined, key=lambda x: x["article_id"]):
        lines.append(
            f"| {e['article_id']} | {e['cluster']} | {e['paper_ids']} | {e['skip_summary']} |"
        )
    lines.append("")
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text("\n".join(lines), encoding="utf-8")


def build_cluster_digests(
    cluster: str,
    manifest_path: Path,
    papers_root: Path,
    output_dir: Path,
    cache,
    max_chars: int,
    skip_log: Path,
    license_log: Path,
) -> list[dict]:
    now = time.time()
    papers, stats = select_papers_for_digest(cluster, manifest_path, papers_root, cache, now)
    cluster_ids = cluster_paper_ids(manifest_path, cluster)
    skip_summary = skip_summary_for_cluster(skip_log, license_log, cluster_ids)
    chunks = chunk_papers(papers, max_chars)
    if not chunks:
        chunks = [[]]
    index_entries: list[dict] = []
    output_dir.mkdir(parents=True, exist_ok=True)
    for seq, chunk in enumerate(chunks, start=1):
        article_id = f"{cluster}-L1-{seq:04d}"
        body = render_article(article_id, cluster, chunk, stats, skip_summary)
        allowed_ids = {p["paper_id"] for p in chunk}
        invalid = validate_citations(body, allowed_ids)
        if invalid:
            raise SystemExit(f"{article_id} cites unknown paper ids: {', '.join(invalid)}")
        out_path = output_dir / f"{article_id}.md"
        out_path.write_text(body, encoding="utf-8")
        index_entries.append(
            {
                "article_id": article_id,
                "cluster": cluster,
                "paper_ids": ", ".join(sorted(allowed_ids)) or "—",
                "skip_summary": json.dumps(skip_summary, ensure_ascii=False),
            }
        )
        print(f"Wrote {out_path} chars={len(body)} papers={len(chunk)}")
    return index_entries


def main() -> None:
    parser = argparse.ArgumentParser(description="Build L1 cluster digests from promoted papers/ JSON only")
    parser.add_argument("cluster", nargs="?", default=None, help="Cluster id (e.g. CLU-0001)")
    parser.add_argument("--all-clusters", action="store_true", help="Build for every cluster dir under papers/")
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST)
    parser.add_argument("--papers-root", default="papers")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    parser.add_argument("--skip-log", default=str(SKIP_LOG))
    parser.add_argument("--license-log", default=str(LICENSE_LOG))
    parser.add_argument("--index", default=str(INDEX_PATH))
    parser.add_argument("--write-index", action="store_true", help="Write digests/index.md")
    args = parser.parse_args()

    manifest_path = resolve_manifest(args.manifest)
    cache = load_cache(manifest_path, Path(args.skip_log), Path(args.license_log))
    papers_root = Path(args.papers_root)
    output_dir = Path(args.output_dir)

    if args.all_clusters:
        clusters = discover_clusters(papers_root)
    elif args.cluster:
        clusters = [args.cluster.strip()]
    else:
        raise SystemExit("Provide cluster argument or --all-clusters")

    all_index: list[dict] = []
    for cluster in clusters:
        entries = build_cluster_digests(
            cluster,
            manifest_path,
            papers_root,
            output_dir,
            cache,
            args.max_chars,
            Path(args.skip_log),
            Path(args.license_log),
        )
        all_index.extend(entries)

    if args.write_index and all_index:
        write_index(all_index, Path(args.index))


if __name__ == "__main__":
    main()