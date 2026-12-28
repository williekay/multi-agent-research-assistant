"""Command line interface.

    research-assistant run --question "..." --corpus sample_corpus \
        --state runs/job/state.json --report runs/job/report.md
    research-assistant run ... --fail-at researcher:2   # demo crash
    research-assistant resume --state runs/job/state.json --report runs/job/report.md
    research-assistant status --state runs/job/state.json
"""

from __future__ import annotations

import argparse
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


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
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
