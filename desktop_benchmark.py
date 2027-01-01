"""Export a completed desktop batch, or benchmark its answer keys with fresh Codex calls."""

import argparse
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4

from batch_telemetry import BatchTelemetry, TRACE_FILE, track
from benchmark_report import INR_PER_USD, RATES, REFERENCE, metrics, token_cost


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def completed_copies(directory):
    with closing(sqlite3.connect((directory / "batch.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        copies = list(db.execute("SELECT * FROM submissions ORDER BY submission_id"))
    expected = {r["submission_id"] for r in read_json(directory / "api-manifest.json")["submissions"]}
    if not copies or {r["submission_id"] for r in copies} != expected or any(r["state"] != "EVALUATED" for r in copies):
        raise ValueError("The batch must have a final evaluation for every worksheet.")
    return copies


def measurement(rows, model):
    calls = [r for r in rows if r["model_called"]]
    m = metrics(calls)
    complete = bool(calls) and all(r["input_tokens"] is not None and r["output_tokens"] is not None for r in calls)
    price = model if model in RATES else REFERENCE
    return {
        "calls": len(calls), "observed": m["observed"],
        "seconds": m["seconds"] if m["measured"] == len(calls) else None,
        "input_tokens": m["inputs"] if complete else None, "cached_tokens": m["cached"] if complete else None,
        "output_tokens": m["outputs"] if complete else None,
        "estimated_usd": token_cost(m, RATES[price]) if complete else None,
        "price_model": price, "fx": INR_PER_USD,
    }


def save_pack(path, model, source, started, trials):
    pack = {"version": 1, "source": source, "model": model,
            "started": datetime.fromtimestamp(started, timezone.utc).isoformat(), "trials": trials}
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as file:
        json.dump(pack, file, ensure_ascii=False, allow_nan=False)
    Path(file.name).replace(path)
    return path


def export_completed(directory):
    directory = directory.resolve()
    copies = completed_copies(directory)
    model, steps = BatchTelemetry(directory / TRACE_FILE).snapshot()
    if not steps:
        raise ValueError("Desktop step telemetry is unavailable.")
    model = model or "default-unrecorded"
    trials = {"transcribe": [], "grade": []}
    for row in copies:
        sid = row["submission_id"]
        attempt = Path(row["result_path"]).parent
        # A batch can be moved between machines or drives after completion.
        attempt = directory / "submissions" / sid / attempt.name
        transcript = (attempt / "blind-transcript.txt").read_text(encoding="utf-8")
        context = read_json(attempt / "grading-context.json")
        for stage, local in [("transcribe", "transcript"), ("grade", "grade")]:
            calls = [s for s in steps if s["submission_id"] == sid and s["stage"] == local]
            entry = {"copies": [sid], "source_sha": row["key_hash"], "input_hash": row["input_hash"],
                     "metrics": measurement(calls, model), "output": transcript}
            if stage == "grade":
                entry.update(output=read_json(attempt / "evaluation.json"), transcript=transcript,
                             rubric=read_json(attempt / "normalized-key.json"), guidance=context.get("rules"),
                             version_hash=context.get("grader_version"))
            trials[stage].append(entry)
    return save_pack(directory / "lab-benchmark.json", model, directory.name, min(s["started"] for s in steps), trials)


def fresh_rubrics(directory, model, timeout):
    from grade_worksheet import prepare_key, prepare_normalized_key, key_parser_version

    directory = directory.resolve()
    groups = defaultdict(list)
    for row in completed_copies(directory):
        groups[row["key_hash"]].append(row)
    manifest = {r["submission_id"]: r for r in read_json(directory / "api-manifest.json")["submissions"]}
    pdfs = {}
    for digest, copies in groups.items():
        pdf = directory / "test-keys" / (digest + ".pdf")
        if not pdf.is_file():
            pdf = Path(manifest[copies[0]["submission_id"]]["key_pdf"])
            if not pdf.is_absolute():
                pdf = directory / pdf
        if not pdf.is_file() or sha256(pdf.read_bytes()).hexdigest() != digest:
            raise ValueError("The saved answer-key PDF is missing or differs from the evaluated version.")
        pdfs[digest] = pdf
    job = directory / "rubric-benchmarks" / uuid4().hex
    job.mkdir(parents=True)
    trace = BatchTelemetry(job / TRACE_FILE)
    trace.prepare(model)
    entries = []
    for index, (digest, copies) in enumerate(groups.items(), 1):
        dest = job / f"key-{index:02d}"
        dest.mkdir()
        # Isolate the parser cache as well as output, even when a teacher published this key.
        with TemporaryDirectory(prefix="alc-key-") as cache:
            actual, pages = prepare_key(pdfs[digest], Path(cache))
            if actual != digest:
                raise ValueError("The saved PDF differs from the evaluated key.")
            with track(trace, "key", worksheet_id=digest) as step:
                rubric = prepare_normalized_key(pages, dest, timeout, model=model, step=step)
        _, steps = trace.snapshot()
        calls = [s for s in steps if s["worksheet_id"] == digest]
        entries.append({"copies": [r["submission_id"] for r in copies], "source_sha": digest,
                        "version_hash": key_parser_version(), "output": rubric, "metrics": measurement(calls, model)})
    return save_pack(job / "lab-benchmark.json", model, job.name, min(s["started"] for s in steps), {"rubric": entries})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--fresh-rubrics", metavar="CODEX_MODEL", help="Make one fresh Codex call per distinct answer key")
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    print(fresh_rubrics(args.batch, args.fresh_rubrics, args.timeout) if args.fresh_rubrics else export_completed(args.batch))
