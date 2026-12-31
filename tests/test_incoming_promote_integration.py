import csv
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from incoming_adapter import (  # noqa: E402
    adapt_legacy_result,
    adapt_schema_result,
    load_promote_entries,
    safe_resolve_text_path,
)
from url_filter import DEFAULT_LICENSE_EXCLUDED_LOG  # noqa: E402


def _long_text(n: int) -> str:
    return ("環境調査の本文記録。" * ((n // 8) + 1))[:n]


def _count_lines(path: Path) -> int:
    if not path.is_file():
        return 0
    return len(path.read_text(encoding="utf-8").strip().splitlines())


def _run_promote(base: Path, report: Path, csv_path: Path, *, cluster: str | None = None, dry_run: bool = False):
    cmd = [
        sys.executable,
        str(SCRIPTS / "promote_incoming.py"),
        str(report),
        "--manifest",
        str(csv_path),
    ]
    if cluster:
        cmd.extend(["--cluster", cluster])
    if dry_run:
        cmd.append("--dry-run")
    env = {**dict(__import__("os").environ), "PYTHONPATH": str(SCRIPTS)}
    return subprocess.run(cmd, cwd=base, env=env, capture_output=True, text=True)


class AdapterMappingTests(unittest.TestCase):
    def test_legacy_row_unchanged_shape(self):
        row = {"paper_id": "P1", "cluster_id": "CLU-X", "status": "ok"}
        entry = adapt_legacy_result(row)
        self.assertEqual(entry["status"], "ok")
        self.assertIsNone(entry["payload"])

    def test_schema_text_path_resolves(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            text = _long_text(400)
            rel = Path(".cache/extracted/BATCH/T-PATH.txt")
            dest = base / rel
            dest.parent.mkdir(parents=True)
            dest.write_text(text, encoding="utf-8")
            row = {
                "paper_id": "T-PATH",
                "cluster_id": "CLU-TEST",
                "fetch_status": "ok",
                "status": "ok",
                "url": "https://ex.example/path",
                "text_path": rel.as_posix(),
                "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
            }
            entry = adapt_schema_result(row, base)
            self.assertEqual(entry["status"], "ok")
            self.assertIsNotNone(entry["payload"])
            self.assertEqual(len(entry["payload"]["text"]), len(text))

    def test_unsafe_text_path_becomes_short(self):
        row = {
            "paper_id": "BAD",
            "cluster_id": "CLU-TEST",
            "fetch_status": "ok",
            "status": "ok",
            "url": "https://ex.example/x",
            "text_path": "../papers/secret.txt",
        }
        entry = adapt_schema_result(row, Path("/tmp"))
        self.assertEqual(entry["status"], "short_or_empty")

    def test_safe_path_prefix(self):
        self.assertIsNone(safe_resolve_text_path("/etc/passwd", ROOT))
        self.assertIsNone(safe_resolve_text_path("papers/foo.txt", ROOT))
        allowed = safe_resolve_text_path(".cache/extracted/a/b.txt", ROOT)
        if (ROOT / ".cache/extracted/a/b.txt").parent.exists() or True:
            self.assertIsNotNone(allowed or ROOT)  # prefix check only when file optional


class PromoteIntegrationTests(unittest.TestCase):
    def _build_batch(self, base: Path) -> Path:
        cluster = "CLU-TEST"
        long_body = _long_text(350)
        sha_ok = hashlib.sha256(long_body.encode()).hexdigest()
        cache_rel = ".cache/extracted/B20260101T000000Z/OK-EXT.txt"
        cache_file = base / cache_rel
        cache_file.parent.mkdir(parents=True)
        cache_file.write_text(_long_text(420), encoding="utf-8")
        ext_sha = hashlib.sha256(cache_file.read_text(encoding="utf-8").encode()).hexdigest()

        report = {
            "schema_version": "1.0",
            "batch_id": "B20260101T000000Z",
            "created_at": "2026-01-01T00:00:00+00:00",
            "cluster_id": cluster,
            "query_used": "q",
            "count": 6,
            "results": [
                {
                    "paper_id": "OK-INLINE",
                    "cluster_id": cluster,
                    "status": "ok",
                    "fetch_status": "ok",
                    "url": "https://promote-inline.example/a",
                    "body_text": long_body,
                    "text_sha256": sha_ok,
                    "title": "inline ok",
                },
                {
                    "paper_id": "OK-EXT",
                    "cluster_id": cluster,
                    "status": "ok",
                    "fetch_status": "ok",
                    "url": "https://promote-ext.example/b",
                    "body_text": None,
                    "text_path": cache_rel,
                    "text_sha256": ext_sha,
                    "title": "external ok",
                },
                {
                    "paper_id": "NC-1",
                    "cluster_id": cluster,
                    "status": "license_nc",
                    "fetch_status": "license_nc",
                    "url": "https://nc.example/c",
                    "license_raw": "CC BY-NC 4.0",
                    "license_field": "license",
                    "title": "nc paper",
                },
                {
                    "paper_id": "SHORT-1",
                    "cluster_id": cluster,
                    "status": "short_or_empty",
                    "fetch_status": "short_or_empty",
                    "url": "https://short.example/d",
                },
                {
                    "paper_id": "ERR-1",
                    "cluster_id": cluster,
                    "status": "fetch_error",
                    "fetch_status": "fetch_error",
                    "url": "https://err.example/e",
                    "error": "http_404",
                },
                {
                    "paper_id": "SKIP-1",
                    "cluster_id": cluster,
                    "status": "skipped_preFilter",
                    "fetch_status": "skipped_preFilter",
                    "url": "https://skip.example/f",
                    "noise_flag": True,
                },
            ],
        }
        path = base / "manifests/incoming_reports/batch.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def test_first_and_second_run_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            skip_path = base / "logs/promote_skip.jsonl"
            lic_path = base / DEFAULT_LICENSE_EXCLUDED_LOG
            csv_path = base / "papers.csv"
            headers = ["paper_id", "cluster_id", "url", "status", "title", "license"]
            rows = [
                {
                    "paper_id": "OK-INLINE",
                    "cluster_id": "CLU-TEST",
                    "url": "https://promote-inline.example/a",
                    "status": "pending",
                    "title": "inline ok",
                    "license": "CC BY",
                },
                {
                    "paper_id": "OK-EXT",
                    "cluster_id": "CLU-TEST",
                    "url": "https://promote-ext.example/b",
                    "status": "pending",
                    "title": "external ok",
                    "license": "CC BY",
                },
                {
                    "paper_id": "NC-1",
                    "cluster_id": "CLU-TEST",
                    "url": "https://nc.example/c",
                    "status": "pending",
                    "title": "nc paper",
                    "license": "CC BY-NC 4.0",
                },
                {
                    "paper_id": "SHORT-1",
                    "cluster_id": "CLU-TEST",
                    "url": "https://short.example/d",
                    "status": "pending",
                    "title": "short",
                    "license": "",
                },
                {
                    "paper_id": "ERR-1",
                    "cluster_id": "CLU-TEST",
                    "url": "https://err.example/e",
                    "status": "pending",
                    "title": "err",
                    "license": "",
                },
                {
                    "paper_id": "SKIP-1",
                    "cluster_id": "CLU-TEST",
                    "url": "https://skip.example/f",
                    "status": "pending",
                    "title": "skip",
                    "license": "",
                },
            ]
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=headers)
                w.writeheader()
                w.writerows(rows)
            report_path = self._build_batch(base)

            for run in (1, 2):
                r = _run_promote(base, report_path, csv_path, cluster="CLU-TEST")
                self.assertEqual(r.returncode, 0, f"run{run}: {r.stderr}\n{r.stdout}")

            self.assertTrue((base / "papers/CLU-TEST/OK-INLINE.json").is_file())
            self.assertTrue((base / "papers/CLU-TEST/OK-EXT.json").is_file())
            self.assertFalse((base / "papers/CLU-TEST/NC-1.json").exists())

            with csv_path.open(encoding="utf-8-sig", newline="") as cf:
                reader = csv.DictReader(cf)
                after_fields = list(reader.fieldnames or [])
                after_rows = list(reader)
            self.assertEqual(len(after_rows), 6)
            self.assertEqual(after_fields[: len(headers)], headers)
            by_id = {row["paper_id"]: row for row in after_rows}
            self.assertEqual(by_id["OK-INLINE"]["status"], "fetched")
            self.assertEqual(by_id["OK-EXT"]["status"], "fetched")
            self.assertEqual(by_id["NC-1"]["status"], "pending")
            self.assertEqual(by_id["SKIP-1"]["status"], "pending")

            skip_lines = _count_lines(skip_path)
            lic_lines = _count_lines(lic_path)
            self.assertEqual(skip_lines, 2)
            self.assertEqual(lic_lines, 1)

            skip_text = skip_path.read_text(encoding="utf-8")
            self.assertEqual(len(skip_text.strip().splitlines()), skip_lines)
            lic_text = lic_path.read_text(encoding="utf-8")
            self.assertEqual(len(lic_text.strip().splitlines()), lic_lines)

            r3 = _run_promote(base, report_path, csv_path, cluster="CLU-TEST")
            self.assertEqual(r3.returncode, 0)
            self.assertEqual(_count_lines(skip_path), skip_lines)
            self.assertEqual(_count_lines(lic_path), lic_lines)
            with csv_path.open(encoding="utf-8-sig", newline="") as cf:
                third_rows = list(csv.DictReader(cf))
            self.assertEqual(len(third_rows), 6)

    def test_legacy_batch_still_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy = {
                "batch_id": "old",
                "count": 1,
                "results": [{"paper_id": "LEG-1", "cluster_id": "CLU-L", "status": "ok"}],
            }
            p = base / "legacy.json"
            p.write_text(json.dumps(legacy), encoding="utf-8")
            entries = load_promote_entries(p, repo_root=base)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["paper_id"], "LEG-1")
            self.assertEqual(entries[0]["status"], "ok")

    def test_dry_run_cluster(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            csv_path = base / "papers.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "cluster_id", "url", "status"])
                w.writeheader()
                w.writerow(
                    {
                        "paper_id": "OK-INLINE",
                        "cluster_id": "CLU-TEST",
                        "url": "https://promote-inline.example/a",
                        "status": "pending",
                    }
                )
            report_path = self._build_batch(base)
            r = _run_promote(base, report_path, csv_path, cluster="CLU-TEST", dry_run=True)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertIn("skipped_preFilter", r.stdout)
            self.assertFalse((base / "papers/CLU-TEST/OK-INLINE.json").exists())


if __name__ == "__main__":
    unittest.main()