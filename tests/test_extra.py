import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from research_assistant.service import ResearchService
from research_assistant.storage import HistoryRepository
ROOT = Path(__file__).resolve().parents[1]
class ExtraTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.svc = ResearchService(HistoryRepository(":memory:"),
            jobs_dir=Path(self.tmp.name)/"jobs", default_corpus=str(ROOT/"sample_corpus"))
    def tearDown(self): self.tmp.cleanup()
    def test_two_jobs_isolated_paths(self):
        a = self.svc.create_job("Should a homeowner install a heat pump?")
        b = self.svc.create_job("What does a heat pump cost to install?")
        self.assertNotEqual(a["id"], b["id"])
        self.assertIn("heat pump", self.svc.report(a["id"])["report_markdown"].lower())
    def test_resume_completed_job_is_noop(self):
        job = self.svc.create_job("Should a homeowner install a heat pump?")
        again = self.svc.resume_job(job["id"])
        self.assertEqual(again["status"], "complete")
        self.assertTrue(all(s["executions"] == 1 for s in again["steps"]))
    def test_search_pagination(self):
        self.svc.create_job("Should a homeowner install a heat pump?")
        page = self.svc.search_findings("heat", limit=2)
        self.assertEqual(len(page["items"]), 2)
    def test_repository_prune(self):
        repo = HistoryRepository(":memory:")
        for i in range(4): repo.record("job", {"i": i})
        self.assertEqual(repo.prune(keep=1), 3)
if __name__ == "__main__": unittest.main()
