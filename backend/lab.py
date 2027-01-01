"""Manual worksheet experiments. Production decisions are never written here."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
from threading import Event, Thread
import time
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from . import lab_engine as engine
from . import school, rubric_metrics
from .models import ParsedKey
from .security import now


HERE = Path(__file__).parent
NO_STORE = {"Cache-Control": "no-store"}
LOG = logging.getLogger(__name__)


def row_or_404(row):
    if row is None:
        raise HTTPException(404, "Lab resource not found")
    return dict(row)


def registry(conn, center):
    sources = {r["sha"]: {**dict(r), "versions": []} for r in conn.execute(
        "SELECT sha,title,page_count FROM lab_sources WHERE center_id=? ORDER BY title", (center,)).fetchall()}
    # A center can see a registered key it has graded with, or supplied the exact PDF for.
    rows = conn.execute("""SELECT k.id,k.pdf_sha256,k.parser_version,k.key_hash,k.key_json FROM parsed_keys k
        WHERE EXISTS (SELECT 1 FROM evaluations e JOIN submissions s ON s.id=e.submission_id
                      WHERE e.parsed_key_id=k.id AND s.center_id=?)
           OR (substr(k.worksheet_id,1,7)<>'school-' AND EXISTS (SELECT 1 FROM lab_sources l WHERE l.sha=k.pdf_sha256 AND l.center_id=?))
           OR EXISTS (SELECT 1 FROM school_test_versions v JOIN school_tests t ON t.id=v.test_id
                      JOIN school_courses c ON c.id=t.course_id JOIN school_sections s ON s.class_id=c.class_id
                      WHERE v.key_id=k.id AND s.center_id=?)
        ORDER BY CASE WHEN substr(k.worksheet_id,1,7)='school-' THEN 1 ELSE 0 END,
                 k.created_at DESC""", (center, center, center)).fetchall()
    for r in rows:
        src = sources.setdefault(r["pdf_sha256"], {"sha": r["pdf_sha256"], "title": "", "page_count": 0,
                                                   "versions": []})
        title = json.loads(r["key_json"])["worksheet_title"]
        if not src["versions"]:
            src["title"] = title
        src["versions"].append({"id": r["id"], "label": "Registered · " + r["parser_version"],
                                "hash": r["key_hash"]})
    return sources


def run_row(conn, rid, user, *, lock=False):
    query = "SELECT * FROM lab_runs WHERE id=? AND user_id=? AND center_id=?"
    return row_or_404((conn.lock_row if lock else conn.execute)(query, (rid, user["id"], user["center_id"])).fetchone())


def public_attempt(row):
    data = dict(row)
    for k in ("input_json", "output_json", "usage_json"):
        data[k[:-5]] = json.loads(data.pop(k) or "null")
    output = data["output"]
    if data["model"] == "Local roll OCR" and isinstance(output, dict) and output.get("identity_state") == "review" and "ocr_error" not in output:
        diagnostic = school.identity_result({**output, "ocr_code":None, "ocr_attempt_id":None})
        output["ocr_error"] = diagnostic["ocr_error"]
    # Only stable source identifiers and model inputs relevant to comparing versions go to the UI.
    ctx = data["input"]
    data["input"] = {k: ctx[k] for k in ("crop_percent", "page_count", "rubric_ref", "transcript_ref",
                                          "prompt_hash", "image_version", "guidance_hash", "source_label", "identification_mode") if k in ctx}
    return data


class RunStep(BaseModel):
    request_id: UUID
    stage: str
    model: str = Field(json_schema_extra={"enum": list(engine.MODELS)})
    revision: int


class Choice(BaseModel):
    stage: str
    ref: str = Field(max_length=200)
    revision: int


def ensure_run(conn, sid, user, pinned):
    selection = {"source": pinned["pdf_sha256"], "rubric": "registered:" + pinned["key_id"]} if pinned else {}
    conn.execute("""INSERT INTO lab_runs(id,center_id,user_id,submission_id,selection) VALUES(?,?,?,?,?)
                    ON CONFLICT(user_id,submission_id) DO NOTHING""",
                 (uuid4().hex, user["center_id"], user["id"], sid, engine.encoded(selection)))
    return dict(conn.execute("SELECT * FROM lab_runs WHERE user_id=? AND submission_id=?",
                             (user["id"], sid)).fetchone())


def pages_for(conn, run):
    rows = conn.execute("""SELECT object_key FROM submission_pages WHERE submission_id=?
                           ORDER BY page_number""", (run["submission_id"],)).fetchall()
    if not rows:
        raise HTTPException(409, "This submission has no pages.")
    return [r["object_key"] for r in rows]


def rubric_value(conn, run, source, ref):
    if ref.startswith("registered:"):
        rid = ref.split(":", 1)[1]
        if rid not in {v["id"] for v in source["versions"]}:
            raise HTTPException(409, "Choose a registered rubric for this PDF.")
        return json.loads(conn.execute("SELECT key_json FROM parsed_keys WHERE id=?", (rid,)).fetchone()["key_json"])
    r = conn.execute("""SELECT a.output_json FROM lab_attempts a JOIN lab_runs l ON l.id=a.run_id
                        WHERE a.id=? AND l.center_id=? AND a.source_sha=? AND a.stage='rubric' AND a.status='done'
                        AND COALESCE(a.provider,'')<>'Desktop Codex'""",
                     (ref, run["center_id"], source["sha"])).fetchone()
    return json.loads(row_or_404(r)["output_json"])


def selected_attempt(conn, run, stage, ref):
    r = conn.execute("SELECT * FROM lab_attempts WHERE id=? AND run_id=? AND stage=? AND status='done' AND COALESCE(provider,'')<>'Desktop Codex'",
                     (ref, run["id"], stage)).fetchone()
    return row_or_404(r)


def build_input(conn, run, stage, pinned=None):
    sel = json.loads(run["selection"])
    school_roll = stage == "identify" and pinned is not None
    ctx = {"prompt": engine.stage_prompt("school_roll" if school_roll else stage)}
    ctx["prompt_hash"] = engine.sha(ctx["prompt"].encode())
    if stage in ("identify", "transcribe"):
        pages = pages_for(conn, run)
        ctx.update(pages=pages[:1] if stage == "identify" else pages, image_version="oriented-jpeg-v1")
        ctx["page_count"] = len(ctx["pages"])
        if stage == "identify":
            ctx["crop_percent"] = engine.CROP_PERCENT
            if school_roll:
                ctx.update(identification_mode="school_roll", submission_id=run["submission_id"], source_sha=pinned["pdf_sha256"])
            else:
                ctx["catalog"] = {k: v["title"] for k, v in registry(conn, run["center_id"]).items()}
        return ctx
    source = registry(conn, run["center_id"]).get(sel.get("source"))
    if not source:
        raise HTTPException(409, "Choose an answer key first.")
    ctx.update(source_sha=source["sha"], source_label=source["title"])
    if stage == "rubric":
        if not source["page_count"]:
            raise HTTPException(409, "Attach the original PDF to run a fresh parser.")
        file = conn.execute("SELECT object_key FROM lab_sources WHERE center_id=? AND sha=?",
                            (run["center_id"], source["sha"])).fetchone()
        ctx.update(pdf=file["object_key"], page_count=source["page_count"], image_version="poppler-jpeg-1800-v1")
        return ctx
    if not sel.get("rubric") or not sel.get("transcribe"):
        raise HTTPException(409, "Select a rubric and a transcript before running a grader.")
    ctx.update(rubric_ref=sel["rubric"], transcript_ref=sel["transcribe"],
               rubric=rubric_value(conn, run, source, sel["rubric"]))
    ctx["transcript"] = json.loads(selected_attempt(conn, run, "transcribe", sel["transcribe"])["output_json"])
    guidance = conn.execute("""SELECT g.rules_json,g.rules_hash FROM evaluations e
        JOIN evaluation_grading_guidance v ON v.evaluation_id=e.id
        JOIN batch_grading_guidance g ON g.id=v.snapshot_id JOIN parsed_keys k ON k.id=e.parsed_key_id
        WHERE e.submission_id=? AND k.pdf_sha256=?""", (run["submission_id"], source["sha"])).fetchone()
    if guidance:
        ctx.update(guidance=json.loads(guidance["rules_json"]), guidance_hash=guidance["rules_hash"])
    return ctx


class LabWorker:
    """One durable job per click. An unknown upstream outcome is never replayed automatically."""
    def __init__(self, database, storage):
        self.db, self.storage = database, storage
        self.wake = Event()
        self.stopping = Event()
        self.local_only = False

    def claim(self):
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat(timespec="seconds")
        with self.db.connect(write=True) as conn:
            conn.execute("""UPDATE lab_attempts SET status='interrupted',error='Worker interrupted. Provider cost unknown.'
                            WHERE status='running' AND started_at<?""", (cutoff,))
            sql = "SELECT * FROM lab_attempts WHERE status='queued'"
            if self.local_only:
                sql += " AND model='Local roll OCR'"
            sql += " ORDER BY created_at,id LIMIT 1"
            if conn.postgres:
                sql += " FOR UPDATE SKIP LOCKED"
            row = conn.execute(sql).fetchone()
            if row:
                conn.execute("UPDATE lab_attempts SET status='running',started_at=? WHERE id=?", (now(), row["id"]))
                return dict(row)

    def process_one(self):
        row = self.claim()
        if not row:
            return False
        start = time.perf_counter()
        result = {}
        raw = output = error = None
        operation = "preparing worksheet inputs"
        provider_requested = False
        school_roll = False
        try:
            ctx = json.loads(row["input_json"])
            stage = row["stage"]
            school_roll = stage == "identify" and ctx.get("identification_mode") == "school_roll"
            if row["model"] == "Local roll OCR":
                try:
                    roll, code = school.read_roll(school.header_crop(self.storage, ctx["pages"][0]))
                except school.HeaderReadError as exc:
                    roll, code = None, exc.args[0]
                with self.db.connect() as conn:
                    candidate = school.model_roll_candidate(conn, ctx["submission_id"],
                        {"roll": roll, "status": "readable" if roll else "unclear"})
                if candidate["identity_state"] == "review":
                    diagnostic = school.identity_result({"identity_state":"review","detected_roll":roll,"reason":"",
                        "ocr_code":code or "ROLL_NOT_IN_ROSTER","ocr_attempt_id":None})
                    candidate.update(reason=diagnostic["reason"],ocr_error=diagnostic["ocr_error"])
                failed = code and school.ISSUES[code].status >= 400
                with self.db.connect(write=True) as conn:
                    conn.execute("""UPDATE lab_attempts SET status=?,elapsed=?,output_json=?,usage_json=?,error=?
                                    WHERE id=? AND status='running'""",
                                 ("failed" if failed else "done",time.perf_counter()-start,engine.encoded(candidate),
                                  engine.encoded({"cost":0,"total_tokens":0}),candidate["reason"] if failed else None,row["id"]))
                return True
            images = []
            prompt = ctx["prompt"]
            if stage in ("identify", "transcribe"):
                images = [engine.image_bytes(engine.read_object(self.storage, key), crop=stage == "identify")
                          for key in ctx["pages"]]
            elif stage == "rubric":
                pdf = engine.read_object(self.storage, ctx["pdf"])
                if engine.sha(pdf) != ctx["source_sha"]:
                    raise ValueError("Stored PDF differs from the pinned source.")
                images = engine.pdf_pages(pdf, render=True)
            else:
                prompt += "\nFrozen grading inputs:\n" + engine.encoded({
                    "rubric": ctx["rubric"], "transcript": ctx["transcript"], "teacher_guidance": ctx.get("guidance", [])})
            operation = "calling OpenRouter"
            provider_requested = True
            limits = {"max_tokens":1024} if school_roll else {}
            result = engine.call_openrouter(row["model"], prompt, images, **limits)
            operation = "processing the model response"
            choice = result["choices"][0]
            raw = choice["message"]["content"]
            if choice.get("finish_reason") in ("length", "error", "content_filter"):
                raise ValueError("Provider returned an incomplete response.")
            parsed = engine.parse_output(stage, raw, ctx)
            if school_roll:
                with self.db.connect() as conn:
                    parsed = school.model_roll_candidate(conn, ctx["submission_id"], parsed)
            output = engine.encoded(parsed)
        except Exception as exc:
            # Do not expose signed storage URLs or SDK request headers in a browser.
            if isinstance(exc, (ValueError, KeyError, IndexError)):
                error = str(exc)[:850]
            else:
                error = f"{type(exc).__name__} while {operation}."
        with self.db.connect(write=True) as conn:
            conn.execute("""UPDATE lab_attempts SET status=?,elapsed=?,provider=?,generation_id=?,usage_json=?,
                raw_output=?,output_json=?,error=? WHERE id=? AND status='running'""",
                ("failed" if error else "done", time.perf_counter()-start, result.get("provider"), result.get("id"),
                 engine.encoded({"cost":0,"total_tokens":0} if school_roll and not provider_requested else result.get("usage")),
                 raw if isinstance(raw, str) else None, output, error, row["id"]))
        return True

    def loop(self):
        while not self.stopping.is_set():
            try:
                if self.process_one():
                    continue
            except Exception:
                LOG.exception("Lab queue unavailable")
            self.wake.wait(20)
            self.wake.clear()

    @contextmanager
    def lifespan(self):
        thread = None
        self.stopping.clear()
        self.local_only = not bool(os.getenv("OPENROUTER_API_KEY"))
        thread = Thread(target=self.loop, daemon=True, name="worksheet-lab")
        thread.start()
        try:
            yield
        finally:
            self.stopping.set()
            self.wake.set()
            if thread:
                thread.join(timeout=1)


def install_lab(app, database, storage, admin, worker):
    from .lab_batch import install_batch
    install_batch(app, database, storage, admin, worker)
    @app.get("/lab", include_in_schema=False)
    def lab_page():
        return FileResponse(HERE / "lab.html", headers=NO_STORE)

    @app.get("/lab/assets/{asset}", include_in_schema=False)
    def assets(asset: str):
        if asset not in ("lab.js", "lab_batch.js", "lab.css", "workspace.css", "workspace.js"):
            raise HTTPException(404)
        return FileResponse(HERE / asset)

    @app.get("/lab/api/config")
    def config(user=Depends(admin)):
        with database.connect() as conn:
            latest = conn.execute("""SELECT MAX(submission_date) AS day FROM submissions
                                     WHERE center_id=? AND status<>'UPLOADING'""", (user["center_id"],)).fetchone()["day"]
        config_error = engine.openrouter_config_error()
        return {"models": engine.MODELS, "stage_models": {s:list(m) for s,m in engine.MODELS_BY_STAGE.items()},
                "configured": config_error is None, "configuration_error": config_error,
                "crop_percent": engine.CROP_PERCENT, "latest_upload_date": latest}

    @app.post("/lab/api/open/{submission_id}")
    def open_run(submission_id: str, user=Depends(admin)):
        with database.connect(write=True) as conn:
            row_or_404(conn.execute("SELECT id FROM submissions WHERE id=? AND center_id=? AND status<>'UPLOADING'",
                                    (submission_id, user["center_id"])).fetchone())
            pinned=school.pinned_copy(conn,submission_id)
            return {"id": ensure_run(conn, submission_id, user, pinned)["id"]}

    @app.get("/lab/api/runs/{rid}")
    def state(rid: str, user=Depends(admin)):
        with database.connect() as conn:
            run = run_row(conn, rid, user)
            sel = json.loads(run["selection"])
            catalog = registry(conn, user["center_id"])
            source = catalog.get(sel.get("source"))
            variants = []
            if source:
                variants = [dict(r) for r in conn.execute("""SELECT a.id,a.model,a.created_at FROM lab_attempts a
                    JOIN lab_runs l ON l.id=a.run_id WHERE l.center_id=? AND a.source_sha=?
                    AND a.stage='rubric' AND a.status='done' AND COALESCE(a.provider,'')<>'Desktop Codex' ORDER BY a.created_at DESC""",
                    (user["center_id"], source["sha"])).fetchall()]
            attempts = [public_attempt(r) for r in conn.execute(
                "SELECT * FROM lab_attempts WHERE run_id=? AND COALESCE(provider,'')<>'Desktop Codex' ORDER BY created_at,id", (rid,)).fetchall()]
            pinned=school.pinned_copy(conn,run["submission_id"])
            managed={**school.identity_result(pinned),"key_id":pinned["key_id"]} if pinned else None
            ref = sel.get("rubric","")
            setup_key = pinned["key_id"] if pinned else (ref[11:] if ref.startswith("registered:") else None)
            setup = rubric_metrics.recorded_setup(conn, setup_key, user["center_id"]) if setup_key else None
            return {"id": rid, "selection": sel, "school":managed,"teacher_setup":setup,"revision": run["revision"], "catalog": list(catalog.values()),
                    "variants": variants, "attempts": attempts, "page_count": len(pages_for(conn, run))}

    @app.get("/lab/api/runs/{rid}/benchmark.html")
    def benchmark(rid: str, user=Depends(admin)):
        from html import escape
        view = state(rid, user)
        attempts = [{**a,"started_at":a["started_at"] or a["created_at"]} for a in view["attempts"]]
        costs = [rubric_metrics.event_inr(a) for a in attempts]
        known = [v for v in costs if v is not None]
        amount = "₹"+rubric_metrics.inr_text(sum(known)) if known or not attempts else "Unavailable"
        coverage = " · partial cost" if len(known) != len(attempts) else ""
        setup = view["teacher_setup"]
        body = (f"<h1>Worksheet lab benchmark</h1><p>Run {escape(rid)}</p><h2>Lab experiment</h2>"
                f"<p><strong>{amount}</strong> recorded model spend{coverage} · {len(attempts)} attempts.</p>"
                +rubric_metrics.metric_table(attempts)+rubric_metrics.setup_section([setup] if setup else []))
        return Response("""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
            <title>Worksheet lab benchmark</title><style>body{font:16px/1.5 'Segoe UI',sans-serif;color:#192b48;
            margin:3vw}h1,h2{color:#24467c}section{border-top:2px solid #d8e3f2;margin-top:2rem}.scroll{overflow:auto}
            table{border-collapse:collapse;width:100%}td,th{padding:.55rem;text-align:left;border-bottom:1px solid #d8e3f2}
            th{background:#eaf1ff}@media print{body{font-size:10px}.scroll{overflow:visible}}</style><main>"""
            +body+"</main></html>",media_type="text/html",headers=NO_STORE)

    @app.get("/lab/api/runs/{rid}/image/{page}")
    def preview(rid: str, page: int, crop: bool = False, user=Depends(admin)):
        with database.connect() as conn:
            pages = pages_for(conn, run_row(conn, rid, user))
            if not 1 <= page <= len(pages) or (crop and page != 1):
                raise HTTPException(404)
        return Response(engine.image_bytes(engine.read_object(storage, pages[page-1]), crop=crop),
                        media_type="image/jpeg", headers=NO_STORE)

    @app.post("/lab/api/runs/{rid}/roll")
    def local_roll(rid: str,response: Response,retry_of: str | None=None,compare_id: UUID | None=None,user=Depends(admin)):
        with database.connect() as conn:
            run=run_row(conn,rid,user)
            if compare_id:
                pinned=school.pinned_copy(conn,run["submission_id"])
                if not pinned or pinned["identity_state"] not in ("matched","confirmed"):
                    raise HTTPException(409,"An independent local comparison requires a resolved identity.")
                marker="roll-compare:"+str(compare_id)
                previous = conn.execute("SELECT output_json FROM lab_attempts WHERE run_id=? AND request_id=?",
                                        (rid,marker)).fetchone()
                if previous:
                    result=json.loads(previous["output_json"])
                    if result.get("ocr_error"):
                        response.status_code=school.ISSUES[result["ocr_error"]["code"]].status
                    return result
                page=pages_for(conn,run)[0]
        start=time.perf_counter()
        if compare_id:
            try:
                roll,code=school.read_roll(school.header_crop(storage,page))
            except school.HeaderReadError as exc:
                roll,code=None,exc.args[0]
        else:
            result=school.resolve_identity(database,storage,run["submission_id"],user,retry_of=retry_of)
        with database.connect(write=True) as conn:
            run=run_row(conn,rid,user,lock=True)
            if compare_id:
                result=school.model_roll_candidate(conn,run["submission_id"],{"roll":roll,"status":"readable" if roll else "unclear"})
                if not roll or result["identity_state"]=="review":
                    diag=school.identity_result({"identity_state":"review","detected_roll":roll,"reason":"",
                                                 "ocr_code":code or "ROLL_NOT_IN_ROSTER","ocr_attempt_id":None})
                    result.update(reason=diag["reason"],ocr_error=diag["ocr_error"])
            else:
                pinned=school.pinned_copy(conn,run["submission_id"])
                student=conn.execute("""SELECT u.name,s.worksheet_title FROM submissions s JOIN users u ON u.id=s.student_id
                                        WHERE s.id=?""",(run["submission_id"],)).fetchone()
                result.update(student_name=student["name"],test=student["worksheet_title"],matching_pdf_hashes=[pinned["pdf_sha256"]])
                marker="roll:"+ (result["ocr_attempt_id"] or result["identity_state"]+":"+(result["detected_roll"] or ""))
                if result["identity_state"]=="confirmed" and conn.execute(
                    "SELECT id FROM lab_attempts WHERE id=? AND stage='identify' AND model<>'Local roll OCR'",
                    (result["ocr_attempt_id"],)).fetchone():
                    return result
            success=result["identity_state"] in ("matched","confirmed","candidate")
            inserted = conn.execute("""INSERT INTO lab_attempts(id,run_id,request_id,stage,model,input_json,status,created_at,
                         elapsed,fx,usage_json,output_json,error) VALUES(?,?,?,'identify','Local roll OCR',?,?,?,?,1,?,?,?)
                         ON CONFLICT(run_id,request_id) DO NOTHING""",(uuid4().hex,rid,marker,
                         engine.encoded({"crop_percent":engine.CROP_PERCENT,"page_count":1}),"done" if success else "failed",
                         now(),time.perf_counter()-start,engine.encoded({"cost":0,"total_tokens":0}),
                         engine.encoded(result),None if success else result["reason"]))
            if compare_id and not inserted.rowcount:
                recorded = conn.execute("SELECT output_json FROM lab_attempts WHERE run_id=? AND request_id=?",
                                        (rid,marker)).fetchone()
                result = json.loads(recorded["output_json"])
        if result.get("ocr_error"):
            response.status_code = school.ISSUES[result["ocr_error"]["code"]].status
        return result

    @app.post("/lab/api/sources")
    async def upload_source(request: Request, title: str, expected_sha: str = "", user=Depends(admin)):
        from starlette.concurrency import run_in_threadpool
        if not title.strip() or len(title) > 300:
            raise HTTPException(422, "Supply a worksheet title of up to 300 characters.")
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > app.state.settings.max_upload_bytes:
                raise HTTPException(413, "PDF exceeds the upload limit.")
            data.extend(chunk)
        pdf = bytes(data)
        if not pdf.startswith(b"%PDF-"):
            raise HTTPException(422, "Choose a PDF file.")
        source_sha = engine.sha(pdf)
        if expected_sha and expected_sha != source_sha:
            raise HTTPException(409, "This file differs from the selected rubric's original PDF.")
        def persist():
            try:
                count = engine.pdf_pages(pdf)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            key = f"{storage.settings.object_prefix}/lab/{user['center_id']}/keys/{source_sha}.pdf"
            engine.save_pdf(storage, key, pdf)
            with database.connect(write=True) as conn:
                conn.execute("""INSERT INTO lab_sources(center_id,sha,title,object_key,page_count) VALUES(?,?,?,?,?)
                    ON CONFLICT(center_id,sha) DO NOTHING""", (user["center_id"],source_sha,title.strip(),key,count))
        await run_in_threadpool(persist)
        return {"sha": source_sha}

    @app.get("/lab/api/runs/{rid}/pdf")
    def source_pdf(rid: str, sha: str, user=Depends(admin)):
        with database.connect() as conn:
            run = run_row(conn, rid, user)
            if sha != json.loads(run["selection"]).get("source"):
                raise HTTPException(409, "The selected PDF has changed.")
            row = row_or_404(conn.execute("SELECT object_key FROM lab_sources WHERE center_id=? AND sha=?",
                (user["center_id"], sha)).fetchone())
        return Response(engine.read_object(storage, row["object_key"]), media_type="application/pdf", headers=NO_STORE)

    @app.get("/lab/api/runs/{rid}/rubric")
    def inspect_rubric(rid: str, ref: str, user=Depends(admin)):
        with database.connect() as conn:
            run = run_row(conn, rid, user)
            src = registry(conn, user["center_id"]).get(json.loads(run["selection"]).get("source"))
            if not src:
                raise HTTPException(409, "Select a PDF source.")
            return rubric_value(conn, run, src, ref)

    @app.post("/lab/api/runs/{rid}/import-rubric")
    def import_cached(rid: str, key: ParsedKey, source_sha: str, user=Depends(admin)):
        with database.connect(write=True) as conn:
            run = run_row(conn, rid, user, lock=True)
            src = registry(conn, user["center_id"]).get(source_sha)
            if not src or json.loads(run["selection"]).get("source") != source_sha or not src["page_count"]:
                raise HTTPException(409, "Attach and select the source PDF before importing local JSON.")
            if any(i.source_page > src["page_count"] for i in key.items):
                raise HTTPException(422, "Imported rubric cites a page outside this PDF.")
            output = engine.encoded(key.model_dump())
            req = "import:" + engine.sha((source_sha + output).encode())
            aid = uuid4().hex
            conn.execute("""INSERT INTO lab_attempts(id,run_id,request_id,stage,model,source_sha,input_json,
                status,created_at,fx,elapsed,usage_json,output_json)
                VALUES(?,?,?,'rubric','Imported JSON',?,?,'done',?,1,0,?,?)
                ON CONFLICT(run_id,request_id) DO NOTHING""",
                (aid,rid,req,source_sha,engine.encoded({"source_label":src["title"],"source_sha":source_sha}),
                 now(),engine.encoded({"cost":0}),output))
        return {"imported": True}

    @app.put("/lab/api/runs/{rid}/selection")
    def select(rid: str, body: Choice, user=Depends(admin)):
        with database.connect(write=True) as conn:
            run = run_row(conn, rid, user, lock=True)
            if body.revision != run["revision"]:
                raise HTTPException(409, "Selection changed. Refresh and try again.")
            sel = json.loads(run["selection"])
            pinned=school.pinned_copy(conn,run["submission_id"])
            if pinned and ((body.stage=="source" and body.ref!=pinned["pdf_sha256"]) or
                           (body.stage=="rubric" and body.ref!="registered:"+pinned["key_id"])):
                raise HTTPException(409,"This test uses the rubric published at upload.")
            if body.stage == "source":
                if body.ref not in registry(conn, user["center_id"]):
                    raise HTTPException(404, "Unknown source.")
                if sel.get("source") != body.ref:
                    sel.pop("rubric", None)
                    sel.pop("grade", None)
            elif body.stage == "rubric":
                src = registry(conn, user["center_id"]).get(sel.get("source"))
                if not src:
                    raise HTTPException(409, "Select a PDF source.")
                rubric_value(conn, run, src, body.ref)
                if sel.get("rubric") != body.ref:
                    sel.pop("grade", None)
            elif body.stage in ("identify", "transcribe", "grade"):
                attempt = selected_attempt(conn, run, body.stage, body.ref)
                if body.stage == "identify":
                    result = json.loads(attempt["output_json"])
                    if pinned:
                        if attempt["model"] != "Local roll OCR" or result.get("identity_state") == "candidate":
                            school.accept_model_roll(conn,run["submission_id"],result,attempt["id"],user)
                        elif result.get("detected_roll") != pinned["detected_roll"] or pinned["identity_state"] not in ("matched","confirmed"):
                            raise HTTPException(409, "This result does not identify the student on this copy.")
                    else:
                        matches = result["matching_pdf_hashes"]
                        if len(matches) != 1 or sel.get("source") != matches[0]:
                            for field in ("source", "rubric", "grade"):
                                sel.pop(field, None)
                        if len(matches) == 1:
                            sel["source"] = matches[0]
                elif body.stage == "transcribe" and sel.get("transcribe") != body.ref:
                    sel.pop("grade", None)
                elif body.stage == "grade":
                    ctx = json.loads(attempt["input_json"])
                    if (ctx["rubric_ref"], ctx["transcript_ref"]) != (sel.get("rubric"), sel.get("transcribe")):
                        raise HTTPException(409, "This grade used different inputs.")
            else:
                raise HTTPException(422, "Unknown selection.")
            sel[body.stage] = body.ref
            conn.execute("UPDATE lab_runs SET selection=?,revision=revision+1 WHERE id=?", (engine.encoded(sel), rid))
        return {"selection": sel}

    @app.post("/lab/api/runs/{rid}/attempts", status_code=202)
    def queue_step(rid: str, body: RunStep, user=Depends(admin)):
        if body.model not in engine.MODELS_BY_STAGE.get(body.stage, {}):
            raise HTTPException(422, "Choose a configured model and stage.")
        with database.connect(write=True) as conn:
            run = run_row(conn, rid, user, lock=True)
            old = conn.execute("SELECT id,stage,model FROM lab_attempts WHERE run_id=? AND request_id=?",
                               (rid, str(body.request_id))).fetchone()
            if old:
                if (old["stage"], old["model"]) != (body.stage, body.model):
                    raise HTTPException(409, "A different attempt already used this request ID.")
                return {"id": old["id"]}
            if run["revision"] != body.revision:
                raise HTTPException(409, "Selection changed. Refresh before running.")
            pinned=school.pinned_copy(conn,run["submission_id"])
            if pinned and body.stage in ("transcribe","grade") and pinned["identity_state"] not in ("confirmed","matched"):
                raise HTTPException(409,"Resolve this student's roll number before evaluating.")
            ctx = build_input(conn, run, body.stage, pinned)
            config_error = engine.openrouter_config_error()
            if config_error:
                raise HTTPException(503, config_error)
            try:
                fx = rubric_metrics.exchange_rate()
            except ValueError as exc:
                raise HTTPException(503, "Set a positive LAB_INR_PER_USD on the service.") from exc
            aid = uuid4().hex
            conn.execute("""INSERT INTO lab_attempts(id,run_id,request_id,stage,model,source_sha,input_json,
                status,created_at,fx) VALUES(?,?,?,?,?,?,?,'queued',?,?)""",
                (aid, rid, str(body.request_id), body.stage, body.model, ctx.get("source_sha"), engine.encoded(ctx), now(), fx))
        worker.wake.set()
        return {"id": aid}
