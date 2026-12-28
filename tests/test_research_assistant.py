import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from research_assistant.agents import Planner, Researcher, Writer
from research_assistant.checkpoint import CheckpointStore, new_state
from research_assistant.corpus import Document, load_corpus
from research_assistant.orchestrator import Orchestrator, SimulatedCrash, normalize_fail_at
from research_assistant.retry import TransientError, retry_call

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "sample_corpus"
QUESTION = "Should a homeowner in a cold climate install a heat pump?"


def make_orchestrator(directory: Path) -> Orchestrator:
    return Orchestrator(
        state_path=directory / "state.json",
        report_path=directory / "report.md",
        retry_base_delay=0.001,
    )


class PlannerTests(unittest.TestCase):
    def test_decomposes_into_ordered_sub_questions(self):
        plan = Planner().plan(QUESTION)
        self.assertEqual(plan["question"], QUESTION)
        self.assertEqual(
            [sq["id"] for sq in plan["sub_questions"]],
            ["research:1", "research:2", "research:3", "research:4"],
        )
        self.assertEqual(
            [sq["facet"] for sq in plan["sub_questions"]],
            ["background", "benefits", "risks", "practice"],
        )
        for sub_question in plan["sub_questions"]:
            self.assertIn("heat", sub_question["search_terms"])
            self.assertIn("pump", sub_question["search_terms"])

    def test_rejects_empty_question(self):
        with self.assertRaises(ValueError):
            Planner().plan("   ")


class ResearcherWriterTests(unittest.TestCase):
    def test_researcher_returns_cited_findings(self):
        documents = load_corpus(CORPUS)
        self.assertGreaterEqual(len(documents), 10)
        plan = Planner().plan(QUESTION)
        result = Researcher().research(plan["sub_questions"][0], documents)
        self.assertTrue(result["findings"])
        known_ids = {doc.source_id for doc in documents}
        for finding in result["findings"]:
            self.assertIn(finding["source_id"], known_ids)
            self.assertTrue(finding["text"])

    def test_writer_report_contains_citations_and_sources(self):
        documents = load_corpus(CORPUS)
        plan = Planner().plan(QUESTION)
        researcher = Researcher()
        results = [researcher.research(sq, documents) for sq in plan["sub_questions"]]
        written = Writer().write(QUESTION, results, documents)
        report = written["report_markdown"]
        self.assertIn("## Summary", report)
        self.assertIn("## Sources", report)
        self.assertTrue(written["sources_cited"])
        for source_id in written["sources_cited"]:
            self.assertIn(f"[{source_id}]", report)


class CheckpointTests(unittest.TestCase):
    def test_save_load_roundtrip_and_atomic_replace(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = CheckpointStore(Path(tmp) / "nested" / "state.json")
            state = new_state(QUESTION, str(CORPUS), [])
            state["steps"]["plan"] = {"status": "complete", "executions": 1, "result": {"a": 1}}
            store.save(state)
            loaded = store.load()
            self.assertEqual(loaded["steps"]["plan"]["result"], {"a": 1})
            # No temp files left behind, and the file is valid JSON.
            leftovers = list((Path(tmp) / "nested").glob("*.tmp"))
            self.assertEqual(leftovers, [])
            json.loads((Path(tmp) / "nested" / "state.json").read_text())


class RetryTests(unittest.TestCase):
    def test_retries_transient_then_succeeds(self):
        calls = {"count": 0}
        delays = []

        def flaky():
            calls["count"] += 1
            if calls["count"] < 3:
                raise TransientError("blip")
            return "ok"

        result = retry_call(flaky, max_attempts=3, base_delay=0.5, sleep=delays.append)
        self.assertEqual(result, "ok")
        self.assertEqual(calls["count"], 3)
        self.assertEqual(delays, [0.5, 1.0])  # exponential backoff

    def test_permanent_error_not_retried(self):
        calls = {"count": 0}

        def broken():
            calls["count"] += 1
            raise ValueError("permanent")

        with self.assertRaises(ValueError):
            retry_call(broken, max_attempts=3, sleep=lambda _: None)
        self.assertEqual(calls["count"], 1)

    def test_gives_up_after_max_attempts(self):
        def always_down():
            raise TransientError("down")

        with self.assertRaises(TransientError):
            retry_call(always_down, max_attempts=2, sleep=lambda _: None)


class OrchestratorTests(unittest.TestCase):
    def test_full_run_completes_all_steps_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            orchestrator = make_orchestrator(Path(tmp))
            state = orchestrator.run_new(QUESTION, str(CORPUS))
            self.assertEqual(state["status"], "complete")
            self.assertEqual(
                sorted(state["steps"]),
                ["plan", "research:1", "research:2", "research:3", "research:4", "write"],
            )
            for step in state["steps"].values():
                self.assertEqual(step["status"], "complete")
                self.assertEqual(step["executions"], 1)
            report = (Path(tmp) / "report.md").read_text()
            self.assertIn("## Sources", report)

    def test_failure_injection_then_resume_skips_completed(self):
        with tempfile.TemporaryDirectory() as tmp:
            orchestrator = make_orchestrator(Path(tmp))
            with self.assertRaises(SimulatedCrash):
                orchestrator.run_new(QUESTION, str(CORPUS), fail_at="researcher:2")

            crashed = orchestrator.status()
            self.assertEqual(crashed["status"], "failed")
            self.assertEqual(crashed["steps"]["plan"]["status"], "complete")
            self.assertEqual(crashed["steps"]["research:1"]["status"], "complete")
            self.assertEqual(crashed["steps"]["research:2"]["status"], "failed")
            completed_before = {
                step_id: (step["executions"], step["completed_at"])
                for step_id, step in crashed["steps"].items()
                if step["status"] == "complete"
            }

            final = orchestrator.resume()
            self.assertEqual(final["status"], "complete")
            # Completed steps were not re-executed: same count, same timestamp.
            for step_id, (executions, completed_at) in completed_before.items():
                self.assertEqual(final["steps"][step_id]["executions"], executions)
                self.assertEqual(final["steps"][step_id]["completed_at"], completed_at)
            # The crashed step ran again and finished.
            self.assertEqual(final["steps"]["research:2"]["executions"], 2)
            self.assertEqual(final["steps"]["research:2"]["status"], "complete")
            self.assertTrue((Path(tmp) / "report.md").is_file())

    def test_resume_of_complete_job_reexecutes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            orchestrator = make_orchestrator(Path(tmp))
            orchestrator.run_new(QUESTION, str(CORPUS))
            before = {
                step_id: step["executions"]
                for step_id, step in orchestrator.status()["steps"].items()
            }
            # Even with the report deleted, resume restores it from the
            # checkpoint without re-running the writer.
            (Path(tmp) / "report.md").unlink()
            final = orchestrator.resume()
            after = {step_id: step["executions"] for step_id, step in final["steps"].items()}
            self.assertEqual(before, after)
            self.assertTrue((Path(tmp) / "report.md").is_file())

    def test_transient_step_failure_is_retried(self):
        class FlakyResearcher(Researcher):
            def __init__(self):
                super().__init__()
                self.calls = 0

            def research(self, sub_question, documents, exclude_texts=None):
                self.calls += 1
                if self.calls == 1:
                    raise TransientError("temporary source outage")
                return super().research(sub_question, documents, exclude_texts=exclude_texts)

        with tempfile.TemporaryDirectory() as tmp:
            orchestrator = Orchestrator(
                state_path=Path(tmp) / "state.json",
                report_path=Path(tmp) / "report.md",
                researcher=FlakyResearcher(),
                retry_base_delay=0.001,
            )
            state = orchestrator.run_new(QUESTION, str(CORPUS))
            self.assertEqual(state["status"], "complete")
            self.assertEqual(state["steps"]["research:1"]["attempts"], 2)
            self.assertEqual(state["steps"]["research:1"]["executions"], 1)

    def test_resume_without_checkpoint_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                make_orchestrator(Path(tmp)).resume()

    def test_fail_at_aliases(self):
        self.assertEqual(normalize_fail_at("researcher:2"), "research:2")
        self.assertEqual(normalize_fail_at("planner"), "plan")
        self.assertEqual(normalize_fail_at("writer"), "write")
        self.assertEqual(normalize_fail_at("research:3"), "research:3")
        self.assertIsNone(normalize_fail_at(None))


class CorpusTests(unittest.TestCase):
    def test_document_roundtrip_for_checkpointed_urls(self):
        doc = Document(source_id="url-x", title="X", text="Body text here.", origin="https://x.test")
        self.assertEqual(Document.from_dict(doc.to_dict()), doc)

    def test_missing_corpus_raises(self):
        with self.assertRaises(FileNotFoundError):
            load_corpus("/nonexistent/corpus/dir")


if __name__ == "__main__":
    unittest.main()
