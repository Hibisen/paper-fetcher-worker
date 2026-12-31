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

from check_registered_papers import collect_promote_ok_ids, run_check  # noqa: E402


def _file_digest(path: Path) -> str:
    if not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_report(base: Path, rows: list[dict]) -> Path:
    report = {
        "schema_version": "1.0",
        "batch_id": "B1",
        "results": rows,
    }
    p = base / "manifests/incoming_reports/batch.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    return p


class CheckRegisteredPapersTests(unittest.TestCase):
    def _seed_csv(self, base: Path, ids: list[str]) -> Path:
        csv_path = base / "papers.csv"
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["paper_id", "cluster_id", "url", "status", "title", "license"])
            w.writeheader()
            for pid in ids:
                w.writerow(
                    {
                        "paper_id": pid,
                        "cluster_id": "CLU-TEST",
                        "url": f"https://ex.example/{pid}",
                        "status": "pending",
                        "title": "t",
                        "license": "",
                    }
                )
        return csv_path

    def test_no_missing_strict_and_warn(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self._seed_csv(base, ["OK-1"])
            _write_report(
                base,
                [
                    {"paper_id": "OK-1", "cluster_id": "CLU-TEST", "status": "ok", "fetch_status": "ok"},
                    {"paper_id": "NC-1", "cluster_id": "CLU-TEST", "status": "license_nc", "fetch_status": "license_nc"},
                ],
            )
            for mode in ("warn", "strict"):
                code = run_check(
                    manifest=base / "papers.csv",
                    report_dir=base / "manifests/incoming_reports",
                    report_file=None,
                    cluster="CLU-TEST",
                    mode=mode,
                )
                self.assertEqual(code, 0, mode)

    def test_missing_warn_exit_0_strict_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self._seed_csv(base, ["OK-1"])
            _write_report(
                base,
                [{"paper_id": "MEGA-CACHE", "cluster_id": "CLU-TEST", "status": "ok", "fetch_status": "ok"}],
            )
            self.assertEqual(
                run_check(
                    manifest=base / "papers.csv",
                    report_dir=base / "manifests/incoming_reports",
                    report_file=None,
                    cluster="CLU-TEST",
                    mode="warn",
                ),
                0,
            )
            self.assertEqual(
                run_check(
                    manifest=base / "papers.csv",
                    report_dir=base / "manifests/incoming_reports",
                    report_file=None,
                    cluster="CLU-TEST",
                    mode="strict",
                ),
                1,
            )

    def test_non_ok_unregistered_not_in_promote_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self._seed_csv(base, [])
            report = _write_report(
                base,
                [
                    {"paper_id": "X-NC", "cluster_id": "CLU-TEST", "status": "license_nc", "fetch_status": "license_nc"},
                    {"paper_id": "X-FE", "cluster_id": "CLU-TEST", "status": "fetch_error", "fetch_status": "fetch_error"},
                    {"paper_id": "X-SH", "cluster_id": "CLU-TEST", "status": "short_or_empty", "fetch_status": "short_or_empty"},
                    {"paper_id": "X-PF", "cluster_id": "CLU-TEST", "status": "skipped_preFilter", "fetch_status": "skipped_preFilter"},
                ],
            )
            ids, _ = collect_promote_ok_ids(report_dir=None, report_file=report, cluster="CLU-TEST")
            self.assertEqual(ids, set())

    def test_does_not_modify_csv_or_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            csv_path = self._seed_csv(base, ["OK-1"])
            (base / "logs").mkdir()
            skip = base / "logs/promote_skip.jsonl"
            lic = base / "logs/license_excluded.jsonl"
            skip.write_text('{"reason":"fetch_error","url":"https://a"}\n', encoding="utf-8")
            lic.write_text('{"paper_id":"P","url":"https://b"}\n', encoding="utf-8")
            _write_report(
                base,
                [{"paper_id": "MISSING", "cluster_id": "CLU-TEST", "status": "ok", "fetch_status": "ok"}],
            )
            before = (_file_digest(csv_path), _file_digest(skip), _file_digest(lic))
            run_check(
                manifest=csv_path,
                report_dir=base / "manifests/incoming_reports",
                report_file=None,
                cluster="CLU-TEST",
                mode="strict",
            )
            after = (_file_digest(csv_path), _file_digest(skip), _file_digest(lic))
            self.assertEqual(before, after)

    def test_cli_strict_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self._seed_csv(base, [])
            _write_report(
                base,
                [{"paper_id": "UNREG", "cluster_id": "CLU-TEST", "status": "ok", "fetch_status": "ok"}],
            )
            env = {**dict(__import__("os").environ), "PYTHONPATH": str(SCRIPTS)}
            r = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "check_registered_papers.py"),
                    "--manifest",
                    str(base / "papers.csv"),
                    "--report-dir",
                    str(base / "manifests/incoming_reports"),
                    "--cluster",
                    "CLU-TEST",
                    "--mode",
                    "strict",
                ],
                cwd=base,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(r.returncode, 1)
            self.assertIn("UNREG", r.stdout)


if __name__ == "__main__":
    unittest.main()