"""Service layer: a job registry over the checkpointed orchestrator.

The orchestrator owns one job's step graph and checkpoint file. This layer
owns many jobs: it allocates each job its own state/report paths, records
it in SQLite, and exposes list/filter/paginate, resume, report retrieval,
finding search and metrics to the API and CLI.
"""
from __future__ import annotations
import logging, time, uuid
from pathlib import Path
from .errors import NotFoundError, ValidationError
from .logging_setup import log_event
from .orchestrator import Orchestrator, SimulatedCrash, step_summary
from .storage import HistoryRepository

def paginate(items: list, *, limit: int = 20, offset: int = 0, max_limit: int = 100) -> dict:
    from .errors import ValidationError
    if limit < 1 or limit > max_limit:
        raise ValidationError(f"limit must be between 1 and {max_limit}")
    if offset < 0:
        raise ValidationError("offset must be >= 0")
    page = items[offset:offset + limit]
    return {"items": page, "total": len(items), "limit": limit, "offset": offset,
            "has_more": offset + len(page) < len(items)}

logger = logging.getLogger("research_assistant")

class ResearchService:
    def __init__(self, repository: HistoryRepository | None = None,
                 jobs_dir: str | Path = "runs/jobs", default_corpus: str = "sample_corpus"):
        self.repo = repository or HistoryRepository(":memory:")
        self.jobs_dir = Path(jobs_dir)
        self.default_corpus = default_corpus

    def health(self) -> dict:
        return {"status": "ok", "jobs": self.repo.count(kind="job"),
                "default_corpus": self.default_corpus}

    def _paths(self, registry_id: str):
        base = self.jobs_dir / registry_id
        return base / "state.json", base / "report.md"

    def _record(self, registry_id, state, state_path, report_path, status=None):
        payload = {"registry_id": registry_id, "job_id": state.get("job_id"),
                   "question": state.get("question"), "corpus_dir": state.get("corpus_dir"),
                   "urls": state.get("urls", []), "state_path": str(state_path),
                   "report_path": str(report_path),
                   "steps": step_summary(state)}
        return self.repo.record("job", payload, status=status or state.get("status", "running"),
                                label=(state.get("question") or "")[:120])

    def create_job(self, question, corpus=None, urls=None, fail_at=None) -> dict:
        if not isinstance(question, str) or len(question.strip()) < 8:
            raise ValidationError("question must be at least 8 characters")
        if len(question) > 2000:
            raise ValidationError("question exceeds 2000 characters")
        corpus = corpus or self.default_corpus
        if not Path(corpus).is_dir():
            raise ValidationError(f"corpus directory not found: {corpus}")
        urls = urls or []
        if not isinstance(urls, list) or any(not str(u).startswith(("http://", "https://")) for u in urls):
            raise ValidationError("urls must be a list of http(s) URLs")
        registry_id = uuid.uuid4().hex[:12]
        state_path, report_path = self._paths(registry_id)
        orchestrator = Orchestrator(state_path=state_path, report_path=report_path,
                                    retry_base_delay=0.01)
        started = time.perf_counter()
        try:
            state = orchestrator.run_new(question.strip(), corpus, urls=urls, fail_at=fail_at)
            status = state["status"]
        except SimulatedCrash:
            state = orchestrator.status(); status = "crashed"
        record = self._record(registry_id, state, state_path, report_path, status=status)
        log_event(logger, "job_created", registry_id=registry_id, status=status,
                  latency_ms=round((time.perf_counter() - started) * 1000, 1))
        return self._view(record)

    def _latest(self, registry_id: str) -> dict:
        page = self.repo.list(kind="job", query=registry_id, limit=50)
        matches = [r for r in page["items"] if r["payload"].get("registry_id") == registry_id]
        if not matches:
            raise NotFoundError(f"no job {registry_id!r}")
        return matches[0]

    def _view(self, record: dict) -> dict:
        payload = record["payload"]
        view = {"id": payload["registry_id"], "record_id": record["id"],
                "job_id": payload.get("job_id"), "question": payload.get("question"),
                "corpus_dir": payload.get("corpus_dir"), "status": record["status"],
                "steps": payload.get("steps", []), "created_at": record["created_at"],
                "report_available": Path(payload.get("report_path", "")).is_file()}
        return view

    def get_job(self, registry_id: str) -> dict:
        record = self._latest(registry_id)
        view = self._view(record)
        state_path = record["payload"]["state_path"]
        if Path(state_path).is_file():
            state = Orchestrator(state_path=state_path,
                                 report_path=record["payload"]["report_path"]).status()
            view["steps"] = step_summary(state)
            view["events"] = state.get("events", [])
        return view

    def list_jobs(self, *, status=None, query=None, limit=20, offset=0) -> dict:
        page = self.repo.list(kind="job", status=status, query=query, limit=500, offset=0)
        seen, views = set(), []
        for record in page["items"]:
            rid = record["payload"].get("registry_id")
            if rid in seen:
                continue
            seen.add(rid); views.append(self._view(record))
        return paginate(views, limit=limit, offset=offset)

    def resume_job(self, registry_id: str, fail_at=None) -> dict:
        record = self._latest(registry_id)
        payload = record["payload"]
        orchestrator = Orchestrator(state_path=payload["state_path"],
                                    report_path=payload["report_path"], retry_base_delay=0.01)
        try:
            state = orchestrator.resume(fail_at=fail_at); status = state["status"]
        except SimulatedCrash:
            state = orchestrator.status(); status = "crashed"
        new_record = self._record(registry_id, state, payload["state_path"],
                                  payload["report_path"], status=status)
        log_event(logger, "job_resumed", registry_id=registry_id, status=status)
        return self._view(new_record)

    def report(self, registry_id: str) -> dict:
        record = self._latest(registry_id)
        path = Path(record["payload"]["report_path"])
        if not path.is_file():
            raise NotFoundError(f"report for job {registry_id} is not ready yet")
        return {"id": registry_id, "report_markdown": path.read_text(encoding="utf-8")}

    def search_findings(self, query: str, *, limit=20, offset=0) -> dict:
        if not query or not query.strip():
            raise ValidationError("q must be a non-empty search string")
        hits = []
        for job in self.list_jobs(limit=100)["items"]:
            record = self._latest(job["id"])
            state_path = Path(record["payload"]["state_path"])
            if not state_path.is_file():
                continue
            state = Orchestrator(state_path=state_path,
                                 report_path=record["payload"]["report_path"]).status()
            for step_id, step in state.get("steps", {}).items():
                result = step.get("result") or {}
                for finding in result.get("findings", []):
                    if query.lower() in finding.get("text", "").lower():
                        hits.append({"job_id": job["id"], "step": step_id,
                                     "text": finding["text"],
                                     "source": finding.get("source_id") or finding.get("citation")})
        return paginate(hits, limit=limit, offset=offset)

    def seed_demo(self) -> dict:
        """Synthetic demo job over the bundled sample corpus (labelled as such)."""
        job = self.create_job(
            "Should a homeowner in a cold climate install a heat pump? (synthetic demo)")
        job["synthetic"] = True
        return job

    def metrics(self) -> dict:
        jobs = self.list_jobs(limit=100)["items"]
        by_status: dict[str, int] = {}
        executions = 0
        for job in jobs:
            by_status[job["status"]] = by_status.get(job["status"], 0) + 1
            executions += sum(s.get("executions", 0) for s in job["steps"])
        return {"jobs": len(jobs), "jobs_by_status": by_status,
                "step_executions": executions, "history": self.repo.stats()}
