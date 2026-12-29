"""Command line interface.

    research-assistant run --question "..." --corpus sample_corpus \
        --state runs/job/state.json --report runs/job/report.md
    research-assistant run ... --fail-at researcher:2   # demo crash
    research-assistant resume --state runs/job/state.json --report runs/job/report.md
    research-assistant status --state runs/job/state.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .orchestrator import Orchestrator, SimulatedCrash, step_summary


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--state", default="runs/job/state.json", help="checkpoint JSON path")
    parser.add_argument("--report", default="runs/job/report.md", help="report markdown path")
    parser.add_argument(
        "--fail-at",
        default=None,
        help="inject a simulated crash at a step, e.g. researcher:2 (demo only)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="research-assistant", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="start a new research job")
    run.add_argument("--question", required=True)
    run.add_argument("--corpus", default="sample_corpus", help="directory of .md/.txt sources")
    run.add_argument("--url", action="append", default=[], help="extra source URL (repeatable)")
    _add_common(run)

    resume = sub.add_parser("resume", help="resume from a checkpoint, skipping completed steps")
    _add_common(resume)

    status = sub.add_parser("status", help="show checkpoint step status")
    status.add_argument("--state", default="runs/job/state.json")

    serve_cmd = sub.add_parser("serve", help="serve the HTTP JSON API")
    serve_cmd.add_argument("--host", default=None)
    serve_cmd.add_argument("--port", type=int, default=None)

    jobs = sub.add_parser("jobs", help="list registered jobs from SQLite")
    jobs.add_argument("--status", default=None)
    jobs.add_argument("--q", default=None)
    jobs.add_argument("--limit", type=int, default=20)
    jobs.add_argument("--offset", type=int, default=0)

    sub.add_parser("seed", help="run one synthetic demo job over the sample corpus")
    return parser


def _print_summary(state: dict, report_path: str | None) -> None:
    print(f"job {state['job_id']} status={state['status']}")
    print(f"question: {state['question']}")
    for row in step_summary(state):
        print(
            f"  {row['step']:<12} {row['status']:<9} "
            f"executions={row['executions']} attempts={row['attempts']}"
        )
    if report_path and state["status"] == "complete":
        print(f"report: {report_path}")


def _service():
    from .config import Settings
    from .service import ResearchService
    from .storage import HistoryRepository
    settings = Settings.from_env()
    corpus = os.environ.get("RESEARCH_CORPUS", "sample_corpus")
    if not Path(corpus).is_dir():
        alt = Path(__file__).resolve().parents[2] / "sample_corpus"
        corpus = str(alt) if alt.is_dir() else corpus
    service = ResearchService(HistoryRepository(settings.db_path),
                              jobs_dir=os.environ.get("RESEARCH_JOBS_DIR", "runs/jobs"),
                              default_corpus=corpus)
    return service, settings


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command in ("serve", "jobs", "seed"):
        service, settings = _service()
        if args.command == "serve":
            from .api import serve
            from .logging_setup import configure_logging
            configure_logging(settings.log_level)
            serve(service, args.host or settings.host, args.port or settings.port)
            return 0
        if args.command == "seed":
            print(json.dumps(service.seed_demo(), indent=2))
            return 0
        print(json.dumps(service.list_jobs(status=args.status, query=args.q,
                                           limit=args.limit, offset=args.offset), indent=2))
        return 0
    orchestrator = Orchestrator(
        state_path=args.state,
        report_path=getattr(args, "report", "runs/job/report.md"),
    )
    try:
        if args.command == "run":
            if not Path(args.corpus).is_dir():
                print(f"error: corpus directory not found: {args.corpus}", file=sys.stderr)
                return 2
            state = orchestrator.run_new(
                args.question, args.corpus, urls=args.url, fail_at=args.fail_at
            )
        elif args.command == "resume":
            state = orchestrator.resume(fail_at=args.fail_at)
        else:  # status
            state = orchestrator.status()
    except SimulatedCrash as exc:
        print(f"crashed: {exc}")
        print(f"checkpoint saved at {args.state}; resume with:")
        print(
            f"  research-assistant resume --state {args.state} "
            f"--report {getattr(args, 'report', 'runs/job/report.md')}"
        )
        _print_summary(orchestrator.status(), None)
        return 1
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    _print_summary(state, getattr(args, "report", None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
