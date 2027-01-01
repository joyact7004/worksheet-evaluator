"""Persistent, administrator-owned cohorts for manual, single-stage comparisons."""
import json
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import lab_engine as engine, rubric_metrics, school
from .lab import NO_STORE, build_input, ensure_run, public_attempt, registry, row_or_404, rubric_value
from .security import now
from .lab_grading_review import apply_teacher_marks, grade_summaries


class CreateBatch(BaseModel):
    request_id: UUID
    title: str = Field(min_length=1, max_length=120)
    submissions: list[str] = Field(min_length=1, max_length=50)


class StartTrial(BaseModel):
    request_id: UUID
    revision: int
    stage: str
    model: str = Field(json_schema_extra={"enum": [*engine.MODELS, "Local roll OCR"]})


class Reviewed(BaseModel):
    revision: int
    stage: str
    choices: dict[str, str] = Field(min_length=1, max_length=50)


def batch_row(c, bid, user, lock=False):
    return row_or_404((c.lock_row if lock else c.execute)(
        "SELECT * FROM lab_batches WHERE id=? AND user_id=? AND center_id=?",
        (bid,user["id"],user["center_id"])).fetchone())


def members(c, bid):
    return [dict(r) for r in c.execute("""SELECT l.id,l.user_id,l.center_id,l.submission_id,m.selection,m.position,
        u.name AS student,s.subject,s.worksheet_title FROM lab_batch_members m JOIN lab_runs l ON l.id=m.run_id
        JOIN submissions s ON s.id=l.submission_id JOIN users u ON u.id=s.student_id
        WHERE m.batch_id=? ORDER BY m.position""",(bid,))]


def trial_row(c, bid, tid):
    return row_or_404(c.execute("SELECT * FROM lab_batch_trials WHERE id=? AND batch_id=?",(tid,bid)).fetchone())


def results(c, bid, tid):
    rows = c.execute("""SELECT a.*,x.run_id AS member_id,m.position,s.id AS submission_id,u.name AS student
        FROM lab_batch_results x JOIN lab_attempts a ON a.id=x.attempt_id
        JOIN lab_batch_members m ON m.run_id=x.run_id AND m.batch_id=?
        JOIN lab_runs l ON l.id=m.run_id JOIN submissions s ON s.id=l.submission_id
        JOIN users u ON u.id=s.student_id WHERE x.trial_id=? ORDER BY m.position""",(bid,tid))
    return [dict(r) for r in rows]


def assert_revision(batch,revision):
    if batch["revision"] != revision:
        raise HTTPException(409,"Reviewed inputs changed. Reload the batch before continuing.")


def carry(c, batch, member, stage, ref, catalog):
    sel=json.loads(member["selection"])
    pinned=school.pinned_copy(c,member["submission_id"])
    source=sel.get("source")
    if stage=="identify" and ref=="confirmed-roster":
        if not pinned or pinned["identity_state"] not in ("matched","confirmed"):
            raise HTTPException(409,"Confirm this student's roll in Roll review first.")
        sel["identity_label"]=pinned["detected_roll"]
    elif stage=="source":
        if pinned or ref not in catalog:
            raise HTTPException(409,"Choose a valid answer key for this worksheet.")
        source=ref
    elif stage=="rubric" and ref.startswith("registered:"):
        rubric_value(c,member,catalog.get(source) or {"versions":[]},ref)
    else:
        row=c.execute("""SELECT a.* FROM lab_batch_results x JOIN lab_batch_trials t ON t.id=x.trial_id
             JOIN lab_attempts a ON a.id=x.attempt_id WHERE t.batch_id=? AND x.run_id=? AND a.id=?
             AND a.stage=? AND a.status='done'""",(batch["id"],member["id"],ref,stage)).fetchone()
        if not row or row["provider"] == "Desktop Codex":
            raise HTTPException(409,"Choose a completed result for this copy and step.")
        value=json.loads(row["output_json"])
        if stage=="identify":
            if pinned:
                if value.get("identity_state")!="candidate":
                    raise HTTPException(409,"This reading needs manual roll review.")
                sel["identity_label"]=value.get("student_name") or value.get("detected_roll")
            else:
                matches=value.get("matching_pdf_hashes",[])
                if len(matches)==1:
                    source=matches[0]
                sel["identity_label"]=value.get("heading",{}).get("student_name")
        elif stage=="rubric" and row["source_sha"]!=source:
            raise HTTPException(409,"This rubric used a different answer key.")
        elif stage=="grade":
            ctx=json.loads(row["input_json"])
            if (ctx.get("rubric_ref"),ctx.get("transcript_ref"),ctx.get("identity_ref"))!=(sel.get("rubric"),sel.get("transcribe"),sel.get("identify")):
                raise HTTPException(409,"This evaluation used different reviewed inputs.")
    if source!=sel.get("source"):
        sel["source"]=source
        sel.pop("rubric",None)
        sel.pop("grade",None)
    if stage in ("identify","transcribe","rubric") and ref!=sel.get(stage):
        sel.pop("grade",None)
    sel[stage]=ref
    c.execute("UPDATE lab_batch_members SET selection=? WHERE batch_id=? AND run_id=?",
              (engine.encoded(sel),batch["id"],member["id"]))


def install_batch(app,database,storage,admin,worker):
    from .lab_desktop import install_desktop_import
    install_desktop_import(app,database,admin)
    from .lab_comparison import install_comparison, comparison_data, apply_ratings, apply_questions, criteria
    install_comparison(app,database,admin,storage)
    prefix="/lab/api/batches"

    @app.get(prefix)
    def list_batches(user=Depends(admin)):
        with database.connect() as c:
            return [dict(r) for r in c.execute("""SELECT b.id,b.title,b.created_at,COUNT(m.run_id) AS copies
                FROM lab_batches b JOIN lab_batch_members m ON m.batch_id=b.id WHERE user_id=? AND center_id=?
                GROUP BY b.id,b.title,b.created_at ORDER BY b.created_at DESC,b.id DESC""",(user["id"],user["center_id"]))]

    @app.post(prefix)
    def create(body:CreateBatch,user=Depends(admin)):
        ids=body.submissions
        if len(set(ids))!=len(ids) or not body.title.strip():
            raise HTTPException(422,"Choose distinct worksheets and a batch name.")
        bid=str(body.request_id)
        with database.connect(write=True) as c:
            inserted=c.execute("""INSERT INTO lab_batches(id,user_id,center_id,title,created_at) VALUES(?,?,?,?,?)
                ON CONFLICT(id) DO NOTHING""",(bid,user["id"],user["center_id"],body.title.strip(),now()))
            b=batch_row(c,bid,user,lock=True)
            if not inserted.rowcount:
                if [m["submission_id"] for m in members(c,bid)]!=ids or b["title"]!=body.title.strip():
                    raise HTTPException(409,"This request already created a different batch.")
                return {"id":bid}
            for pos,sid in enumerate(ids,1):
                row_or_404(c.execute("""SELECT id FROM submissions WHERE id=? AND center_id=? AND status<>'UPLOADING'
                    AND EXISTS(SELECT 1 FROM submission_pages WHERE submission_id=submissions.id)""",(sid,user["center_id"])).fetchone())
                pinned=school.pinned_copy(c,sid)
                run=ensure_run(c,sid,user,pinned)
                source=pinned["pdf_sha256"] if pinned else json.loads(run["selection"]).get("source")
                c.execute("INSERT INTO lab_batch_members(batch_id,run_id,position,selection) VALUES(?,?,?,?)",
                          (bid,run["id"],pos,engine.encoded({"source":source} if source else {})))
        return {"id":bid}

    @app.get(prefix+"/{bid}")
    def state(bid:str,user=Depends(admin)):
        with database.connect() as c:
            b=batch_row(c,bid,user)
            catalog=registry(c,user["center_id"])
            rows=members(c,bid)
            school_rows={r["run_id"]:r for r in c.execute("""SELECT m.run_id,p.key_id,p.identity_state
                FROM lab_batch_members m JOIN lab_runs l ON l.id=m.run_id JOIN school_copies p ON p.submission_id=l.submission_id
                WHERE m.batch_id=?""",(bid,))}
            for m in rows:
                m["selection"]=json.loads(m["selection"])
                pinned=school_rows.get(m["id"])
                m["school"]=bool(pinned)
                m["confirmed"]=bool(pinned and pinned["identity_state"] in ("confirmed","matched"))
                m["published"]=("registered:"+pinned["key_id"]) if pinned else None
            trials=[dict(r) for r in c.execute("""SELECT t.*,v.review_json FROM lab_batch_trials t LEFT JOIN lab_batch_reviews v
                ON v.trial_id=t.id WHERE t.batch_id=? ORDER BY t.created_at DESC,t.id DESC""",(bid,))]
            options=[dict(r) for r in c.execute("""SELECT x.run_id,x.trial_id,a.id,a.stage,a.model,a.source_sha,a.status
                FROM lab_batch_results x JOIN lab_batch_trials t ON t.id=x.trial_id JOIN lab_attempts a ON a.id=x.attempt_id
                WHERE t.batch_id=? AND COALESCE(a.provider,'')<>'Desktop Codex' ORDER BY t.created_at DESC,t.id DESC""",(bid,))]
            metrics_by_trial={}
            for v in c.execute("""SELECT DISTINCT x.trial_id,a.id,a.fx,a.usage_json,a.elapsed,a.provider FROM lab_batch_results x
                JOIN lab_batch_trials t ON t.id=x.trial_id JOIN lab_attempts a ON a.id=x.attempt_id WHERE t.batch_id=?""",(bid,)):
                metrics_by_trial.setdefault(v["trial_id"],[]).append(v)
            active_labels=criteria(c,bid)
            manual={}
            for mark in c.execute("""SELECT v.*,t.stage FROM lab_accuracy_answers v JOIN lab_batch_trials t ON t.id=v.trial_id
                       WHERE t.batch_id=?""",(bid,)):
                if mark["criterion"] in active_labels[mark["stage"]]:
                    manual.setdefault(mark["trial_id"],{}).setdefault(mark["attempt_id"],[]).append(mark["answer"])
            question_scores={r["trial_id"]:dict(r) for r in c.execute("""
                SELECT v.trial_id,COUNT(v.score) AS scored,SUM(v.score) AS points FROM lab_transcription_reviews v
                JOIN lab_batch_trials t ON t.id=v.trial_id WHERE t.batch_id=? GROUP BY v.trial_id""",(bid,))}
            grade_scores=grade_summaries(c,bid)
            for t in trials:
                if t["stage"]=="grade":
                    t["grade_score"]=grade_scores.get(t["id"])
                t["question_scores"]=question_scores.get(t["id"])
                marks=manual.get(t["id"],{})
                full=[answers for answers in marks.values() if len(answers)==len(active_labels[t["stage"]])]
                t["manual_accuracy"]={"reviewed":len(full),"correct":sum(all(a) for a in full)} if marks else None
                data=json.loads(t.pop("review_json") or '{"ratings":{},"errors":[]}')
                t["ratings"]={aid:v[0] for aid,v in data["ratings"].items() if v[0]}
                t["errors"]=len(data["errors"])
                metrics=metrics_by_trial.get(t["id"],[])
                costs=[rubric_metrics.benchmark_inr({**v,"usage":json.loads(v["usage_json"] or "null")}) for v in metrics]
                t["units"]=len(metrics)
                t["cost"]=sum(costs) if all(v is not None for v in costs) else None
                t["seconds"]=sum(v["elapsed"] for v in metrics) if all(v["elapsed"] is not None for v in metrics) else None
            return {**b,"members":rows,"trials":trials,"options":options,"catalog":list(catalog.values())}

    @app.put(prefix+"/{bid}/review")
    def select(bid:str,body:Reviewed,user=Depends(admin)):
        if body.stage not in (*engine.STAGES,"source"):
            raise HTTPException(422,"Unknown step.")
        with database.connect(write=True) as c:
            b=batch_row(c,bid,user,lock=True)
            assert_revision(b,body.revision)
            by_id={m["id"]:m for m in members(c,bid)}
            catalog=registry(c,user["center_id"])
            for mid,ref in body.choices.items():
                if mid not in by_id:
                    raise HTTPException(404,"Copy is outside this batch.")
                carry(c,b,by_id[mid],body.stage,ref,catalog)
            c.execute("UPDATE lab_batches SET revision=revision+1 WHERE id=?",(bid,))
        return {"saved":len(body.choices)}

    @app.post(prefix+"/{bid}/trials",status_code=202)
    def start(bid:str,body:StartTrial,user=Depends(admin)):
        local=body.model=="Local roll OCR"
        if (body.stage != "identify" if local else body.model not in engine.MODELS_BY_STAGE.get(body.stage, {})):
            raise HTTPException(422,"Choose one available model for this step.")
        with database.connect(write=True) as c:
            b=batch_row(c,bid,user,lock=True)
            old=c.execute("SELECT * FROM lab_batch_trials WHERE batch_id=? AND request_id=?",(bid,str(body.request_id))).fetchone()
            if old:
                if (old["model"],old["stage"],old["revision"])!=(body.model,body.stage,body.revision):
                    raise HTTPException(409,"This request ID belongs to a different run.")
                return {"id":old["id"]}
            assert_revision(b,body.revision)
            if not local and (error:=engine.openrouter_config_error()):
                raise HTTPException(503,error)
            try:
                fx=1 if local else rubric_metrics.exchange_rate()
            except ValueError:
                raise HTTPException(503,"Set a positive LAB_INR_PER_USD on the service.")
            tid=uuid4().hex
            c.execute("INSERT INTO lab_batch_trials(id,batch_id,request_id,stage,model,revision,created_at) VALUES(?,?,?,?,?,?,?)",
                      (tid,bid,str(body.request_id),body.stage,body.model,body.revision,now()))
            shared={}
            for m in members(c,bid):
                pinned=school.pinned_copy(c,m["submission_id"])
                sel=json.loads(m["selection"])
                try:
                    if local and not pinned:
                        raise HTTPException(409,"Local roll OCR requires a section roster. Choose a vision model for these uploads.")
                    if body.stage in ("transcribe","grade") and not sel.get("identify"):
                        raise HTTPException(409,"Save a reviewed identification before running this step.")
                    ctx=build_input(c,m,body.stage,pinned)
                except HTTPException as exc:
                    raise HTTPException(exc.status_code,f"Copy {m['position']:02d} · {exc.detail}") from exc
                ctx["identity_ref"]=sel.get("identify")
                key=ctx.get("source_sha") if body.stage=="rubric" else None
                aid=shared.get(key)
                if not aid:
                    aid=uuid4().hex
                    c.execute("""INSERT INTO lab_attempts(id,run_id,request_id,stage,model,source_sha,input_json,status,created_at,fx)
                        VALUES(?,?,?,?,?,?,?,'queued',?,?)""",(aid,m["id"],tid,body.stage,body.model,ctx.get("source_sha"),engine.encoded(ctx),now(),fx))
                    if key:
                        shared[key]=aid
                c.execute("INSERT INTO lab_batch_results(trial_id,run_id,attempt_id) VALUES(?,?,?)",(tid,m["id"],aid))
        worker.wake.set()
        return {"id":tid}

    @app.get(prefix+"/{bid}/trials/{tid}")
    def trial(bid:str,tid:str,user=Depends(admin)):
        with database.connect() as c:
            batch_row(c,bid,user)
            return {**trial_row(c,bid,tid),"results":[public_attempt(r) for r in results(c,bid,tid)]}

    @app.post(prefix+"/{bid}/trials/{tid}/scores")
    async def import_scores(bid:str,tid:str,request:Request,user=Depends(admin)):
        from starlette.concurrency import run_in_threadpool
        from .lab_batch_export import read_scores
        with database.connect() as c:
            batch_row(c,bid,user)
            stage=trial_row(c,bid,tid)["stage"]
            expected={r["attempt_id"] for r in c.execute("SELECT attempt_id FROM lab_batch_results WHERE trial_id=?",(tid,))}
        data=bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data)>10_000_000:raise HTTPException(413,"Upload the scored Excel workbook, up to 10 MB.")
        try:
            version,review,edits,questions,teacher_edits=await run_in_threadpool(read_scores,bytes(data),tid,expected)
            if teacher_edits and stage!="grade":
                raise ValueError("Teacher marks belong in a grading workbook.")
        except ValueError as exc:
            raise HTTPException(422,str(exc)[:170]) from exc
        except Exception as exc:
            raise HTTPException(422,"Choose the scorecard.xlsx exported for this run.") from exc
        value=engine.encoded(review)
        with database.connect(write=True) as c:
            batch_row(c,bid,user,lock=True)
            old=c.execute("SELECT * FROM lab_batch_reviews WHERE trial_id=?",(tid,)).fetchone()
            apply_ratings(c,bid,edits)
            apply_questions(c,bid,questions)
            apply_teacher_marks(c,bid,teacher_edits)
            if old and old["review_json"]==value:return {"saved":True}
            if version!=(old["version"] if old else ""):
                raise HTTPException(409,"Newer scores exist. Download the latest workbook before editing.")
            c.execute("""INSERT INTO lab_batch_reviews(trial_id,version,review_json) VALUES(?,?,?)
                ON CONFLICT(trial_id) DO UPDATE SET version=excluded.version,review_json=excluded.review_json""",(tid,uuid4().hex,value))
        return {"saved":True}

    @app.get(prefix+"/{bid}/trials/{tid}/download")
    def download(bid:str,tid:str,user=Depends(admin)):
        from .lab_batch_export import export_run
        with database.connect() as c:
            b=batch_row(c,bid,user)
            t=trial_row(c,bid,tid)
            rows=results(c,bid,tid)
            review=c.execute("SELECT * FROM lab_batch_reviews WHERE trial_id=?",(tid,)).fetchone()
            comparison=comparison_data(c,b)
        archive=export_run(b,t,rows,storage,review,comparison=comparison)
        return Response(archive,media_type="application/zip",headers={**NO_STORE,
            "Content-Disposition":f'attachment; filename="lab-{t["stage"]}-{tid[:10]}.zip"'})
