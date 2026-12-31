import csv
import json
import tempfile
import time
import unittest
from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from url_filter import (  # noqa: E402
    append_skip_log,
    filter_digest_items_by_url,
    filter_items_by_url,
    load_cache,
    normalize_url,
    pick_url,
    url_key,
)
from build_digest import extract_citation_ids, select_papers_for_digest, validate_citations  # noqa: E402


class UrlNormalizeTests(unittest.TestCase):
    def test_normalize_strips_tracking(self):
        a = "https://www.example.com/path?utm_source=x&id=1"
        b = "http://example.com/path?id=1"
        self.assertEqual(normalize_url(a), normalize_url(b))

    def test_url_key_stable(self):
        self.assertEqual(url_key("https://example.com/a"), url_key("http://www.example.com/a/"))


class PickUrlTests(unittest.TestCase):
    def test_fallback_order(self):
        row = {"link": "https://l.test", "pdf_url": "https://p.test", "source_url": "https://s.test"}
        self.assertEqual(pick_url(row), "https://s.test")
        self.assertEqual(pick_url({"pdf_url": "https://p.test"}), "https://p.test")


class CacheFilterTests(unittest.TestCase):
    def test_skips_promoted_and_permanent(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            csv_path = base / "papers.csv"
            skip_path = base / "logs/promote_skip.jsonl"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "url", "status"])
                w.writeheader()
                w.writerow({"paper_id": "JP-ENV-0001", "url": "https://ex.com/a", "status": "fetched"})
            append_skip_log(
                url="https://ex.com/b",
                reason="short_or_empty",
                dry_run=False,
                log_path=skip_path,
            )
            now = time.time()
            cache = load_cache(csv_path, skip_path, now=now)
            items = [
                {"paper_id": "JP-ENV-0001", "url": "https://www.ex.com/a/?utm_source=news"},
                {"paper_id": "JP-ENV-0002", "url": "https://ex.com/b"},
                {"paper_id": "JP-ENV-0003", "url": ""},
            ]
            accepted, stats = filter_items_by_url(items, cache, now=now)
            self.assertEqual(stats["skipped_promoted"], 1)
            self.assertEqual(stats["skipped_permanent"], 1)
            self.assertEqual(len(accepted), 1)
            self.assertEqual(accepted[0]["paper_id"], "JP-ENV-0003")


class DigestTests(unittest.TestCase):
    def test_digest_keeps_promoted_csv_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cluster = "JP-ENV"
            (base / "papers" / cluster).mkdir(parents=True)
            (base / "papers" / cluster / "JP-ENV-0001.json").write_text(
                json.dumps({"paper_id": "JP-ENV-0001", "text": "hello"}),
                encoding="utf-8",
            )
            csv_path = base / "papers.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "cluster_id", "url", "status"])
                w.writeheader()
                w.writerow(
                    {
                        "paper_id": "JP-ENV-0001",
                        "cluster_id": cluster,
                        "url": "https://ex.com/1",
                        "status": "fetched",
                    }
                )
            cache = load_cache(csv_path, None)
            items = [{"paper_id": "JP-ENV-0001", "url": "https://ex.com/1"}]
            accepted, stats = filter_digest_items_by_url(items, cache, now=time.time())
            self.assertEqual(len(accepted), 1)
            self.assertEqual(stats["accepted"], 1)

    def test_select_only_existing_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cluster = "JP-ENV"
            (base / "papers" / cluster).mkdir(parents=True)
            (base / "papers" / cluster / "JP-ENV-0001.json").write_text(
                json.dumps({"paper_id": "JP-ENV-0001", "text": "hello"}),
                encoding="utf-8",
            )
            csv_path = base / "papers.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "cluster_id", "url", "status"])
                w.writeheader()
                w.writerow(
                    {
                        "paper_id": "JP-ENV-0001",
                        "cluster_id": cluster,
                        "url": "https://ex.com/1",
                        "status": "fetched",
                    }
                )
                w.writerow(
                    {
                        "paper_id": "JP-ENV-0005",
                        "cluster_id": cluster,
                        "url": "https://ex.com/missing",
                        "status": "pending",
                    }
                )
            cache = load_cache(csv_path, None)
            papers, stats = select_papers_for_digest(cluster, csv_path, base / "papers", cache, time.time())
            self.assertEqual(stats["excluded_no_json"], 1)
            self.assertEqual(len(papers), 1)
            self.assertEqual(papers[0]["paper_id"], "JP-ENV-0001")

    def test_validate_rejects_unknown_citation(self):
        allowed = {"JP-ENV-0001"}
        md = "## Body\n\n### [JP-ENV-0001]\n\nSee also [JP-ENV-0009].\n"
        bad = validate_citations(md, allowed)
        self.assertEqual(bad, ["JP-ENV-0009"])
        cited = extract_citation_ids(md)
        self.assertIn("JP-ENV-0001", cited)


if __name__ == "__main__":
    unittest.main()