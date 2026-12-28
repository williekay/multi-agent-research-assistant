"""Orchestrator: runs the agents as checkpointed, idempotent steps.

Step graph for a job:

    plan -> [sources] -> research:1..N -> write

``sources`` only exists when URLs are given; fetched documents are stored in
the checkpoint so a resume never re-fetches them. Every step has a stable id
and a recorded result. Before a step runs, the state is saved with the step
marked running and its execution count incremented. When it finishes, the
result is saved before the next step starts. On resume, completed steps are
skipped and their stored results are reused, so finished work (the part that
cost time or API money) is never paid for twice.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from .agents import Planner, Researcher, Writer
from .checkpoint import CheckpointStore, new_state, now_iso, record_event
from .corpus import Document, fetch_url, load_corpus
from .retry import TransientError, retry_call

FAIL_ALIASES = {"planner": "plan", "writer": "write", "researcher": "research"}


class SimulatedCrash(RuntimeError):
    """Raised by --fail-at to prove resume behaviour. Not retried."""


def normalize_fail_at(fail_at: str | None) -> str | None:
    """Map demo names like ``researcher:2`` to step ids like ``research:2``."""
    if not fail_at:
        return None
    head, _, tail = fail_at.partition(":")
    head = FAIL_ALIASES.get(head, head)
    return f"{head}:{tail}" if tail else head


class Orchestrator:
    def __init__(
        self,
        state_path: str | Path,
        report_path: str | Path,
        *,
        planner: Planner | None = None,
        researcher: Researcher | None = None,
        writer: Writer | None = None,
        max_attempts: int = 3,
        retry_base_delay: float = 0.25,
    ) -> None:
        self.store = CheckpointStore(state_path)
        self.report_path = Path(report_path)
        self.planner = planner or Planner()
        self.researcher = researcher or Researcher()
        self.writer = writer or Writer()
        self.max_attempts = max_attempts
        self.retry_base_delay = retry_base_delay

    # -- public entry points -------------------------------------------------

    def run_new(
        self, question: str, corpus_dir: str, urls: list[str] | None = None,
        fail_at: str | None = None,
    ) -> dict:
        """Start a fresh job, replacing any checkpoint at the state path."""
        state = new_state(question, corpus_dir, urls or [])
        self.store.save(state)
        return self._execute(state, fail_at=normalize_fail_at(fail_at))

    def resume(self, fail_at: str | None = None) -> dict:
        """Continue the job in the checkpoint, skipping completed steps."""
        if not self.store.exists():
            raise FileNotFoundError(f"no checkpoint to resume at {self.store.path}")
        state = self.store.load()
        record_event(state, "resume_requested")
        self.store.save(state)
        return self._execute(state, fail_at=normalize_fail_at(fail_at))

    def status(self) -> dict:
        if not self.store.exists():
            raise FileNotFoundError(f"no checkpoint at {self.store.path}")
        return self.store.load()

    # -- execution -----------------------------------------------------------

    def _execute(self, state: dict, fail_at: str | None) -> dict:
        try:
            plan = self._step(state, "plan", lambda: self.planner.plan(state["question"]), fail_at)

            documents = load_corpus(state["corpus_dir"])
            if state["urls"]:
                fetched = self._step(
                    state, "sources", lambda: self._fetch_sources(state["urls"]), fail_at
                )
                documents = documents + [Document.from_dict(d) for d in fetched["documents"]]

            research_results = []
            for sub_question in plan["sub_questions"]:
                # Exclude findings already used by earlier sections so the
                # report does not repeat itself. On resume this set is rebuilt
                # from the stored results of skipped steps.
                exclude = {
                    finding["text"]
                    for prior in research_results
                    for finding in prior["findings"]
                }
                result = self._step(
                    state,
                    sub_question["id"],
                    lambda sq=sub_question, ex=exclude: self.researcher.research(
                        sq, documents, exclude_texts=ex
                    ),
                    fail_at,
                )
                research_results.append(result)

            written = self._step(
                state,
                "write",
                lambda: self.writer.write(state["question"], research_results, documents),
                fail_at,
            )
        except BaseException:
            state["status"] = "failed"
            record_event(state, "job_failed")
            self.store.save(state)
            raise

        # Materialize the report from the stored result. This also restores
        # the file if a completed job is resumed after the report was deleted,
        # without re-executing the writer step.
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        self.report_path.write_text(written["report_markdown"], encoding="utf-8")

        state["status"] = "complete"
        record_event(state, "job_complete", report=str(self.report_path))
        self.store.save(state)
        return state

    def _fetch_sources(self, urls: list[str]) -> dict:
        return {"documents": [fetch_url(url).to_dict() for url in urls]}

    def _step(
        self, state: dict, step_id: str, fn: Callable[[], dict], fail_at: str | None
    ) -> dict:
        steps = state.setdefault("steps", {})
        existing = steps.get(step_id)
        if existing and existing.get("status") == "complete":
            record_event(state, "step_skipped", step=step_id)
            self.store.save(state)
            return existing["result"]

        step = existing or {"executions": 0, "attempts": 0}
        step.update(
            {
                "status": "running",
                "executions": step.get("executions", 0) + 1,
                "started_at": now_iso(),
            }
        )
        steps[step_id] = step
        record_event(state, "step_started", step=step_id, execution=step["executions"])
        self.store.save(state)

        if fail_at == step_id and step_id not in state.get("injected_failures", []):
            # Record the injection before crashing so the same flag on a
            # later resume does not crash the job a second time.
            state.setdefault("injected_failures", []).append(step_id)
            step["attempts"] = step.get("attempts", 0) + 1
            step["status"] = "failed"
            step["error"] = "simulated crash injected by --fail-at"
            record_event(state, "simulated_crash", step=step_id)
            self.store.save(state)
            raise SimulatedCrash(f"simulated crash at step {step_id}")

        def attempt() -> dict:
            step["attempts"] = step.get("attempts", 0) + 1
            return fn()

        try:
            result = retry_call(
                attempt,
                max_attempts=self.max_attempts,
                base_delay=self.retry_base_delay,
                on_retry=lambda n, exc: record_event(
                    state, "step_retry", step=step_id, attempt=n, error=str(exc)
                ),
            )
        except BaseException as exc:
            step["status"] = "failed"
            step["error"] = f"{type(exc).__name__}: {exc}"
            record_event(state, "step_failed", step=step_id, error=step["error"])
            self.store.save(state)
            raise

        step.update(
            {"status": "complete", "result": result, "completed_at": now_iso(), "error": None}
        )
        record_event(state, "step_complete", step=step_id)
        self.store.save(state)
        return result


def step_summary(state: dict) -> list[dict]:
    """Compact per-step view used by the CLI and the demo proof."""
    rows = []
    for step_id in sorted(state.get("steps", {})):
        step = state["steps"][step_id]
        rows.append(
            {
                "step": step_id,
                "status": step.get("status"),
                "executions": step.get("executions", 0),
                "attempts": step.get("attempts", 0),
                "completed_at": step.get("completed_at"),
            }
        )
    return rows
