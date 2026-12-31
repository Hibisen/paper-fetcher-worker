import json
import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_digest import (  # noqa: E402
    chunk_papers,
    extract_citation_ids,
    render_article,
    validate_citations,
)


class DigestL1Tests(unittest.TestCase):
    def test_chunk_uses_separate_serial_not_branch_suffix(self):
        papers = [
            {
                "paper_id": f"JP-ENV-{i:04d}",
                "payload": {"text": "環境。" * 3000},
                "url": f"https://ex.com/{i}",
            }
            for i in range(1, 4)
        ]
        chunks = chunk_papers(papers, max_chars=5000)
        self.assertGreaterEqual(len(chunks), 2)

    def test_render_metadata_lists_skip_summary(self):
        papers = [{"paper_id": "JP-ENV-0001", "payload": {"text": "本文"}, "url": "https://ex.com/1"}]
        md = render_article(
            "CLU-0001-L1-0001",
            "CLU-0001",
            papers,
            {"manifest_rows": 2, "excluded_no_json": 1, "excluded_url_cache": 0},
            {"fetch_error": 1},
        )
        self.assertIn("skip_log_summary: {'fetch_error': 1}", md)
        self.assertIn("article_id: CLU-0001-L1-0001", md)
        self.assertNotIn("CLU-0001-2", md)

    def test_validate_only_bracket_citations(self):
        allowed = {"JP-ENV-0001"}
        md = "### [JP-ENV-0001]\n\n本文のみ。\n"
        self.assertEqual(validate_citations(md, allowed), [])
        bad = "### [JP-ENV-0001]\n\nSee [JP-ENV-0099].\n"
        self.assertEqual(validate_citations(bad, allowed), ["JP-ENV-0099"])


if __name__ == "__main__":
    unittest.main()