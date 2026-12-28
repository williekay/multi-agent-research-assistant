#!/usr/bin/env python3
"""Demo: run a research job, crash it mid-run, resume, prove no rework.

    python scripts/demo.py

The job crashes at researcher step 2. The checkpoint already holds the plan
and research step 1, so resume skips both. The proof compares execution
counts and completion timestamps before and after resume: completed steps
must be unchanged.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from research_assistant.orchestrator import Orchestrator, SimulatedCrash, step_summary  # noqa: E402

QUESTION = "Should a homeowner in a cold climate install a heat pump?"
RUN_DIR = ROOT / "runs" / "demo"
STATE = RUN_DIR / "state.json"
REPORT = RUN_DIR / "report.md"


def snapshot(state: dict) -> dict:
    return {
        row["step"]: (row["executions"], row["completed_at"])
        for row in step_summary(state)
        if row["status"] == "complete"
    }


def main() -> int:
    os.chdir(ROOT)  # so corpus paths in the report stay relative
    if RUN_DIR.exists():
        shutil.rmtree(RUN_DIR)
    orchestrator = Orchestrator(state_path=STATE, report_path=REPORT)

    print(f"Question: {QUESTION}")
    print("Run 1: starting, with a simulated crash at researcher:2 ...")
    started = time.perf_counter()
    try:
        orchestrator.run_new(QUESTION, "sample_corpus", fail_at="researcher:2")
        print("ERROR: the injected crash did not happen")
        return 1
    except SimulatedCrash as exc:
        print(f"Run 1 crashed as injected: {exc}")

    crashed_state = orchestrator.status()
    before = snapshot(crashed_state)
    print(f"Checkpoint after crash: {len(before)} step(s) complete: {sorted(before)}")
    for row in step_summary(crashed_state):
        print(f"  {row['step']:<12} {row['status']:<9} executions={row['executions']}")

    print("Run 2: resuming from checkpoint ...")
    final_state = orchestrator.resume()
    elapsed = time.perf_counter() - started
    after = snapshot(final_state)

    reexecuted = [step for step, value in before.items() if after.get(step) != value]
    total_steps = len(final_state["steps"])
    print(f"Final status: {final_state['status']}")
    for row in step_summary(final_state):
        print(
            f"  {row['step']:<12} {row['status']:<9} executions={row['executions']} "
            f"completed_at={row['completed_at']}"
        )
    print(f"Steps total: {total_steps}")
    print(f"Completed steps re-executed on resume: {len(reexecuted)}")
    print(f"Wall time (crash run + resume): {elapsed:.2f}s")
    print(f"Report: {REPORT}")

    if final_state["status"] != "complete" or reexecuted or not REPORT.is_file():
        print("DEMO FAILED")
        return 1
    print("DEMO PASSED: resume continued where the crash stopped, with zero rework.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
