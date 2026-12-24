"""Run a local, resumable batch of worksheet submissions."""

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time

from app_paths import KEY_CACHE, PACKAGED, RESOURCE_ROOT, packaged_worker
from grade_worksheet import prepare_key, prepare_normalized_key, validate_key, validate_scores
from batch_telemetry import track


MAX_ATTEMPTS = 3


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_manifest(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data["submissions"]
    if not items:
        raise ValueError("Manifest must contain at least one submission.")
    seen = set()
    for item in items:
        for name in ("submission_id", "worksheet_id"):
            if not re.fullmatch(r"[A-Za-z0-9_-]+", item[name]):
                raise ValueError(f"Invalid {name}: {item[name]}")
        if item["submission_id"] in seen:
            raise ValueError(f"Duplicate submission: {item['submission_id']}")
        seen.add(item["submission_id"])
        item["key_pdf"] = str((path.parent / item["key_pdf"]).resolve())
        item["pages"] = [str((path.parent / page).resolve()) for page in item["pages"]]
        item["rotate"] = item.get("rotate", [0] * len(item["pages"]))
        if not item["pages"] or len(item["rotate"]) != len(item["pages"]):
            raise ValueError(f"Invalid page list or rotations: {item['submission_id']}")
        if any(angle not in (0, 90, 180, 270) for angle in item["rotate"]):
            raise ValueError(f"Invalid rotation: {item['submission_id']}")
    return data


@contextmanager
def batch_lock(path):
    # OS file locks release automatically if the batch process crashes.
    with path.open("a+b") as lock:
        lock.seek(0, 2)
        if lock.tell() == 0:
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        if sys.platform == "win32":
            import msvcrt
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError("This batch is already running.") from exc
        else:
            import fcntl
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeError("This batch is already running.") from exc
        try:
            yield
        finally:
            lock.seek(0)
            if sys.platform == "win32":
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def open_checkpoint(job_dir, manifest):
    db = sqlite3.connect(job_dir / "batch.sqlite3")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS batch_metadata (
            name TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS submissions (
            submission_id TEXT PRIMARY KEY,
            worksheet_id TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('PENDING','QUEUED','EVALUATED','FAILED')),
            attempts INTEGER NOT NULL DEFAULT 0,
            key_hash TEXT,
            input_hash TEXT,
            key_path TEXT,
            result_path TEXT,
            score REAL,
            max_score REAL,
            review_required INTEGER,
            failure_code TEXT,
            error TEXT,
            updated_at TEXT NOT NULL
        );
    """)
    serialized = json.dumps(manifest, sort_keys=True, ensure_ascii=False)
    existing = db.execute("SELECT value FROM batch_metadata WHERE name='manifest'").fetchone()
    with db:
        if existing is None:
            db.execute("INSERT INTO batch_metadata VALUES ('manifest', ?)", (serialized,))
            db.execute("INSERT INTO batch_metadata VALUES ('created_at', ?)", (stamp(),))
            db.executemany(
                "INSERT INTO submissions(submission_id,worksheet_id,state,updated_at) VALUES (?,?, 'PENDING', ?)",
                [(item["submission_id"], item["worksheet_id"], stamp()) for item in manifest["submissions"]],
            )
        elif existing["value"] != serialized:
            raise ValueError("Manifest differs from the saved batch. Use a new batch output directory.")
    return db


def progress(db):
    counts = dict(db.execute("SELECT state, COUNT(*) FROM submissions GROUP BY state").fetchall())
    total = sum(counts.values())
    print(f"Progress {counts.get('EVALUATED', 0)}/{total} evaluated | "
          f"{counts.get('QUEUED', 0)} queued | {counts.get('PENDING', 0)} pending | "
          f"{counts.get('FAILED', 0)} failed", flush=True)


def fail(db, submission_id, code, error):
    with db:
        db.execute(
            "UPDATE submissions SET state='FAILED',failure_code=?,error=?,updated_at=? WHERE submission_id=?",
            (code, str(error)[:2000], stamp(), submission_id),
        )
    print(f"{submission_id}: FAILED ({code}) {error}", flush=True)


def commit_result(db, submission_id, result_path, result):
    with db:
        db.execute(
            """UPDATE submissions SET state='EVALUATED',result_path=?,score=?,max_score=?,
               review_required=?,failure_code=NULL,error=NULL,updated_at=? WHERE submission_id=?""",
            (str(result_path), result["score"], result["max_score"], int(result["status"] == "needs_review"),
             stamp(), submission_id),
        )
    print(f"{submission_id}: {result['score']}/{result['max_score']} ({result['status']})", flush=True)


def read_completed(attempt_dir, key_hash, pinned_key):
    result_path = attempt_dir / "evaluation.json"
    marker = attempt_dir / "key-sha256.txt"
    if not marker.is_file() or not result_path.is_file():
        raise ValueError("No completed grade artifact.")
    if marker.read_text(encoding="utf-8").strip() != key_hash:
        raise ValueError("Evaluation was generated with a different PDF.")
    evaluation = json.loads(result_path.read_text(encoding="utf-8"))
    key = json.loads(pinned_key.read_text(encoding="utf-8"))
    validate_scores(evaluation, key)
    return result_path, evaluation


def preflight(db, items, job_dir, timeout, *, model=None, trace=None, lookup_key=None):
    prepared = {}
    for item in items:
        sid = item["submission_id"]
        row = db.execute("SELECT * FROM submissions WHERE submission_id=?", (sid,)).fetchone()
        if row["state"] in ("EVALUATED", "FAILED"):
            continue
        key_pdf = Path(item["key_pdf"])
        if not key_pdf.is_file():
            fail(db, sid, "MISSING_KEY", key_pdf)
            continue
        try:
            key_hash = file_hash(key_pdf)
            input_hash = hashlib.sha256(
                json.dumps([file_hash(Path(page)) for page in item["pages"]]).encode()
            ).hexdigest()
        except OSError as exc:
            fail(db, sid, "MISSING_INPUT", exc)
            continue
        if ((row["key_hash"] and row["key_hash"] != key_hash)
                or (row["input_hash"] and row["input_hash"] != input_hash)):
            fail(db, sid, "INPUT_CHANGED", "A pinned key or image changed during this batch.")
            continue
        group = (item["worksheet_id"], key_hash)
        if group not in prepared:
            group_dir = job_dir / "keys" / item["worksheet_id"] / key_hash
            group_dir.mkdir(parents=True, exist_ok=True)
            pinned_key = group_dir / "normalized-key.json"
            try:
                with track(trace, "key", worksheet_id=group[0], detail=f"Check PDF · {key_pdf.name}"):
                    digest, key_pages = prepare_key(key_pdf, KEY_CACHE)
                    if digest != key_hash:
                        raise ValueError("PDF changed during preflight.")
                if pinned_key.exists():
                    with track(trace, "key", worksheet_id=group[0], detail=f"Pinned rubric · {key_pdf.name}") as step:
                        validate_key(json.loads(pinned_key.read_text(encoding="utf-8")), len(key_pages))
                        step.state = "reused"
                    print(f"Key {item['worksheet_id']}: pinned key reused", flush=True)
                else:
                    for attempt in range(1, MAX_ATTEMPTS + 1):
                        try:
                            with track(trace, "key", worksheet_id=group[0],
                                       detail=f"Attempt {attempt} · {key_pdf.name}") as step:
                                registered = lookup_key(*group) if lookup_key else None
                                prepare_normalized_key(key_pages, group_dir, timeout, model=model, step=step,
                                                       registered_key=registered)
                            break
                        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                            if attempt == MAX_ATTEMPTS:
                                raise
                            print(f"Key {item['worksheet_id']}: preparation retry {attempt}", flush=True)
                            time.sleep(2 ** attempt)
                    print(f"Key {item['worksheet_id']}: preflight complete", flush=True)
                prepared[group] = (pinned_key, None)
            except Exception as exc:
                prepared[group] = (None, str(exc))
        pinned_key, error = prepared[group]
        if error:
            fail(db, sid, "KEY_PREPARATION_FAILED", error)
            continue
        with db:
            db.execute(
                """UPDATE submissions SET state='QUEUED',key_hash=?,input_hash=?,key_path=?,
                   failure_code=NULL,error=NULL,updated_at=? WHERE submission_id=?""",
                (key_hash, input_hash, str(pinned_key), stamp(), sid),
            )
        if row["attempts"]:
            # A crash may occur after the child writes a completed artifact but before the checkpoint commits.
            attempt_dir = job_dir / "submissions" / sid / f"attempt-{row['attempts']}"
            try:
                path, result = read_completed(attempt_dir, key_hash, pinned_key)
            except (OSError, ValueError, KeyError):
                if row["attempts"] >= MAX_ATTEMPTS:
                    fail(db, sid, "RETRIES_EXHAUSTED", "Incomplete final attempt found during resume.")
            else:
                print(f"{sid}: recovered durable completed artifact", flush=True)
                commit_result(db, sid, path, result)


def run_attempt(item, row, attempt_dir, timeout, guidance_file=None, *, model=None, trace=None):
    attempt_dir.mkdir(parents=True, exist_ok=True)
    if file_hash(Path(item["key_pdf"])) != row["key_hash"]:
        raise ValueError("Answer-key PDF changed after preflight.")
    input_hash = hashlib.sha256(
        json.dumps([file_hash(Path(page)) for page in item["pages"]]).encode()
    ).hexdigest()
    if input_hash != row["input_hash"]:
        raise ValueError("Student pages changed after preflight.")
    if PACKAGED:
        command = [str(packaged_worker())]
    else:
        python = Path(sys.executable)
        if python.name.lower() == "pythonw.exe":
            python = python.with_name("python.exe")
        command = [str(python), "-u", str(RESOURCE_ROOT / "grade_worksheet.py")]
    command.extend([
        "--key", item["key_pdf"], "--key-mode", "normalized",
        "--normalized-key-file", row["key_path"], "--pages", *item["pages"],
        "--rotate", *map(str, item["rotate"]),
        "--output", str(attempt_dir), "--timeout", str(timeout),
    ])
    if guidance_file is not None:
        command.extend(["--guidance-file", str(guidance_file)])
    if model:
        command.extend(["--model", model])
    if trace is not None:
        command.extend(["--progress-db", str(trace.path), "--submission-id", item["submission_id"]])
    with (attempt_dir / "runner.log").open("w", encoding="utf-8") as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT,
                                timeout=2 * timeout + 60, check=False, cwd=RESOURCE_ROOT,
                                creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)
                                if sys.platform == "win32" else 0,
                                start_new_session=sys.platform != "win32")
    if result.returncode:
        log_path = attempt_dir / "runner.log"
        lines = [line.strip() for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
        reason = lines[-1][:1000] if lines else "No error output was captured"
        raise RuntimeError(f"Grader exited {result.returncode}: {reason}. See {log_path}")
    return read_completed(attempt_dir, row["key_hash"], Path(row["key_path"]))


def execute(db, items, job_dir, workers, timeout, run_worker=None):
    by_id = {item["submission_id"]: item for item in items}
    run_worker = run_worker or run_attempt
    active = {}
    retry_after = {}
    stopping = False
    pause_request = job_dir / "pause.request"
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while True:
            try:
                if pause_request.exists():
                    pause_request.unlink(missing_ok=True)
                    stopping = True
                    print("Pause requested. Waiting for active attempts; queued copies remain resumable.", flush=True)
                if not stopping:
                    available = [
                        row for row in db.execute("SELECT * FROM submissions WHERE state='QUEUED' ORDER BY rowid")
                        if row["submission_id"] not in active.values()
                        and retry_after.get(row["submission_id"], 0) <= time.monotonic()
                    ][:max(0, workers - len(active))]
                    for row in available:
                        sid, attempt = row["submission_id"], row["attempts"] + 1
                        retry_after.pop(sid, None)
                        if attempt > MAX_ATTEMPTS:
                            fail(db, sid, "RETRIES_EXHAUSTED", "Attempt limit reached.")
                            continue
                        with db:
                            db.execute("UPDATE submissions SET attempts=?,updated_at=? WHERE submission_id=?",
                                       (attempt, stamp(), sid))
                        attempt_dir = job_dir / "submissions" / sid / f"attempt-{attempt}"
                        print(f"{sid}: starting attempt {attempt}/{MAX_ATTEMPTS}", flush=True)
                        active[pool.submit(run_worker, by_id[sid], dict(row), attempt_dir, timeout)] = sid
                if not active:
                    if retry_after and not stopping:
                        time.sleep(0.25)
                        continue
                    break
                completed, _ = wait(active, timeout=0.5, return_when=FIRST_COMPLETED)
                for future in completed:
                    sid = active.pop(future)
                    try:
                        path, result = future.result()
                    except Exception as exc:
                        attempts = db.execute("SELECT attempts FROM submissions WHERE submission_id=?", (sid,)).fetchone()[0]
                        if attempts == MAX_ATTEMPTS:
                            fail(db, sid, "EVALUATION_FAILED", exc)
                        else:
                            with db:
                                db.execute(
                                    "UPDATE submissions SET error=?,updated_at=? WHERE submission_id=?",
                                    (str(exc)[:2000], stamp(), sid),
                                )
                            print(f"{sid}: retry queued after {exc}", flush=True)
                            retry_after[sid] = time.monotonic() + 2 ** attempts
                    else:
                        commit_result(db, sid, path, result)
                    progress(db)
            except KeyboardInterrupt:
                stopping = True
                print("Pause requested. Waiting for active attempts; queued copies remain resumable.", flush=True)


def write_summary(db, job_dir, elapsed):
    rows = [dict(row) for row in db.execute(
        """SELECT submission_id,worksheet_id,state,attempts,score,max_score,review_required,
           result_path,failure_code,error,updated_at FROM submissions ORDER BY rowid"""
    )]
    summary = {
        "updated_at": stamp(),
        "elapsed_seconds_this_run": round(elapsed, 1),
        "counts": {state: sum(row["state"] == state for row in rows)
                   for state in ("PENDING", "QUEUED", "EVALUATED", "FAILED")},
        "submissions": rows,
    }
    temporary = job_dir / "summary.tmp"
    temporary.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(job_dir / "summary.json")
    progress(db)
    print(f"Summary: {job_dir / 'summary.json'}", flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pause", action="store_true", help="Request a graceful pause of an existing batch")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=240, help="Timeout per Codex invocation")
    args = parser.parse_args()
    if args.workers < 1 or args.timeout < 1:
        parser.error("Workers and timeout must be positive.")
    job_dir = args.output.resolve()
    if args.pause:
        if not (job_dir / "batch.sqlite3").is_file():
            parser.error("The requested batch does not exist.")
        (job_dir / "pause.request").touch()
        print("Pause requested.", flush=True)
        return
    if args.manifest is None:
        parser.error("--manifest is required when running or resuming a batch")
    manifest = load_manifest(args.manifest.resolve())
    job_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with batch_lock(job_dir / "batch.lock"):
        db = open_checkpoint(job_dir, manifest)
        try:
            progress(db)
            preflight(db, manifest["submissions"], job_dir, args.timeout)
            execute(db, manifest["submissions"], job_dir, args.workers, args.timeout)
        finally:
            write_summary(db, job_dir, time.monotonic() - started)
            db.close()


if __name__ == "__main__":
    main()
