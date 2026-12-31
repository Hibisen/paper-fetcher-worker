import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from search_adapters import (  # noqa: E402
    CiniiSearchAdapter,
    IrdbOaiSearchAdapter,
    JstageSearchAdapter,
    build_candidate,
    filter_prefiltered,
    get_adapter,
    search_all_sources,
)
from search_adapters.base import noise_match  # noqa: E402
from incoming_common import load_query_bank  # noqa: E402
from url_filter import append_license_excluded, append_skip_log  # noqa: E402


CINII_JSON = json.dumps(
    {
        "items": [
            {
                "title": "沿岸環境の変遷",
                "link": "https://cir.nii.ac.jp/crid/1234567890?q=%E7%92%B0%E5%A2%83",
                "issued": "2023",
                "paper_id": "CRID-ABC",
                "license": "http://creativecommons.org/licenses/by/4.0/",
            },
            {
                "title": "企業PR記事 環境",
                "url": "http://example.com/pr",
                "year": "2024",
            },
        ]
    }
)

JSTAGE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
  xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/" xml:lang="ja">
  <opensearch:totalResults>1</opensearch:totalResults>
  <entry>
    <article_title>
      <ja>廃棄物処理の現状</ja>
    </article_title>
    <article_link>
      <ja>https://www.jstage.jst.go.jp/article/foo/1/1/_article/-char/ja/</ja>
    </article_link>
    <pubyear>2022</pubyear>
    <doi>10.1234/example</doi>
  </entry>
</feed>
"""

OAI_PAGE1 = """<?xml version="1.0" encoding="UTF-8"?>
<ListRecords>
  <record>
    <header><identifier>oai:irdb:1</identifier></header>
    <metadata>
      <dc:title xmlns:dc="http://purl.org/dc/elements/1.1/">博士論文における環境評価</dc:title>
      <dc:date xmlns:dc="http://purl.org/dc/elements/1.1/">2021-03-01</dc:date>
      <dc:identifier xmlns:dc="http://purl.org/dc/elements/1.1/">https://irdb.nii.ac.jp/0101/1</dc:identifier>
      <dc:rights xmlns:dc="http://purl.org/dc/elements/1.1/">CC BY</dc:rights>
    </metadata>
  </record>
  <resumptionToken>token-page2</resumptionToken>
</ListRecords>
"""

OAI_PAGE2 = """<?xml version="1.0"?>
<ListRecords xmlns="http://www.openarchives.org/OAI/2.0/">
  <record>
    <header><identifier>oai:irdb:2</identifier></header>
    <metadata>
      <dc:title xmlns:dc="http://purl.org/dc/elements/1.1/">祝賀記念講演集</dc:title>
      <dc:identifier xmlns:dc="http://purl.org/dc/elements/1.1/">https://irdb.nii.ac.jp/0101/2</dc:identifier>
    </metadata>
  </record>
</ListRecords>
"""


def _keys(c):
    return set(c.to_dict().keys())


class AdapterParseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bank = load_query_bank(ROOT / "config/query_bank.yaml")

    def test_cinii_parse(self):
        urls: list[str] = []

        def transport(url):
            urls.append(url)
            return CINII_JSON

        ada = CiniiSearchAdapter(transport=transport, query_bank=self.bank)
        rows = ada.search("沿岸", "CLU-TEST", limit=10, axis="D")
        self.assertEqual(len(rows), 2)
        self.assertTrue(urls[0].startswith("https://cir.nii.ac.jp/"))
        good = rows[0]
        expected_keys = {
            "paper_id",
            "cluster_id",
            "source",
            "query_used",
            "title",
            "year",
            "url",
            "normalized_url",
            "license_raw",
            "license_field",
            "noise_flag",
            "noise_reason",
            "axis",
            "extra",
        }
        self.assertEqual(_keys(good), expected_keys)
        self.assertEqual(good.cluster_id, "CLU-TEST")
        self.assertEqual(good.source, "cinii")
        self.assertEqual(good.paper_id, "CRID-ABC")
        self.assertFalse(good.noise_flag)
        pr = next(r for r in rows if "PR記事" in r.title)
        self.assertTrue(pr.noise_flag)
        self.assertIn("global_exclude", pr.noise_reason or "")

    def test_jstage_parse(self):
        ada = JstageSearchAdapter(
            transport=lambda _u: JSTAGE_XML,
            query_bank=self.bank,
        )
        rows = ada.search("廃棄物", "CLU-0001", limit=5)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].year, "2022")
        self.assertIn("jstage.jst.go.jp", rows[0].normalized_url)

    def test_irdb_resumption_token(self):
        calls: list[str] = []

        def transport(url):
            calls.append(url)
            if "resumptionToken" in url:
                return OAI_PAGE2
            return OAI_PAGE1

        ada = IrdbOaiSearchAdapter(transport=transport, query_bank=self.bank)
        rows = ada.search("環境", "CLU-0001", limit=5, axis="D")
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(calls), 2)
        self.assertIn("resumptionToken=token-page2", calls[1])
        noisy = next(r for r in rows if r.title.startswith("祝賀"))
        self.assertTrue(noisy.noise_flag)
        self.assertIn("axis_d_exclude", noisy.noise_reason or "")


class AdapterFallbackTests(unittest.TestCase):
    def test_malformed_json_returns_empty_via_safe_search(self):
        ada = CiniiSearchAdapter(transport=lambda _u: "{not json", query_bank=load_query_bank(ROOT / "config/query_bank.yaml"))
        rows = ada.safe_search("q", "CLU-TEST", limit=3)
        self.assertEqual(rows, [])

    def test_bad_xml_safe_search(self):
        ada = IrdbOaiSearchAdapter(transport=lambda _u: "<broken", query_bank=load_query_bank(ROOT / "config/query_bank.yaml"))
        self.assertEqual(ada.safe_search("q", "CLU-TEST"), [])

    def test_empty_items(self):
        empty_feed = (
            '<?xml version="1.0"?><feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
            "<opensearch:totalResults>0</opensearch:totalResults></feed>"
        )
        ada = JstageSearchAdapter(transport=lambda _u: empty_feed, query_bank=load_query_bank(ROOT / "config/query_bank.yaml"))
        self.assertEqual(ada.search("q", "CLU-TEST"), [])

    def test_partial_failure_search_all(self):
        def cinii(_u):
            raise TimeoutError("network")

        def jstage(_u):
            return JSTAGE_XML

        rows = search_all_sources(
            "q",
            "CLU-TEST",
            limit=5,
            transport_map={"cinii": cinii, "jstage": jstage, "irdb_oai": lambda _u: "<x/>"},
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].source, "jstage")

    def test_get_adapter_unknown(self):
        with self.assertRaises(KeyError):
            get_adapter("unknown")


class PrefilterIntegrationTests(unittest.TestCase):
    def test_filter_promoted_nc_and_permanent_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            csv_path = base / "papers.csv"
            skip_path = base / "logs/promote_skip.jsonl"
            lic_path = base / "logs/license_excluded.jsonl"
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["paper_id", "url", "status"])
                w.writeheader()
                w.writerow(
                    {
                        "paper_id": "JP-PROMO-1",
                        "url": "https://promoted.example/paper",
                        "status": "fetched",
                    }
                )
            append_skip_log(
                reason="short_or_empty",
                log_path=skip_path,
                url="https://perm.example/skip",
                extra={"paper_id": "JP-SKIP-1"},
            )
            append_license_excluded(
                paper_id="JP-NC-1",
                url="https://nc.example/paper",
                license_match="CC BY-NC 4.0",
                log_path=lic_path,
            )

            bank = load_query_bank(ROOT / "config/query_bank.yaml")
            candidates = [
                build_candidate(
                    cluster_id="CLU-TEST",
                    source="cinii",
                    query_used="q",
                    title="昇格済み",
                    url="https://promoted.example/paper",
                    bank=bank,
                ),
                build_candidate(
                    cluster_id="CLU-TEST",
                    source="cinii",
                    query_used="q",
                    title="永久スキップ",
                    url="https://perm.example/skip",
                    external_id="JP-SKIP-1",
                    bank=bank,
                ),
                build_candidate(
                    cluster_id="CLU-TEST",
                    source="cinii",
                    query_used="q",
                    title="NC論文",
                    url="https://nc.example/paper",
                    external_id="JP-NC-1",
                    license_raw="CC BY-NC 4.0",
                    license_field="license",
                    bank=bank,
                ),
                build_candidate(
                    cluster_id="CLU-TEST",
                    source="cinii",
                    query_used="q",
                    title="新規候補",
                    url="https://fresh.example/new",
                    bank=bank,
                ),
            ]
            kept, dropped = filter_prefiltered(
                candidates,
                csv_path,
                skip_noise=True,
                skip_log=skip_path,
                license_log=lic_path,
            )
            self.assertEqual(len(kept), 1)
            self.assertEqual(kept[0].title, "新規候補")
            reasons = {d.title: d.extra.get("prefilter_reason") or d.noise_reason for d in dropped}
            self.assertIn("skipped_promoted", reasons["昇格済み"])
            self.assertIn("skipped_permanent", reasons["永久スキップ"])
            self.assertIn("license_nc", reasons["NC論文"])


class NoiseMatchTests(unittest.TestCase):
    def test_axis_d_excludes_dynamic_cluster(self):
        bank = load_query_bank(ROOT / "config/query_bank.yaml")
        r1 = noise_match("国際祝賀シンポジウム", bank, "CLU-0001", axis="D")
        self.assertIn("axis_d_exclude", r1 or "")
        r2 = noise_match("ダミー除外テスト", bank, "CLU-TEST", axis="D")
        self.assertIn("axis_d_exclude", r2 or "")


if __name__ == "__main__":
    unittest.main()