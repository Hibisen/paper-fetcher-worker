import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/promote-sync-gitlab.yml"


class PromoteSyncWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        cls.job = cls.doc["jobs"]["promote-and-sync"]
        cls.steps = {s["name"]: s for s in cls.job["steps"]}

    def test_schedule_not_enabled(self):
        raw = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("# schedule:", raw)
        self.assertNotIn("schedule", self.doc.get("on", {}))

    def test_concurrency(self):
        self.assertEqual(self.doc["concurrency"]["cancel-in-progress"], False)
        self.assertIn("promote-sync-gitlab", self.doc["concurrency"]["group"])

    def test_python_dependencies(self):
        step = self.steps["Install Python dependencies"]
        self.assertIn("pyyaml", step["run"].lower())

    def test_fetch_step_live_http_and_cli(self):
        step = self.steps["Incoming fetch (optional)"]
        self.assertEqual(step["if"], "inputs.enable_fetch == true")
        env = step["env"]
        self.assertEqual(env["INCOMING_LIVE_HTTP"], "1")
        self.assertIn("secrets.CINII_API_KEY", env["CINII_API_KEY"])
        run = step["run"]
        self.assertIn("pip install", run)
        self.assertIn("import yaml", run)
        self.assertIn("fetch_incoming.py", run)
        self.assertIn("--live", run)
        self.assertIn("--papers-csv", run)
        self.assertIn("--cluster", run)
        self.assertNotIn("INCOMING_REQUIRE_", run)

    def test_precheck_modes(self):
        run = self.steps["Check unregistered paper_id against papers.csv"]["run"]
        self.assertIn('MODE="warn"', run)
        self.assertIn("inputs.dry_run", run)
        self.assertIn("strict", run)

    def test_push_excludes_cache(self):
        run = self.steps["Push bot branch to GitLab"]["run"]
        self.assertIn("rm -rf .cache", run)
        self.assertIn("manifests/incoming_reports", run)


if __name__ == "__main__":
    unittest.main()