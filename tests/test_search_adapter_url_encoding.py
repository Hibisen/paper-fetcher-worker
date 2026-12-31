"""Offline tests for search adapter URL encoding (no HTTP)."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from incoming_common import load_query_bank  # noqa: E402
from search_adapters import CiniiSearchAdapter, IrdbOaiSearchAdapter, JstageSearchAdapter  # noqa: E402

CONTROL_ASCII = re.compile(r"[\x00-\x1f\x7f]")

CINII_FIXTURE = json.dumps(
    {
        "items": [
            {
                "title": "環境政策の評価",
                "url": "https://cir.nii.ac.jp/crid/1",
                "paper_id": "FIX-1",
            }
        ]
    }
)

JSTAGE_FIXTURE = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">
  <opensearch:totalResults>1</opensearch:totalResults>
  <entry>
    <article_title><ja>環境・エネルギー</ja></article_title>
    <article_link><ja>https://www.jstage.jst.go.jp/article/x/1/1/_article/-char/ja/</ja></article_link>
    <pubyear>2020</pubyear>
  </entry>
</feed>
"""

OAI_FIXTURE = """<?xml version="1.0" encoding="UTF-8"?>
<ListRecords>
  <record>
    <header><identifier>oai:irdb:9</identifier></header>
    <metadata>
      <dc:title xmlns:dc="http://purl.org/dc/elements/1.1/">環境法研究</dc:title>
      <dc:identifier xmlns:dc="http://purl.org/dc/elements/1.1/">https://irdb.nii.ac.jp/0101/9</dc:identifier>
    </metadata>
  </record>
</ListRecords>
"""

# Mirrors CLU-TEST live query (spaces + Japanese + symbols); no embedded \\n in YAML.
CLU_TEST_LIKE_QUERY = "テストクラスタ 環境 学術 要旨 filetype:pdf -広告 -PR記事 -プレスリリース"


def _assert_safe_request_url(url: str) -> None:
    self_msg = f"unsafe URL: {url!r}"
    assert " " not in url, self_msg
    assert not CONTROL_ASCII.search(url), self_msg
    assert url.startswith("https://"), self_msg
    from urllib.parse import urlparse

    assert urlparse(url).netloc, self_msg


class SearchAdapterUrlEncodingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bank = load_query_bank(ROOT / "config/query_bank.yaml")

    def _query_with_controls(self, base: str) -> str:
        return f"{base}\r\n\t連続"

    def test_cinii_url_encodes_control_chars_and_returns_results(self):
        captured: list[str] = []

        def transport(url: str) -> str:
            captured.append(url)
            _assert_safe_request_url(url)
            return CINII_FIXTURE

        query = self._query_with_controls(CLU_TEST_LIKE_QUERY)
        ada = CiniiSearchAdapter(transport=transport, query_bank=self.bank)
        rows = ada.search(query, "CLU-TEST", limit=5, axis="D")
        self.assertEqual(len(captured), 1)
        _assert_safe_request_url(captured[0])
        self.assertGreater(len(rows), 0)
        self.assertIn("q=", captured[0])
        self.assertIn("cir.nii.ac.jp", captured[0])

    def test_jstage_url_encodes_control_chars_and_returns_results(self):
        captured: list[str] = []

        def transport(url: str) -> str:
            captured.append(url)
            _assert_safe_request_url(url)
            return JSTAGE_FIXTURE

        query = self._query_with_controls("廃棄物 処理\t全角：記号")
        ada = JstageSearchAdapter(transport=transport, query_bank=self.bank)
        rows = ada.search(query, "CLU-0001", limit=5)
        self.assertEqual(len(captured), 1)
        self.assertIn("service=3", captured[0])
        self.assertIn("searchapi/do?", captured[0])
        self.assertNotIn("/do/search", captured[0])
        self.assertNotIn("format=json", captured[0])
        self.assertGreater(len(rows), 0)

    def test_irdb_oai_url_encodes_control_chars_and_returns_results(self):
        captured: list[str] = []

        def transport(url: str) -> str:
            captured.append(url)
            _assert_safe_request_url(url)
            return OAI_FIXTURE

        query = self._query_with_controls("環境\n学術")
        ada = IrdbOaiSearchAdapter(transport=transport, query_bank=self.bank)
        rows = ada.search(query, "CLU-TEST", limit=5, axis="D")
        self.assertGreater(len(captured), 0)
        for u in captured:
            _assert_safe_request_url(u)
        self.assertGreater(len(rows), 0)
        first = captured[0]
        self.assertNotIn("CLU-TEST", first)
        self.assertNotIn("query=", first)
        self.assertIn("metadataPrefix=jpcoar_2.0", first)
        self.assertIn("set=irdb", first)

    def test_clu_test_like_query_all_adapters_offline(self):
        """Regression for Actions Run #23 (spaces in query, count was 0 due to URL error)."""
        queries_seen: list[str] = []

        def wrap(fixture: str):
            def transport(url: str) -> str:
                queries_seen.append(url)
                _assert_safe_request_url(url)
                return fixture

            return transport

        for cls, fixture in (
            (CiniiSearchAdapter, CINII_FIXTURE),
            (JstageSearchAdapter, JSTAGE_FIXTURE),
            (IrdbOaiSearchAdapter, OAI_FIXTURE),
        ):
            queries_seen.clear()
            ada = cls(transport=wrap(fixture), query_bank=self.bank)
            rows = ada.search(CLU_TEST_LIKE_QUERY, "CLU-TEST", limit=3, axis="D")
            self.assertGreater(len(rows), 0, cls.__name__)
            self.assertEqual(len(queries_seen), 1)


if __name__ == "__main__":
    unittest.main()