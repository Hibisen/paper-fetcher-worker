import json
import tempfile
import time
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from incoming_common import (  # noqa: E402
    apply_global_excludes,
    list_queries_for_cluster,
    load_query_bank,
    normalize_text_nfkc,
    normalize_url_incoming,
    prefilter_url_candidate,
    query_fingerprint,
    record_query_use,
    select_next_query,
)


class NormalizeTests(unittest.TestCase):
    def test_nfkc_fullwidth(self):
        self.assertEqual(normalize_text_nfkc("ＡＢＣ"), "ABC")

    def test_url_strips_tracking_and_slash(self):
        a = normalize_url_incoming("https://www.example.com/path/?utm_source=x&id=1")
        b = normalize_url_incoming("http://example.com/path?id=1")
        self.assertEqual(a, b)


class QueryBankTests(unittest.TestCase):
    def test_load_bank_has_axes(self):
        bank = load_query_bank(ROOT / "config/query_bank.yaml")
        self.assertIn("A", bank["axes"])
        self.assertIn("global_exclude_terms", bank)

    def test_global_exclude_appended(self):
        bank = load_query_bank(ROOT / "config/query_bank.yaml")
        q = apply_global_excludes("環境 論文", bank)
        self.assertIn("-広告", q)

    def test_query_rotation_respects_cooldown(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "query_history.jsonl"
            bank = {
                "global_exclude_terms": [],
                "axes": {"A": {"templates": ["{topic} 単一クエリ"]}},
                "cluster_rotation": {
                    "X": {
                        "topic": "話題",
                        "axis_order": ["A"],
                        "enabled_axes": ["A"],
                        "query_cooldown_hours": 9999,
                    }
                },
            }
            first = select_next_query("X", bank, [], now=time.time(), history_path=hist)
            self.assertIsNotNone(first)
            record_query_use(first, history_path=hist)
            second = select_next_query("X", bank, None, now=time.time(), history_path=hist)
            self.assertIsNone(second)

    def test_fingerprint_stable_after_nfkc(self):
        fp1 = query_fingerprint("CLU-0001", "A", "環境 法令")
        fp2 = query_fingerprint("CLU-0001", "A", "環境　法令")
        self.assertEqual(fp1, fp2)


class PrefilterTests(unittest.TestCase):
    def test_prefilter_promoted_url(self):
        import csv

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            csv_path = base / "papers.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "url", "status"])
                w.writeheader()
                w.writerow({"paper_id": "P1", "url": "https://ex.com/a", "status": "fetched"})
            decision = prefilter_url_candidate(
                url="https://ex.com/a",
                papers_csv=csv_path,
            )
            self.assertFalse(decision.accept)
            self.assertEqual(decision.reason, "skipped_promoted")

    def test_prefilter_nc_license(self):
        import csv

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            csv_path = base / "papers.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "url", "status"])
                w.writeheader()
            decision = prefilter_url_candidate(
                url="https://ex.com/nc",
                papers_csv=csv_path,
                license_sources=[{"license": "CC BY-NC 4.0"}],
            )
            self.assertFalse(decision.accept)
            self.assertEqual(decision.reason, "license_nc")


class ListQueriesTests(unittest.TestCase):
    def test_clu0001_has_queries(self):
        rows = list_queries_for_cluster("CLU-0001", load_query_bank(ROOT / "config/query_bank.yaml"))
        axes = {r["axis"] for r in rows}
        self.assertTrue({"A", "B", "C", "D"} <= axes)


if __name__ == "__main__":
    unittest.main()