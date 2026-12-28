"""Durable checkpoint store: one JSON file, written atomically.

Every completed step is persisted before the next step starts. A crash can
lose at most the step that was in flight; completed steps, their results,
and their execution counts survive and are skipped on resume.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def job_id_for(question: str, corpus_dir: str, urls: list[str]) -> str:
    digest = hashlib.sha256(
        json.dumps([question, corpus_dir, urls], sort_keys=True).encode("utf-8")
    ).hexdigest()
    return digest[:12]


def new_state(question: str, corpus_dir: str, urls: list[str]) -> dict:
    timestamp = now_iso()
    return {
        "version": 1,
        "job_id": job_id_for(question, corpus_dir, urls),
        "question": question,
        "corpus_dir": corpus_dir,
        "urls": urls,
        "status": "running",
        "created_at": timestamp,
        "updated_at": timestamp,
        "steps": {},
        "injected_failures": [],
        "events": [{"at": timestamp, "event": "job_created"}],
    }


class CheckpointStore:
    """Loads and atomically saves job state at ``path``."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def exists(self) -> bool:
        return self.path.is_file()

    def load(self) -> dict:
        with self.path.open(encoding="utf-8") as handle:
            state = json.load(handle)
        if state.get("version") != 1:
            raise ValueError(f"unsupported checkpoint version in {self.path}")
        return state

    def save(self, state: dict) -> None:
        state["updated_at"] = now_iso()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Write to a temp file in the same directory, fsync, then rename.
        # A crash mid-write leaves the previous checkpoint intact.
        fd, tmp_name = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


def record_event(state: dict, event: str, **details: object) -> None:
    entry = {"at": now_iso(), "event": event}
    entry.update(details)
    state.setdefault("events", []).append(entry)
