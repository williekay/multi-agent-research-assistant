"""Service/API/storage/config tests over the synthetic sample corpus."""
import json, sys, tempfile, threading, unittest, urllib.request, urllib.error
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from research_assistant.api import make_server
from research_assistant.config import Settings
from research_assistant.errors import ConfigError, NotFoundError, ValidationError
from research_assistant.service import ResearchService
from research_assistant.storage import HistoryRepository

ROOT = Path(__file__).resolve().parents[1]
CORPUS = str(ROOT / "sample_corpus")
QUESTION = "Should a homeowner in a cold climate install a heat pump?"

def make_service(tmp):
    return ResearchService(HistoryRepository(":memory:"), jobs_dir=Path(tmp) / "jobs",
                           default_corpus=CORPUS)

class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.svc = make_service(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()
    def test_create_job_completes(self):
        job = self.svc.create_job(QUESTION)
        self.assertEqual(job["status"], "complete"); self.assertTrue(job["report_available"])
        self.assertEqual(len(job["steps"]), 6)
    def test_create_validation(self):
        with self.assertRaises(ValidationError): self.svc.create_job("short")
        with self.assertRaises(ValidationError): self.svc.create_job(QUESTION, corpus="/nope")
        with self.assertRaises(ValidationError): self.svc.create_job(QUESTION, urls=["ftp://x"])
    def test_list_filter_paginate(self):
        self.svc.create_job(QUESTION); self.svc.create_job("What does a heat pump cost to run?")
        page = self.svc.list_jobs(limit=1)
        self.assertEqual(page["total"], 2); self.assertTrue(page["has_more"])
        self.assertEqual(self.svc.list_jobs(status="complete")["total"], 2)
        self.assertEqual(self.svc.list_jobs(status="crashed")["total"], 0)
        self.assertEqual(self.svc.list_jobs(query="cost to run")["total"], 1)
    def test_get_and_report(self):
        job = self.svc.create_job(QUESTION)
        detail = self.svc.get_job(job["id"]); self.assertIn("events", detail)
        report = self.svc.report(job["id"])
        self.assertIn("heat pump", report["report_markdown"].lower())
        with self.assertRaises(NotFoundError): self.svc.get_job("missing-id")
    def test_crash_then_resume_no_rework(self):
        job = self.svc.create_job(QUESTION, fail_at="researcher:2")
        self.assertEqual(job["status"], "crashed")
        resumed = self.svc.resume_job(job["id"])
        self.assertEqual(resumed["status"], "complete")
        steps = {s["step"]: s for s in resumed["steps"]}
        self.assertEqual(steps["plan"]["executions"], 1)
        self.assertEqual(steps["research:2"]["executions"], 2)
        # Registry shows one job, latest status wins.
        self.assertEqual(self.svc.list_jobs()["total"], 1)
        self.assertEqual(self.svc.list_jobs()["items"][0]["status"], "complete")
    def test_search_findings(self):
        self.svc.create_job(QUESTION)
        hits = self.svc.search_findings("heat pump", limit=5)
        self.assertGreater(hits["total"], 0)
        self.assertTrue(all("heat pump" in h["text"].lower() for h in hits["items"]))
        with self.assertRaises(ValidationError): self.svc.search_findings("")
    def test_seed_demo_labelled_synthetic(self):
        job = self.svc.seed_demo()
        self.assertTrue(job["synthetic"]); self.assertEqual(job["status"], "complete")
    def test_metrics_and_health(self):
        self.svc.create_job(QUESTION)
        m = self.svc.metrics()
        self.assertEqual(m["jobs"], 1); self.assertEqual(m["jobs_by_status"]["complete"], 1)
        self.assertGreaterEqual(m["step_executions"], 6)
        self.assertEqual(self.svc.health()["status"], "ok")

class StorageConfigTests(unittest.TestCase):
    def test_repository_roundtrip(self):
        repo = HistoryRepository(":memory:")
        rec = repo.record("job", {"registry_id": "abc"}, status="complete", label="q")
        self.assertEqual(repo.get(rec["id"])["payload"]["registry_id"], "abc")
        self.assertEqual(repo.stats()["by_kind"]["job"], 1)
    def test_settings(self):
        self.assertEqual(Settings.from_env({"RESEARCH_PORT": "9002"}).port, 9002)
        with self.assertRaises(ConfigError): Settings(log_level="LOUD")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "c.json"; p.write_text('{"page_size": 5}')
            self.assertEqual(Settings.from_file(p).page_size, 5)

class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.server = make_server(make_service(cls.tmp.name), "127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close(); cls.tmp.cleanup()
    def call(self, method, path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    def test_health_metrics(self):
        self.assertEqual(self.call("GET", "/health")[1]["status"], "ok")
        self.assertIn("jobs_by_status", self.call("GET", "/metrics")[1])
    def test_job_lifecycle_over_http(self):
        status, job = self.call("POST", "/jobs", {"question": QUESTION, "fail_at": "researcher:2"})
        self.assertEqual(status, 201); self.assertEqual(job["status"], "crashed")
        status, resumed = self.call("POST", f"/jobs/{job['id']}/resume", {})
        self.assertEqual(resumed["status"], "complete")
        status, report = self.call("GET", f"/jobs/{job['id']}/report")
        self.assertEqual(status, 200); self.assertIn("report_markdown", report)
        self.assertGreaterEqual(self.call("GET", "/jobs?status=complete")[1]["total"], 1)
    def test_validation_and_404(self):
        self.assertEqual(self.call("POST", "/jobs", {"question": "hi"})[0], 400)
        self.assertEqual(self.call("GET", "/jobs/nope")[0], 404)
        self.assertEqual(self.call("GET", "/nope")[0], 404)
    def test_seed_and_search(self):
        status, job = self.call("POST", "/seed", {})
        self.assertEqual(status, 201); self.assertTrue(job["synthetic"])
        self.assertGreater(self.call("GET", "/search?q=heat+pump")[1]["total"], 0)

if __name__ == "__main__":
    unittest.main()
