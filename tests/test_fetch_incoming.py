import csv
import json
import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from incoming_fetch_http import DomainRateLimiter, HttpResponse, RetryHttpClient  # noqa: E402
from fetch_incoming import (  # noqa: E402
    MIN_BODY_CHARS,
    build_report,
    classify_extracted_text,
    fetch_and_extract_candidate,
    process_candidates,
    store_body_text,
    utc_batch_id,
)
from search_adapters.base import SearchCandidate  # noqa: E402


def _candidate(**overrides) -> SearchCandidate:
    base = dict(
        paper_id="CLU-TEST-P1",
        cluster_id="CLU-TEST",
        source="cinii",
        query_used="沿岸",
        title="テスト論文",
        year="2024",
        url="https://example.org/paper/1",
        normalized_url="https://example.org/paper/1",
        license_raw=None,
        license_field=None,
        noise_flag=False,
        noise_reason=None,
        axis="D",
        extra={},
    )
    base.update(overrides)
    return SearchCandidate(**base)


def _long_text(n: int) -> str:
    return ("環境に関する本文です。" * ((n // 10) + 1))[:n]


class RateLimitTests(unittest.TestCase):
    def test_min_interval_between_same_domain(self):
        sleeps: list[float] = []
        t = [100.0]

        def mono():
            return t[0]

        def sleep(sec: float):
            sleeps.append(sec)
            t[0] += sec

        rl = DomainRateLimiter(min_interval=1.0, sleep_fn=sleep, monotonic_fn=mono)
        rl.wait("https://example.org/a")
        t[0] += 0.2
        rl.wait("https://example.org/b")
        self.assertEqual(len(sleeps), 1)
        self.assertAlmostEqual(sleeps[0], 0.8, places=2)


class RetryHttpTests(unittest.TestCase):
    def test_retries_503_then_ok(self):
        calls = {"n": 0}

        def transport(url: str) -> HttpResponse:
            calls["n"] += 1
            if calls["n"] <= 2:
                return HttpResponse(503, b"", headers={}, url=url)
            return HttpResponse(200, b"ok", headers={"content-type": "text/html"}, url=url)

        slept: list[float] = []
        client = RetryHttpClient(transport, max_retries=2, sleep_fn=lambda s: slept.append(s))
        resp = client.fetch("https://example.org/x")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(calls["n"], 3)
        self.assertEqual(len(slept), 2)

    def test_404_no_retry(self):
        calls = {"n": 0}

        def transport(url: str) -> HttpResponse:
            calls["n"] += 1
            return HttpResponse(404, b"", url=url)

        client = RetryHttpClient(transport, sleep_fn=lambda _s: None)
        resp = client.fetch("https://example.org/missing")
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(calls["n"], 1)

    def test_connection_error_immediate(self):
        def transport(url: str) -> HttpResponse:
            raise OSError("dns_failed")

        client = RetryHttpClient(transport, sleep_fn=lambda _s: None)
        resp = client.fetch("https://example.org/x")
        self.assertEqual(resp.status_code, 0)
        self.assertEqual(resp.error, "OSError")


class ClassifyExtractTests(unittest.TestCase):
    def test_ok_at_threshold(self):
        text = _long_text(MIN_BODY_CHARS)
        status, _, _ = classify_extracted_text(text)
        self.assertEqual(status, "ok")

    def test_short_or_empty_below_threshold(self):
        status, _, _ = classify_extracted_text(_long_text(299))
        self.assertEqual(status, "short_or_empty")

    def test_license_nc_in_metadata(self):
        status, raw, field = classify_extracted_text(
            _long_text(400),
            metadata={"license": "CC BY-NC 4.0"},
        )
        self.assertEqual(status, "license_nc")
        self.assertIn("NC", raw or "")
        self.assertEqual(field, "license")


class FetchExtractTests(unittest.TestCase):
    def test_html_ok(self):
        body = _long_text(350)
        html = f"<html><body><article><p>{body}</p></article></body></html>".encode()

        def transport(url: str) -> HttpResponse:
            return HttpResponse(200, html, headers={"Content-Type": "text/html"}, url=url)

        http = RetryHttpClient(transport, sleep_fn=lambda _s: None)
        rec = fetch_and_extract_candidate(
            _candidate(),
            http,
            batch_id="20260101T000000Z",
            fetched_at="2026-01-01T00:00:00+00:00",
            html_extractor=lambda _b: body,
        )
        self.assertEqual(rec["fetch_status"], "ok")
        self.assertIsNotNone(rec["text_sha256"])
        self.assertEqual(len(rec["body_text"]), len(body))

    def test_short_extract(self):
        def transport(url: str) -> HttpResponse:
            return HttpResponse(200, b"<html></html>", headers={"content-type": "text/html"}, url=url)

        http = RetryHttpClient(transport, sleep_fn=lambda _s: None)
        rec = fetch_and_extract_candidate(
            _candidate(),
            http,
            batch_id="batch1",
            fetched_at="2026-01-01T00:00:00+00:00",
            html_extractor=lambda _b: "短い",
        )
        self.assertEqual(rec["fetch_status"], "short_or_empty")

    def test_fetch_error_404(self):
        def transport(url: str) -> HttpResponse:
            return HttpResponse(404, b"", url=url)

        http = RetryHttpClient(transport, sleep_fn=lambda _s: None)
        rec = fetch_and_extract_candidate(
            _candidate(),
            http,
            batch_id="batch1",
            fetched_at="2026-01-01T00:00:00+00:00",
        )
        self.assertEqual(rec["fetch_status"], "fetch_error")
        self.assertIn("404", rec["error"])

    def test_large_body_uses_text_path(self):
        body = _long_text(5100)
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "cache"

            def transport(url: str) -> HttpResponse:
                return HttpResponse(200, b"%PDF", headers={"content-type": "application/pdf"}, url=url)

            http = RetryHttpClient(transport, sleep_fn=lambda _s: None)
            rec = fetch_and_extract_candidate(
                _candidate(),
                http,
                batch_id="20260101T120000Z",
                fetched_at="2026-01-01T12:00:00+00:00",
                pdf_extractor=lambda _b: body,
                cache_root=cache,
            )
            self.assertEqual(rec["fetch_status"], "ok")
            self.assertIsNone(rec["body_text"])
            self.assertTrue(rec["text_path"])
            path = cache / "20260101T120000Z" / "CLU-TEST-P1.txt"
            self.assertTrue(path.is_file())
            self.assertEqual(len(path.read_text(encoding="utf-8")), len(body))

    def test_nc_after_extract(self):
        body = _long_text(400) + " CC BY-NC 4.0 International"

        def transport(url: str) -> HttpResponse:
            return HttpResponse(200, b"html", headers={"content-type": "text/html"}, url=url)

        http = RetryHttpClient(transport, sleep_fn=lambda _s: None)
        rec = fetch_and_extract_candidate(
            _candidate(),
            http,
            batch_id="batch1",
            fetched_at="2026-01-01T00:00:00+00:00",
            html_extractor=lambda _b: body,
        )
        self.assertEqual(rec["fetch_status"], "license_nc")


class PrefilterSkipTests(unittest.TestCase):
    def test_noise_skipped_without_http(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "papers.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "url", "status"])
                w.writeheader()
            c = _candidate(noise_flag=True, noise_reason="global_exclude:広告")
            report = process_candidates(
                [c],
                papers_csv=csv_path,
                http=None,
                batch_id="20260101T000001Z",
                dry_run=True,
            )
            self.assertEqual(report["results"][0]["fetch_status"], "skipped_preFilter")

    def test_prefilter_promoted_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "papers.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "url", "status"])
                w.writeheader()
                w.writerow(
                    {"paper_id": "POLD", "url": "https://example.org/paper/1", "status": "fetched"}
                )
            report = process_candidates(
                [_candidate()],
                papers_csv=csv_path,
                http=None,
                batch_id="20260101T000002Z",
                dry_run=True,
            )
            self.assertEqual(report["results"][0]["fetch_status"], "skipped_preFilter")


class ReportSchemaTests(unittest.TestCase):
    REQUIRED_TOP = {
        "schema_version",
        "batch_id",
        "created_at",
        "cluster_id",
        "query_used",
        "count",
        "results",
    }
    REQUIRED_RESULT = {
        "paper_id",
        "cluster_id",
        "source",
        "url",
        "normalized_url",
        "fetch_status",
        "status",
        "fetched_at",
        "text_sha256",
        "body_text",
        "text_path",
        "license_raw",
        "license_field",
        "error",
    }

    def test_written_report_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            csv_path = base / "papers.csv"
            reports = base / "manifests/incoming_reports"
            reports.mkdir(parents=True)
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "url", "status"])
                w.writeheader()

            cases = [
                _candidate(paper_id="OK-1", url="https://ok.example/a"),
                _candidate(
                    paper_id="NC-1",
                    url="https://nc.example/b",
                    license_raw="CC BY-NC 4.0",
                    license_field="license",
                ),
                _candidate(paper_id="SHORT-1", url="https://short.example/c"),
                _candidate(paper_id="ERR-1", url="https://err.example/d"),
                _candidate(
                    paper_id="SKIP-1",
                    noise_flag=True,
                    noise_reason="axis_d_exclude:祝賀",
                ),
            ]

            def transport(url: str) -> HttpResponse:
                if "ok.example" in url:
                    body = _long_text(400)
                    return HttpResponse(200, body.encode(), headers={"content-type": "text/plain"}, url=url)
                if "short.example" in url:
                    return HttpResponse(200, b"x", headers={"content-type": "text/html"}, url=url)
                return HttpResponse(404, b"", url=url)

            import fetch_incoming as fi

            orig_reports = fi.REPORTS_DIR
            orig_cache = fi.CACHE_EXTRACT_DIR
            fi.REPORTS_DIR = reports
            fi.CACHE_EXTRACT_DIR = base / ".cache/extracted"
            try:
                batch_id = utc_batch_id()
                http = RetryHttpClient(transport, sleep_fn=lambda _s: None)
                report = process_candidates(
                    cases,
                    papers_csv=csv_path,
                    http=http,
                    batch_id=batch_id,
                    dry_run=False,
                    html_extractor=lambda b: b.decode("utf-8", errors="replace"),
                    cache_root=fi.CACHE_EXTRACT_DIR,
                )
            finally:
                fi.REPORTS_DIR = orig_reports
                fi.CACHE_EXTRACT_DIR = orig_cache

            out = reports / f"{batch_id}.json"
            self.assertTrue(out.is_file())
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], "1.0")
            self.assertTrue(self.REQUIRED_TOP <= set(data.keys()))
            statuses = {r["paper_id"]: r["fetch_status"] for r in data["results"]}
            self.assertEqual(statuses["OK-1"], "ok")
            self.assertEqual(statuses["NC-1"], "license_nc")
            self.assertEqual(statuses["SHORT-1"], "short_or_empty")
            self.assertEqual(statuses["ERR-1"], "fetch_error")
            self.assertEqual(statuses["SKIP-1"], "skipped_preFilter")
            for row in data["results"]:
                self.assertTrue(self.REQUIRED_RESULT <= set(row.keys()))

    def test_build_report_sample(self):
        report = build_report(
            batch_id="20260101T000000Z",
            cluster_id="CLU-TEST",
            query_used="q",
            results=[{"paper_id": "X", "fetch_status": "ok"}],
            created_at="2026-01-01T00:00:00+00:00",
        )
        self.assertEqual(report["schema_version"], "1.0")


class StoreBodyTextTests(unittest.TestCase):
    def test_sha_matches(self):
        text = "hello"
        inline, path, sha = store_body_text(text, batch_id="b", paper_id="p")
        self.assertEqual(inline, text)
        self.assertIsNone(path)
        self.assertEqual(len(sha), 64)


if __name__ == "__main__":
    unittest.main()