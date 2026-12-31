from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from incoming_adapter import normalize_report_status

DEFAULT_MANIFEST = Path("papers.csv")
DEFAULT_REPORT_DIR = Path("manifests/incoming_reports")


def load_csv_paper_ids(manifest: Path) -> set[str]:
    if not manifest.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest}")
    with manifest.open(encoding="utf-8-sig", newline="") as f:
        return {(row.get("paper_id") or "").strip() for row in csv.DictReader(f) if (row.get("paper_id") or "").strip()}


def iter_report_files(report_dir: Path | None, report_file: Path | None) -> list[Path]:
    if report_file:
        if not report_file.is_file():
            raise FileNotFoundError(f"Report not found: {report_file}")
        return [report_file]
    if report_dir is None:
        report_dir = DEFAULT_REPORT_DIR
    if not report_dir.is_dir():
        return []
    return sorted(report_dir.glob("*.json"))


def promote_ok_paper_ids_from_report(path: Path, cluster: str | None) -> set[str]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        return set()
    schema = (data.get("schema_version") or "").strip()
    results = data.get("results")
    if schema != "1.0" or not isinstance(results, list):
        return set()
    ids: set[str] = set()
    for row in results:
        if not isinstance(row, dict):
            continue
        if normalize_report_status(row) != "ok":
            continue
        cid = (row.get("cluster_id") or "").strip()
        if cluster and cid != cluster:
            continue
        pid = (row.get("paper_id") or "").strip()
        if pid:
            ids.add(pid)
    return ids


def collect_promote_ok_ids(
    *,
    report_dir: Path | None,
    report_file: Path | None,
    cluster: str | None,
) -> tuple[set[str], list[Path]]:
    files = iter_report_files(report_dir, report_file)
    all_ids: set[str] = set()
    for f in files:
        all_ids |= promote_ok_paper_ids_from_report(f, cluster)
    return all_ids, files


def run_check(
    *,
    manifest: Path,
    report_dir: Path | None,
    report_file: Path | None,
    cluster: str | None,
    mode: str,
) -> int:
    csv_ids = load_csv_paper_ids(manifest)
    ok_ids, files = collect_promote_ok_ids(report_dir=report_dir, report_file=report_file, cluster=cluster)
    missing = sorted(ok_ids - csv_ids)

    print(f"check_registered_papers: mode={mode} cluster={cluster or '*'} reports={len(files)}")
    print(f"promote_ok_paper_ids={len(ok_ids)} csv_paper_ids={len(csv_ids)} missing_in_csv={len(missing)}")
    if missing:
        print("missing_in_csv (pending registration in papers.csv; not written to skip/license logs):")
        for pid in missing:
            print(f"  - {pid}")

    if mode == "strict" and missing:
        return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Verify promote-ok paper_id values exist in root papers.csv before promotion"
    )
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST, help="Root papers.csv path")
    parser.add_argument("--report-dir", type=Path, default=None, help="Directory of incoming_reports JSON")
    parser.add_argument("--report", type=Path, default=None, help="Single incoming report JSON")
    parser.add_argument("--cluster", default=None, help="Filter by cluster_id")
    parser.add_argument(
        "--mode",
        choices=("warn", "strict"),
        default="warn",
        help="warn: list missing IDs and exit 0; strict: exit 1 if any missing",
    )
    args = parser.parse_args()
    if not args.report and args.report_dir is None:
        args.report_dir = DEFAULT_REPORT_DIR

    try:
        code = run_check(
            manifest=args.manifest,
            report_dir=args.report_dir,
            report_file=args.report,
            cluster=(args.cluster or "").strip() or None,
            mode=args.mode,
        )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    raise SystemExit(code)


if __name__ == "__main__":
    main()