"""Offline tests for J-STAGE ERR_001 handling and keyword sanitization."""
import re
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from incoming_common import load_query_bank  # noqa: E402
from search_adapters.jstage import JstageSearchAdapter, parse_jstage_article_feed  # noqa: E402
from search_adapters.url_build import build_jstage_search_url, sanitize_jstage_keyword  # noqa: E402

ERR_001_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
  xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/" xml:lang="ja">
  <result>
    <status>ERR_001</status>
    <message>ERR_001</message>
  </result>
  <opensearch:totalResults/>
  <entry>
    <title/>
    <link/>
  </entry>
</feed>
"""

MIXED_ENTRIES_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
  xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/" xml:lang="ja">
  <result><status>0</status><message/></result>
  <opensearch:totalResults>2</opensearch:totalResults>
  <entry>
    <title/>
    <link/>
  </entry>
  <entry>
    <article_title><ja>沿岸環境の変遷</ja></article_title>
    <article_link><ja>https://www.jstage.jst.go.jp/article/foo/1/1/_article/-char/ja/</ja></article_link>
    <pubyear>2021</pubyear>
  </entry>
</feed>
"""

GOOD_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">
  <result><status>0</status></result>
  <opensearch:totalResults>1</opensearch:totalResults>
  <entry>
    <article_title><ja>廃棄物処理の現状</ja></article_title>
    <article_link><ja>https://www.jstage.jst.go.jp/article/foo/1/1/_article/-char/ja/</ja></article_link>
    <pubyear>2022</pubyear>
  </entry>
</feed>
"""

CLU_TEST_LIKE_QUERY = (
    "テストクラスタ 環境 学術 要旨 filetype:pdf -広告 -PR記事 -プレスリリース"
)
EXPECTED_KEYWORD = "テストクラスタ 環境 学術 要旨"


class JstageKeywordSanitizeTests(unittest.TestCase):
    def test_strips_filetype_and_minus_exclusions(self):
        self.assertEqual(sanitize_jstage_keyword(CLU_TEST_LIKE_QUERY), EXPECTED_KEYWORD)

    def test_build_url_uses_sanitized_keyword_only(self):
        url = build_jstage_search_url(CLU_TEST_LIKE_QUERY, count=10)
        qs = parse_qs(urlparse(url).query)
        self.assertEqual(qs.get("keyword", [""])[0], EXPECTED_KEYWORD)
        self.assertNotIn("filetype", qs.get("keyword", [""])[0])
        self.assertNotIn("-広告", url)

    def test_all_tokens_removed_yields_empty_keyword(self):
        self.assertEqual(sanitize_jstage_keyword("filetype:pdf -広告"), "")


class JstageParseFeedTests(unittest.TestCase):
    def test_err_001_returns_zero_hits(self):
        raw_hits, records = parse_jstage_article_feed(ERR_001_XML)
        self.assertEqual(raw_hits, 0)
        self.assertEqual(records, [])

    def test_mixed_entries_keeps_valid_only(self):
        raw_hits, records = parse_jstage_article_feed(MIXED_ENTRIES_XML)
        self.assertEqual(raw_hits, 2)
        self.assertEqual(len(records), 1)
        self.assertIn("沿岸", records[0]["title"])

    def test_good_xml_extracts_one(self):
        raw_hits, records = parse_jstage_article_feed(GOOD_XML)
        self.assertGreaterEqual(raw_hits, 1)
        self.assertEqual(len(records), 1)


class JstageAdapterOfflineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bank = load_query_bank(ROOT / "config/query_bank.yaml")

    def test_err_001_adapter_zero_candidates_and_metrics(self):
        urls: list[str] = []

        def transport(url: str) -> str:
            urls.append(url)
            return ERR_001_XML

        ada = JstageSearchAdapter(transport=transport, query_bank=self.bank)
        with self.assertLogs("search_adapters.jstage", level="WARNING") as logs:
            rows = ada.search(CLU_TEST_LIKE_QUERY, "CLU-TEST", limit=5, axis="D")
        self.assertEqual(rows, [])
        self.assertEqual(len(urls), 1)
        joined = "\n".join(logs.output)
        self.assertIn("ERR_001", joined)

    def test_empty_keyword_skips_http_and_returns_zero(self):
        calls: list[str] = []

        def transport(url: str) -> str:
            calls.append(url)
            return GOOD_XML

        ada = JstageSearchAdapter(transport=transport, query_bank=self.bank)
        rows = ada.search("filetype:pdf -広告 -PR記事", "CLU-TEST", limit=5)
        self.assertEqual(rows, [])
        self.assertEqual(calls, [])

    def test_good_fixture_still_returns_candidate(self):
        ada = JstageSearchAdapter(transport=lambda _u: GOOD_XML, query_bank=self.bank)
        rows = ada.search("廃棄物", "CLU-0001", limit=5)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].normalized_url)


if __name__ == "__main__":
    unittest.main()