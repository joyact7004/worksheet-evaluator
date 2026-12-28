"""Desktop-side REST adapter for the existing local worksheet batch runner."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from getpass import getpass
import hashlib
import json
from pathlib import Path
import re
import threading
import time
import tempfile
import unicodedata

import httpx

import batch_runner as runner
from app_paths import KEY_CACHE, KEY_FOLDER
from batch_telemetry import BatchTelemetry, TRACE_FILE, track
from benchmark_report import write_batch_report
from grade_worksheet import key_parser_version, prepare_key, prepare_normalized_key, resolve_local_tool
from read_worksheet_heading import read_heading
from evaluation_log import record_evaluation_event


class ApiError(RuntimeError):
    def __init__(self, message, *, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def discover_keys(registry, root=KEY_FOLDER):
    """Combine manually mapped keys with PDFs organized by class, subject and chapter."""
    result = {**registry, "worksheets": dict(registry.get("worksheets", {}))}
    existing_hashes = {}
    for wid, path in result["worksheets"].items():
        if Path(path).is_file():
            existing_hashes.setdefault(runner.file_hash(Path(path)), []).append(wid)
    if not root.exists():
        return result
    for pdf in sorted(root.rglob("*.pdf")):
        relative = pdf.relative_to(root)
        if len(relative.parts) != 4:
            continue
        current_ids = [wid for wid, path in result["worksheets"].items()
                       if Path(path).resolve() == pdf.resolve()]
        if current_ids:
            continue
        digest = runner.file_hash(pdf)
        known = existing_hashes.get(digest, [])
        if len(known) == 1 and not Path(result["worksheets"][known[0]]).resolve().is_relative_to(root.resolve()):
            # Prefer the managed copy while keeping IDs already stored in the database.
            result["worksheets"][known[0]] = str(pdf.resolve())
            continue
        if known:
            identity = hashlib.sha256(relative.as_posix().casefold().encode("utf-8")).hexdigest()[:20]
            result["worksheets"][f"local-{identity}"] = str(pdf.resolve())
            continue
        identity = hashlib.sha256(relative.as_posix().casefold().encode("utf-8")).hexdigest()[:20]
        result["worksheets"][f"local-{identity}"] = str(pdf.resolve())
    return result


class BackendClient:
    def __init__(self, base_url, email, password):
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=30)
        token = self.request("POST", "/auth/login", json={"email": email, "password": password})["access_token"]
        self.http.headers["Authorization"] = "Bearer " + token

    def request(self, method, path, *, transient_retries=0, **kwargs):
        for attempt in range(transient_retries + 1):
            try:
                response = self.http.request(method, path, **kwargs)
            except httpx.HTTPError as exc:
                if attempt == transient_retries:
                    raise ApiError(f"{method} {path}: {type(exc).__name__}") from exc
                record_evaluation_event("api_retry", detail=f"{method} {path}: {type(exc).__name__}", attempt=attempt + 1)
            else:
                if response.status_code not in (500, 502, 503, 504) or attempt == transient_retries:
                    break
                record_evaluation_event("api_retry", detail=f"{method} {path}: HTTP {response.status_code}", attempt=attempt + 1)
            time.sleep(2 ** attempt)
        if response.is_error:
            try:
                detail = response.json().get("detail", "")
            except (ValueError, AttributeError):
                detail = ""
            if isinstance(detail, list):
                detail = ". ".join(
                    str(item.get("msg", "Invalid input")) for item in detail if isinstance(item, dict)
                )
            raise ApiError(f"{method} {path}: HTTP {response.status_code} {detail}",
                           status_code=response.status_code)
        return response.json() if response.content else None

    def close(self):
        self.http.close()


def write_json(path, value):
    staging = path.with_suffix(".tmp")
    staging.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    staging.replace(path)


def load_registry(path):
    registry = json.loads(path.read_text(encoding="utf-8"))
    for worksheet_id, pdf in registry["worksheets"].items():
        registry["worksheets"][worksheet_id] = str((path.parent / pdf).resolve())
    return registry


def download_page(url, destination):
    if destination.exists() and destination.stat().st_size:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.with_suffix(".part")
    try:
        with httpx.stream("GET", url, timeout=60, follow_redirects=True) as response:
            if response.status_code != 200:
                raise ApiError(f"Page download returned HTTP {response.status_code}")
            with staging.open("wb") as stream:
                for chunk in response.iter_bytes():
                    stream.write(chunk)
        if not staging.stat().st_size:
            raise ApiError("Downloaded page is empty")
        staging.replace(destination)
    except httpx.HTTPError as exc:
        raise ApiError(f"Page download failed: {type(exc).__name__}") from exc
    finally:
        staging.unlink(missing_ok=True)


def chapter_test_text(value):
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = " ".join(re.findall(r"[a-z0-9]+", value))
    value = re.sub(r"\b(?:maths|mathematics)\b", "math", value)
    return re.sub(r"\bpart ii\b", "part 2", value)


def matching_keys(heading, candidates):
    if not heading["worksheet_number"].strip():
        if chapter_test_text(heading["worksheet_title"]) != "chapter end test":
            return []
        grade = re.search(r"\b(?:class|grade)\s*(\d+)\b", heading["class_label"], re.I)
        subject = chapter_test_text(heading["subject"])
        chapter = chapter_test_text(heading["chapter"])
        if not grade or not subject or not re.fullmatch(r"chapter\s*\d+(?: .+)?", chapter):
            return []
        # Match the whole subject between class and chapter: Science and Social Science
        # can share a grade and chapter number. Include the chapter name when supplied.
        chapter = re.sub(r"^chapter\s*", "chapter ", chapter)
        expected = re.compile(r"\b(?:class|grade)\s*" + grade[1] + " " + re.escape(subject)
                              + " " + re.escape(chapter) + r"\b")
        matches = []
        for wid, key_title in candidates.items():
            key = chapter_test_text(key_title)
            if (re.search(r"\bchapter end test\b", key) and expected.search(key)
                    and not re.search(r"\bworksheet\s*\d+\b", key)):
                matches.append(wid)
        return matches

    normalize = lambda value: re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()
    title = normalize(heading["worksheet_title"])
    subject = normalize(heading["subject"])
    number = normalize(heading["worksheet_number"])
    heading_class = re.search(r"\b(?:class|grade)\s*(\d+)\b", heading["class_label"], re.IGNORECASE)
    chapter = re.search(r"\bchapter\s*(\d+)\b", heading["chapter"], re.IGNORECASE)
    return [wid for wid, key_title in candidates.items()
            if title and subject and number and title in normalize(key_title)
            and subject in normalize(key_title)
            and re.search(r"\bworksheet\s+" + re.escape(number) + r"\b", normalize(key_title))
            and (not heading_class or not re.search(r"\bclass\s*(\d+)\b", key_title, re.IGNORECASE)
                 or heading_class.group(1) == re.search(r"\bclass\s*(\d+)\b", key_title, re.IGNORECASE).group(1))
            and (not chapter or not re.search(r"\bchapter\s*(\d+)\b", key_title, re.IGNORECASE)
                 or chapter.group(1) == re.search(r"\bchapter\s*(\d+)\b", key_title, re.IGNORECASE).group(1))]


def identify_pending(client, batch, registry, job_dir, timeout, *, model=None, trace=None, lookup_key=None):
    candidates = {}
    for wid, pdf in registry["worksheets"].items():
        if not Path(pdf).is_file():
            continue
        try:
            with tempfile.TemporaryDirectory(prefix="key-identify-") as tmp, \
                    track(trace, "key", worksheet_id=wid, detail=f"Candidate · {Path(pdf).name}") as step:
                digest, pages = prepare_key(Path(pdf), KEY_CACHE)
                registered = lookup_key(wid, digest) if lookup_key else None
                key = prepare_normalized_key(pages, Path(tmp), timeout, model=model, step=step,
                                             registered_key=registered)
            candidates[wid] = key["worksheet_title"]
        except (OSError, RuntimeError, ValueError) as exc:
            record_evaluation_event("answer_key_preparation_failed", batch_id=batch["batch"]["id"],
                                    detail=exc, worksheet_id=wid, error_type=type(exc).__name__)
            print(f"Could not prepare answer key {Path(pdf).name}: {exc}", flush=True)
    for item in batch["items"]:
        if not needs_heading(item):
            continue
        sid = item["submission_id"]
        endpoint = f"/admin/batches/{batch['batch']['id']}/items/{sid}"
        lease = client.request("POST", endpoint + "/claim", transient_retries=2,
                               json={"worker_id": f"local-{batch['batch']['id']}-{sid}"})
        try:
            with track(trace, "download", submission_id=sid, detail="Heading pages"):
                pages = []
                for page in lease["pages"]:
                    path = job_dir / "downloads" / sid / f"page-{page['page_number']}.img"
                    download_page(page["url"], path)
                    pages.append(path)
            with track(trace, "heading", submission_id=sid) as step:
                heading_dir = job_dir / "headings" / sid
                heading_file = heading_dir / "heading-v2.json"
                if heading_file.exists():
                    heading = json.loads(heading_file.read_text(encoding="utf-8"))
                    step.state = "reused"
                else:
                    heading = read_heading(pages, heading_dir, timeout, model=model, step=step)
                if item.get("guest"):
                    identity = client.request("PUT", endpoint + "/identification", json={
                        "lease_token": lease["lease_token"], "student_name": heading["student_name"][:150],
                        "class_label": heading["class_label"][:150], "section": heading["section"][:80],
                    })
                    item = {**item, **identity}
                selected_class = re.search(r"\b(?:class|grade)\s*(\d+)\b", item["class_name"], re.IGNORECASE)
                heading_class = re.search(r"\b(?:class|grade)\s*(\d+)\b", heading["class_label"], re.IGNORECASE)
                if not item.get("guest") and selected_class and heading_class and selected_class.group(1) != heading_class.group(1):
                    raise ValueError("Selected class does not match worksheet heading")
                matches = matching_keys(heading, candidates)
                if len(matches) != 1:
                    raise ValueError("Worksheet heading did not match exactly one configured answer key")
                client.request("PUT", endpoint + "/identification", json={
                    "lease_token": lease["lease_token"], "worksheet_id": matches[0],
                    "subject": heading["subject"], "worksheet_title": heading["worksheet_title"],
                })
                print(f"{sid}: identified as {matches[0]}", flush=True)
        except (ValueError, OSError, RuntimeError, ApiError) as exc:
            record_evaluation_event("identification_failed", batch_id=batch["batch"]["id"], submission_id=sid,
                                    detail=exc, error_type=type(exc).__name__)
            client.request("POST", endpoint + "/fail", json={
                "lease_token": lease["lease_token"], "failure_code": "IDENTIFICATION_FAILED", "error": str(exc)[:2000],
            })
            print(f"{sid}: identification requires admin review: {exc}", flush=True)
    return client.request("GET", f"/admin/batches/{batch['batch']['id']}")


def needs_heading(item):
    return item["state"] == "QUEUED" and item["worksheet_id"] == "UNIDENTIFIED"


def make_manifest(batch, registry, job_dir, *, trace=None):
    path = job_dir / "api-manifest.json"
    bid = batch["batch"]["id"]
    if path.exists():
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if manifest["batch_id"] != bid:
            raise ValueError("The output directory belongs to a different API batch")
    else:
        items = []
        extensions = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
        for remote in batch["items"]:
            if remote["state"] != "QUEUED":
                continue
            sid, wid = remote["submission_id"], remote["worksheet_id"]
            if not re.fullmatch(r"[A-Za-z0-9_-]+", sid):
                raise ValueError("Invalid remote submission identifier")
            # Local directory and manifest identifiers are restricted by the runner.
            if not re.fullmatch(r"[A-Za-z0-9_-]+", wid):
                raise ValueError(f"Worksheet ID cannot be represented by the local runner: {wid}")
            pages = [
                str(job_dir / "downloads" / sid / f"page-{p['page_number']}.{extensions[p['content_type']]}")
                for p in remote["pages"]
            ]
            items.append({"submission_id": sid, "worksheet_id": wid,
                          "key_pdf": registry["worksheets"].get(wid, str(job_dir / "missing-key" / f"{wid}.pdf")),
                          "pages": pages, "rotate": registry.get("rotations", {}).get(sid, [0] * len(pages))})
        manifest = {"batch_id": bid, "submissions": items}
        write_json(path, manifest)
    by_id = {item["submission_id"]: item for item in manifest["submissions"]}
    for remote in batch["items"]:
        sid = remote["submission_id"]
        if remote["state"] != "QUEUED" or sid not in by_id:
            continue
        item = by_id[sid]
        if not Path(item["key_pdf"]).is_file():
            continue
        with track(trace, "download", submission_id=sid, detail="Grading pages"):
            for page, destination in zip(remote["pages"], item["pages"], strict=True):
                download_page(page["url"], Path(destination))
    return manifest


class RemoteBatch:
    def __init__(self, client, batch_id, model, trace):
        self.client = client
        self.batch_id = batch_id
        self.model = model
        self.trace = trace
        self.key_ids = {}
        self.guidance_files = {}
        self.registered_keys = {}

    def endpoint(self, sid):
        return f"/admin/batches/{self.batch_id}/items/{sid}"

    def lookup_key(self, worksheet_id, pdf_hash):
        group = (worksheet_id, pdf_hash)
        if group not in self.registered_keys:
            try:
                response = self.client.request("GET", "/admin/parsed-keys", transient_retries=2, params={
                    "worksheet_id": worksheet_id, "pdf_sha256": pdf_hash, "parser_version": key_parser_version(),
                })
            except ApiError as error:
                if error.status_code != 404:
                    raise
                self.registered_keys[group] = None
            else:
                self.registered_keys[group] = response["key"]
        return self.registered_keys[group]

    def register_keys(self, db):
        version = key_parser_version()
        for row in db.execute("SELECT * FROM submissions WHERE key_path IS NOT NULL AND state IN ('QUEUED','EVALUATED')"):
            group = (row["worksheet_id"], row["key_hash"])
            if group in self.key_ids:
                continue
            key = json.loads(Path(row["key_path"]).read_text(encoding="utf-8"))
            response = self.client.request("POST", "/admin/parsed-keys", json={
                "worksheet_id": row["worksheet_id"], "pdf_sha256": row["key_hash"],
                "parser_version": version, "key": key,
            })
            self.key_ids[group] = response["parsed_key_id"]
            print(f"Backend rubric registered: {row['worksheet_id']}", flush=True)

    def claim(self, sid):
        return self.client.request("POST", self.endpoint(sid) + "/claim", transient_retries=2,
                                   json={"worker_id": f"local-{self.batch_id}-{sid}"})

    def prepare_guidance(self, db, batch, job_dir):
        classes = {item["submission_id"]: item["class_id"] for item in batch["items"]}
        snapshots = {}
        directory = job_dir / "grading-guidance"
        directory.mkdir(exist_ok=True)
        for row in db.execute("SELECT * FROM submissions WHERE state='QUEUED'"):
            sid = row["submission_id"]
            key_id = self.key_ids[(row["worksheet_id"], row["key_hash"])]
            group = (classes[sid], key_id)
            if group not in snapshots:
                snapshot = self.client.request("POST", f"/admin/batches/{self.batch_id}/grading-guidance",
                                               json={"class_id": group[0], "parsed_key_id": group[1]})
                path = directory / f"{snapshot['snapshot_id']}.json"
                if path.exists() and json.loads(path.read_text(encoding="utf-8")) != snapshot:
                    raise RuntimeError("Pinned grading guidance changed during the batch")
                write_json(path, snapshot)
                snapshots[group] = path
                print(f"{row['worksheet_id']}: {len(snapshot['rules'])} teacher guidance rules pinned", flush=True)
            self.guidance_files[sid] = snapshots[group]

    @contextmanager
    def heartbeat(self, sid, lease):
        stopped = threading.Event()
        seconds = (datetime.fromisoformat(lease["expires_at"]) - datetime.now(timezone.utc)).total_seconds()
        interval = max(1, min(60, seconds / 3))

        def renew():
            while not stopped.wait(interval):
                try:
                    self.client.request("POST", self.endpoint(sid)+"/renew", json={"lease_token": lease["lease_token"]})
                except ApiError as exc:
                    print(f"{sid}: lease renewal pending: {exc}", flush=True)

        thread = threading.Thread(target=renew, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stopped.set()
            thread.join()

    def commit(self, sid, row, lease, evaluation, result_path):
        payload = {
            "lease_token": lease["lease_token"],
            "parsed_key_id": self.key_ids[(row["worksheet_id"], row["key_hash"])],
            "evaluation": evaluation,
        }
        context_path = Path(result_path).parent / "grading-context.json"
        if context_path.exists():
            context = json.loads(context_path.read_text(encoding="utf-8"))
            payload.update(guidance_snapshot_id=context["snapshot_id"], guidance_rules_hash=context["rules_hash"],
                           grader_version=context["grader_version"])
        with track(self.trace, "sync", submission_id=sid, detail=result_path.parent.name.replace("attempt-", "Attempt ")):
            self.client.request("PUT", self.endpoint(sid)+"/evaluation", json=payload)

    def worker(self, item, row, attempt_dir, timeout):
        sid = item["submission_id"]
        try:
            lease = self.claim(sid)
            with self.heartbeat(sid, lease):
                path, result = runner.run_attempt(item, row, attempt_dir, timeout,
                                                  guidance_file=self.guidance_files[sid],
                                                  model=self.model, trace=self.trace)
            try:
                self.commit(sid, row, lease, result, path)
                print(f"{sid}: backend evaluation committed", flush=True)
            except ApiError as exc:
                # The complete local artifact is retained. Reconciliation resends it without another model call.
                record_evaluation_event("evaluation_sync_pending", batch_id=self.batch_id, submission_id=sid, detail=exc)
                print(f"{sid}: result saved locally; backend sync pending ({exc})", flush=True)
        except Exception as exc:
            record_evaluation_event("evaluation_attempt_failed", batch_id=self.batch_id, submission_id=sid,
                                    detail=exc, error_type=type(exc).__name__, attempt=attempt_dir.name)
            raise
        return path, result

    def reconcile(self, db):
        batch = self.client.request("GET", f"/admin/batches/{self.batch_id}")
        remote = {item["submission_id"]: item for item in batch["items"]}
        for row in db.execute("SELECT * FROM submissions WHERE state IN ('EVALUATED','FAILED')"):
            sid = row["submission_id"]
            if remote[sid]["state"] != "QUEUED":
                continue
            try:
                lease = self.claim(sid)
                if row["state"] == "EVALUATED":
                    evaluation = json.loads(Path(row["result_path"]).read_text(encoding="utf-8"))
                    self.commit(sid, row, lease, evaluation, row["result_path"])
                else:
                    self.client.request("POST", self.endpoint(sid)+"/fail", json={
                        "lease_token": lease["lease_token"], "failure_code": row["failure_code"] or "EVALUATION_FAILED",
                        "error": row["error"] or "",
                    })
                print(f"{sid}: backend state reconciled", flush=True)
            except (ApiError, OSError, ValueError) as exc:
                record_evaluation_event("backend_reconcile_failed", batch_id=self.batch_id, submission_id=sid, detail=exc)
                print(f"{sid}: backend sync remains pending: {exc}", flush=True)
        return self.client.request("GET", f"/admin/batches/{self.batch_id}")


def run_api_batch(client, batch_id, registry, job_dir, workers=2, timeout=240, *, model=None):
    record_evaluation_event("batch_started", batch_id=batch_id)
    try:
        job_dir = job_dir.resolve()
        job_dir.mkdir(parents=True, exist_ok=True)
        with runner.batch_lock(job_dir / "batch.lock"):
            trace = BatchTelemetry(job_dir / TRACE_FILE)
            model = trace.prepare(model)
            try:
                with track(trace, "run", detail=f"{workers} workers; {timeout}s timeout"):
                    result = _run_api_batch(client, batch_id, registry, job_dir, workers, timeout, model, trace)
            finally:
                try:
                    write_batch_report(job_dir)
                except Exception as exc:
                    # A reporting failure must not retry an evaluation or mask its outcome.
                    record_evaluation_event("benchmark_report_failed", batch_id=batch_id, detail=exc)
                    print(f"Benchmark report unavailable: {exc}", flush=True)
    except Exception as exc:
        record_evaluation_event("batch_failed", batch_id=batch_id, detail=exc, error_type=type(exc).__name__)
        raise
    for item in result["items"]:
        if item["state"] == "FAILED":
            record_evaluation_event("submission_failed", batch_id=batch_id, submission_id=item["submission_id"],
                                    detail=item.get("error"), failure_code=item.get("failure_code"))
    record_evaluation_event("batch_finished", batch_id=batch_id, status=result["batch"]["status"],
                            evaluated=sum(item["state"] == "EVALUATED" for item in result["items"]),
                            failed=sum(item["state"] == "FAILED" for item in result["items"]))
    return result


def _run_api_batch(client, batch_id, registry, job_dir, workers, timeout, model, trace):
    started = time.monotonic()
    remote = RemoteBatch(client, batch_id, model, trace)
    registry = discover_keys(registry)
    batch = client.request("GET", f"/admin/batches/{batch_id}")
    if any(needs_heading(item) for item in batch["items"]):
        resolve_local_tool("codex")
        batch = identify_pending(client, batch, registry, job_dir, timeout, model=model, trace=trace,
                                 lookup_key=remote.lookup_key)
    manifest = make_manifest(batch, registry, job_dir, trace=trace)
    if not manifest["submissions"]:
        return batch
    db = runner.open_checkpoint(job_dir, manifest)
    try:
        # If the backend committed before the local checkpoint, never regrade that item.
        with db:
            for item in batch["items"]:
                if item["state"] == "EVALUATED":
                    db.execute("""UPDATE submissions SET state='EVALUATED',score=?,max_score=?,updated_at=?
                                  WHERE submission_id=? AND state NOT IN ('EVALUATED','FAILED')""",
                               (item["ai_score"], item["max_score"], runner.stamp(), item["submission_id"]))
                elif item["state"] == "FAILED":
                    db.execute("""UPDATE submissions SET state='FAILED',failure_code=?,updated_at=?
                                  WHERE submission_id=? AND state NOT IN ('EVALUATED','FAILED')""",
                               (item["failure_code"], runner.stamp(), item["submission_id"]))
        runner.preflight(db, manifest["submissions"], job_dir, timeout, model=model, trace=trace,
                         lookup_key=remote.lookup_key)
        remote.register_keys(db)
        remote.prepare_guidance(db, batch, job_dir)
        if db.execute("SELECT 1 FROM submissions WHERE state='QUEUED' LIMIT 1").fetchone():
            resolve_local_tool("codex")
        runner.execute(db, manifest["submissions"], job_dir, workers, timeout, run_worker=remote.worker)
        final = remote.reconcile(db)
        write_json(job_dir / "backend-summary.json", final)
        return final
    finally:
        runner.write_summary(db, job_dir, time.monotonic() - started)
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--email", required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=240)
    parser.add_argument("--model", help="Codex model ID for a new batch")
    args = parser.parse_args()
    if args.workers < 1 or args.timeout < 1:
        parser.error("Workers and timeout must be positive")
    client = BackendClient(args.api, args.email, getpass("Admin password: "))
    try:
        result = run_api_batch(client, args.batch_id, load_registry(args.registry.resolve()),
                               args.output, args.workers, args.timeout, model=args.model)
        print(f"Backend batch: {result['batch']['status']}")
    finally:
        client.close()


if __name__ == "__main__":
    main()
