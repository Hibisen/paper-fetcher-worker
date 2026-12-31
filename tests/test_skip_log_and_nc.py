import csv
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from license_nc import detect_nc_license  # noqa: E402
from url_filter import (  # noqa: E402
    DEFAULT_LICENSE_EXCLUDED_LOG,
    append_license_excluded,
    append_skip_log,
    filter_items_by_url,
    load_cache,
)
from promote_incoming import record_permanent_skip  # noqa: E402


class FetchErrorSkipLogTests(unittest.TestCase):
    def test_csv_row_exists_still_logs_fetch_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            csv_path = base / "papers.csv"
            skip_path = base / "logs/promote_skip.jsonl"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(
                    f,
                    fieldnames=["paper_id", "cluster_id", "url", "status", "title"],
                )
                w.writeheader()
                w.writerow(
                    {
                        "paper_id": "JP-ENV-0005",
                        "cluster_id": "CLU-0001",
                        "url": "https://ex.test/fe",
                        "status": "quarantined:fetch_error",
                        "title": "t",
                    }
                )
            record_permanent_skip(
                reason="fetch_error",
                url="https://ex.test/fe",
                dry_run=False,
                paper_id="JP-ENV-0005",
                cluster_id="CLU-0001",
                log_path=skip_path,
            )
            self.assertEqual(len(skip_path.read_text().strip().splitlines()), 1)
            rec = json.loads(skip_path.read_text().strip())
            self.assertEqual(rec["reason"], "fetch_error")
            self.assertEqual(rec["paper_id"], "JP-ENV-0005")
            record_permanent_skip(
                reason="fetch_error",
                url="https://ex.test/fe",
                dry_run=False,
                paper_id="JP-ENV-0005",
                cluster_id="CLU-0001",
                log_path=skip_path,
            )
            self.assertEqual(len(skip_path.read_text().strip().splitlines()), 1)


class SkippedPromotedStabilityTests(unittest.TestCase):
    def test_second_run_skipped_promoted_not_cooldown_no_jsonl_growth(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            csv_path = base / "papers.csv"
            skip_path = base / "logs/promote_skip.jsonl"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "url", "status"])
                w.writeheader()
                for i in range(4):
                    w.writerow(
                        {
                            "paper_id": f"JP-ENV-000{i+1}",
                            "url": f"https://ex.com/p{i}",
                            "status": "fetched",
                        }
                    )
            cache = load_cache(csv_path, skip_path)
            items = [
                {"paper_id": f"JP-ENV-000{i+1}", "url": f"https://ex.com/p{i}"}
                for i in range(4)
            ]
            _, stats1 = filter_items_by_url(items, cache)
            _, stats2 = filter_items_by_url(items, load_cache(csv_path, skip_path))
            self.assertEqual(stats1["skipped_promoted"], 4)
            self.assertEqual(stats2["skipped_promoted"], 4)
            self.assertEqual(stats2["skipped_cooldown"], 0)
            self.assertFalse(skip_path.exists())


class NcLicenseTests(unittest.TestCase):
    def test_detect_nc_variants(self):
        hit, field = detect_nc_license({"license": "CC BY-NC 4.0"})
        self.assertEqual(hit, "CC BY-NC")
        self.assertEqual(field, "license")
        self.assertIsNone(detect_nc_license({"license": "CC BY 4.0"})[0])
        self.assertIsNone(detect_nc_license({"license": "CC BY-SA 4.0"})[0])
        self.assertIsNone(detect_nc_license({"license": "CC0 1.0"})[0])
        self.assertIsNotNone(detect_nc_license({"rights": "NonCommercial use"})[0])
        self.assertIsNotNone(detect_nc_license({"notes": "非営利利用のみ"})[0])

    def test_nc_excluded_not_promoted_second_run_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            csv_path = base / "papers.csv"
            lic_path = base / DEFAULT_LICENSE_EXCLUDED_LOG
            incoming = base / "papers/incoming/CLU-T/NC-0001.json"
            incoming.parent.mkdir(parents=True)
            incoming.write_text(
                json.dumps(
                    {
                        "paper_id": "NC-0001",
                        "cluster_id": "CLU-T",
                        "source_url": "https://ex.com/nc",
                        "license": "CC BY-NC 4.0",
                        "text": "環境研究の本文。" * 80,
                    }
                ),
                encoding="utf-8",
            )
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "cluster_id", "url", "status", "title"])
                w.writeheader()
                w.writerow(
                    {
                        "paper_id": "NC-0001",
                        "cluster_id": "CLU-T",
                        "url": "https://ex.com/nc",
                        "status": "pending",
                        "title": "NC paper",
                    }
                )
            report = {
                "results": [
                    {"paper_id": "NC-0001", "cluster_id": "CLU-T", "status": "ok"},
                ]
            }
            report_path = base / "batch.json"
            report_path.write_text(json.dumps(report), encoding="utf-8")

            env = {**dict(__import__("os").environ), "PYTHONPATH": str(SCRIPTS)}
            for _ in range(2):
                r = subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS / "promote_incoming.py"),
                        str(report_path),
                        "--manifest",
                        str(csv_path),
                    ],
                    cwd=base,
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)

            self.assertFalse((base / "papers/CLU-T/NC-0001.json").exists())
            rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
            self.assertEqual(rows[0]["status"], "pending")
            self.assertEqual(len(lic_path.read_text().strip().splitlines()), 1)
            cache = load_cache(csv_path, None, lic_path)
            items = [{"paper_id": "NC-0001", "url": "https://ex.com/nc"}]
            _, stats = filter_items_by_url(items, cache)
            self.assertEqual(stats["skipped_license_nc"], 1)
            self.assertEqual(stats["accepted"], 0)


class PromoteSimulationTests(unittest.TestCase):
    def test_promote_short_empty_and_adopt_one_no_commit_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cluster = "CLU-SIM"
            csv_path = base / "papers.csv"
            (base / "papers/incoming" / cluster).mkdir(parents=True)
            (base / "papers" / cluster).mkdir(parents=True)
            good = base / "papers/incoming" / cluster / "GOOD-0001.json"
            short = base / "papers/incoming" / cluster / "SHORT-0001.json"
            good.write_text(
                json.dumps(
                    {
                        "paper_id": "GOOD-0001",
                        "cluster_id": cluster,
                        "source_url": "https://ex.com/good",
                        "license": "CC BY 4.0",
                        "text": "環境研究の本文サンプル。" * 40,
                    }
                ),
                encoding="utf-8",
            )
            short.write_text(
                json.dumps(
                    {
                        "paper_id": "SHORT-0001",
                        "cluster_id": cluster,
                        "source_url": "https://ex.com/short",
                        "text": "tiny",
                    }
                ),
                encoding="utf-8",
            )
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "cluster_id", "url", "status", "license"])
                w.writeheader()
                w.writerow(
                    {
                        "paper_id": "GOOD-0001",
                        "cluster_id": cluster,
                        "url": "https://ex.com/good",
                        "status": "pending",
                        "license": "CC BY",
                    }
                )
                w.writerow(
                    {
                        "paper_id": "SHORT-0001",
                        "cluster_id": cluster,
                        "url": "https://ex.com/short",
                        "status": "pending",
                        "license": "",
                    }
                )
            report_path = base / "sim.json"
            report_path.write_text(
                json.dumps(
                    {
                        "results": [
                            {"paper_id": "GOOD-0001", "cluster_id": cluster, "status": "ok"},
                            {"paper_id": "SHORT-0001", "cluster_id": cluster, "status": "ok"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            env = {**dict(__import__("os").environ), "PYTHONPATH": str(SCRIPTS)}
            r = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "promote_incoming.py"),
                    str(report_path),
                    "--manifest",
                    str(csv_path),
                ],
                cwd=base,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertTrue((base / "papers" / cluster / "GOOD-0001.json").exists())
            self.assertFalse((base / "papers" / cluster / "SHORT-0001.json").exists())
            skip_lines = (base / "logs/promote_skip.jsonl").read_text().strip().splitlines()
            reasons = {json.loads(x)["reason"] for x in skip_lines}
            self.assertIn("short_or_empty", reasons)


if __name__ == "__main__":
    unittest.main()