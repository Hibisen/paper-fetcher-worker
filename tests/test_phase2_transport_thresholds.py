import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from incoming_adapter import adapt_schema_result  # noqa: E402
from incoming_transport import (  # noqa: E402
    SEARCH_EMPTY_PAYLOADS,
    build_search_transport_map,
    build_transport_bundle,
    search_adapter_enabled,
)
from promote_incoming import DEFAULT_MIN_CHARS  # noqa: E402


class TransportBuildTests(unittest.TestCase):
    def test_offline_search_returns_empty_payloads(self):
        bundle = build_transport_bundle(live=False)
        self.assertFalse(bundle.live)
        self.assertIsNone(bundle.body_transport)
        for source, empty in SEARCH_EMPTY_PAYLOADS.items():
            out = bundle.search_transport_map[source]("https://example.test/q")
            self.assertEqual(out, empty)

    def test_live_missing_required_key_disables_single_adapter(self):
        env = {
            "INCOMING_LIVE_HTTP": "1",
            "INCOMING_REQUIRE_CINII_KEY": "1",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("CINII_API_KEY", None)
            self.assertFalse(search_adapter_enabled("cinii"))
            self.assertTrue(search_adapter_enabled("jstage"))
            m = build_search_transport_map(live=True)
            cinii_out = m["cinii"]("https://cir.nii.ac.jp/opensearch/all?q=x")
            self.assertEqual(cinii_out, SEARCH_EMPTY_PAYLOADS["cinii"])

    @mock.patch("incoming_transport.urllib_http_get")
    def test_live_jstage_uses_http_when_enabled(self, mock_get):
        from incoming_fetch_http import HttpResponse

        mock_get.return_value = HttpResponse(
            200,
            b'{"articles":[]}',
            headers={"content-type": "application/json"},
        )
        with mock.patch.dict(os.environ, {"INCOMING_LIVE_HTTP": "1"}, clear=False):
            m = build_search_transport_map(live=True)
            out = m["jstage"]("https://api.jstage.jst.go.jp/searchapi/do/search?q=a")
        self.assertIn("articles", out)
        mock_get.assert_called()


class MinCharsTests(unittest.TestCase):
    def test_default_min_chars_is_300(self):
        self.assertEqual(DEFAULT_MIN_CHARS, 300)

    def test_promote_cli_default_min_chars(self):
        r = subprocess.run(
            [sys.executable, str(SCRIPTS / "promote_incoming.py"), "--help"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0)
        self.assertIn("300", r.stdout)


class TextPathFallbackTests(unittest.TestCase):
    def test_unsafe_text_path_adapts_to_short_or_empty(self):
        row = {
            "paper_id": "P1",
            "cluster_id": "CLU-TEST",
            "fetch_status": "ok",
            "status": "ok",
            "url": "https://ex.example/p",
            "text_path": "papers/secret.txt",
        }
        entry = adapt_schema_result(row, Path("/tmp"))
        self.assertEqual(entry["status"], "short_or_empty")

    def test_missing_cache_file_short_or_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            rel = ".cache/extracted/BATCH/missing.txt"
            row = {
                "paper_id": "P2",
                "cluster_id": "CLU-TEST",
                "fetch_status": "ok",
                "status": "ok",
                "url": "https://ex.example/q",
                "text_path": rel,
            }
            entry = adapt_schema_result(row, base)
            self.assertEqual(entry["status"], "short_or_empty")


class FetchIncomingCliTests(unittest.TestCase):
    def test_cli_offline_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            csv_path = base / "papers.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "cluster_id", "url", "status", "title", "license"])
                w.writeheader()
            (base / "config").mkdir()
            (base / "config" / "query_bank.yaml").write_text(
                (ROOT / "config" / "query_bank.yaml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            env = {**dict(os.environ), "PYTHONPATH": str(SCRIPTS)}
            r = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "fetch_incoming.py"),
                    "--cluster",
                    "CLU-TEST",
                    "--papers-csv",
                    str(csv_path),
                    "--limit",
                    "2",
                    "--dry-run",
                ],
                cwd=base,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            summary = json.loads(r.stdout.strip().splitlines()[-1])
            self.assertFalse(summary["live_http"])


if __name__ == "__main__":
    unittest.main()