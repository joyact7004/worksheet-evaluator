"""Durable, local step timing and Codex usage for desktop batches."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import time


TRACE_FILE = "run-steps.sqlite3"
TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")
STEP_LABELS = {
    "run": "Batch run",
    "download": "Download photos",
    "heading": "Read heading and match worksheet",
    "key": "Prepare shared answer key",
    "transcript": "Transcribe student answers",
    "grade": "Grade and validate answers",
    "sync": "Save evaluation to backend",
}


def reported_usage(path):
    totals = dict.fromkeys(TOKEN_FIELDS, 0)
    observed = False
    try:
        with path.open(encoding="utf-8", errors="replace") as events:
            for line in events:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                usage = event.get("usage") if event.get("type") == "turn.completed" else None
                if not isinstance(usage, dict):
                    continue
                if not all(type(usage.get(field)) is int and usage[field] >= 0
                           for field in ("input_tokens", "output_tokens")):
                    continue
                observed = True
                for field in TOKEN_FIELDS:
                    value = usage.get(field)
                    if type(value) is int and value >= 0:
                        totals[field] += value
    except OSError:
        return None
    return totals if observed else None


@dataclass
class Step:
    state: str = "done"
    model_called: bool = False
    events: Path | None = None


class BatchTelemetry:
    def __init__(self, path):
        self.path = path

    def prepare(self, model):
        """Pin the first selection and close any incomplete steps from an interrupted run."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS steps (
                    id INTEGER PRIMARY KEY, stage TEXT NOT NULL, submission_id TEXT,
                    worksheet_id TEXT, detail TEXT, state TEXT NOT NULL,
                    started REAL NOT NULL, elapsed REAL,
                    model_called INTEGER NOT NULL DEFAULT 0,
                    input_tokens INTEGER, cached_input_tokens INTEGER, output_tokens INTEGER
                );
            """)
            db.execute("INSERT OR IGNORE INTO settings VALUES ('model', ?)", (model or "",))
            chosen = db.execute("SELECT value FROM settings WHERE name='model'").fetchone()[0] or None
            if model and model != chosen:
                raise ValueError(f"This batch is already pinned to {chosen or 'the Codex default'}. Use Resume to continue.")
            db.execute("UPDATE steps SET state='interrupted' WHERE state='running'")
        return chosen

    def snapshot(self):
        if not self.path.is_file():
            return None, []
        try:
            with closing(sqlite3.connect(self.path, timeout=0.05)) as db:
                db.row_factory = sqlite3.Row
                model = db.execute("SELECT value FROM settings WHERE name='model'").fetchone()
                rows = [dict(row) for row in db.execute("SELECT * FROM steps ORDER BY id")]
            return (model[0] if model else None), rows
        except sqlite3.OperationalError:
            # A writer may be creating or updating the trace on another thread.
            return None, []


@contextmanager
def track(trace, stage, *, submission_id=None, worksheet_id=None, detail=None):
    step = Step()
    if trace is None:
        yield step
        return
    started = time.monotonic()
    with closing(sqlite3.connect(trace.path)) as db, db:
        sid = db.execute(
            "INSERT INTO steps (stage,submission_id,worksheet_id,detail,state,started) VALUES (?,?,?,?,?,?)",
            (stage, submission_id, worksheet_id, detail, "running", time.time()),
        ).lastrowid
    try:
        yield step
    except BaseException as error:
        step.state = "failed" if isinstance(error, Exception) else "interrupted"
        raise
    finally:
        elapsed = time.monotonic() - started
        usage = reported_usage(step.events) if step.events else None
        tokens = tuple(usage[field] if usage else None for field in TOKEN_FIELDS)
        with closing(sqlite3.connect(trace.path)) as db, db:
            db.execute("""
                UPDATE steps SET state=?, elapsed=?, model_called=?,
                                 input_tokens=?, cached_input_tokens=?, output_tokens=?
                WHERE id=?
            """, (step.state, elapsed, step.model_called, *tokens, sid))
