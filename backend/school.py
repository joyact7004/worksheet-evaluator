"""School test setup and roll identification shared by the lab and the batch runner."""
import base64
import binascii
from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import re
import time
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, HTTPException, Request
from PIL import Image
from fastapi.responses import FileResponse, Response
from pydantic import Field, StringConstraints

from . import lab_engine as engine
from . import rubric_metrics
from .roll_ocr import ISSUES, identity_result, read_roll
from .models import ParsedKey, StrictModel
from .security import now


HERE = Path(__file__).parent
DEFAULT_RUBRIC_MODEL = "openai/gpt-6-luna"
TEACHER_RUBRIC_MODELS = {
    **engine.MODELS,
    "moonshotai/kimi-k3.1-pro": "Kimi K3.1 Pro",
    "openai/gpt-6.2-astra": "GPT-6.2 Astra",
}
COURSES = """SELECT c.id,c.class_id,c.subject,c.active,s.grade,s.section,s.center_id
             FROM school_courses c JOIN school_sections s ON s.class_id=c.class_id"""
TEACHES = """EXISTS (SELECT 1 FROM teacher_class_subjects m WHERE m.class_id=c.class_id
                    AND m.user_id=? AND m.subject_key=c.subject_key)"""
TESTS = """SELECT t.*,c.class_id,c.subject,s.center_id,s.grade,s.section FROM school_tests t
           JOIN school_courses c ON c.id=t.course_id JOIN school_sections s ON s.class_id=c.class_id"""


def found(row, message):
    if row is None:
        raise HTTPException(404, message)
    return dict(row)


def label(value):
    result = " ".join(value.split())
    if not result:
        raise HTTPException(422, "Enter a nonempty name.")
    return result


class Course(StrictModel):
    grade: str = Field(min_length=1, max_length=80)
    section: str = Field(min_length=1, max_length=50)
    subject: str = Field(min_length=1, max_length=120)


Roll = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=12,
                                       pattern=r"^[A-Za-z0-9]*[0-9][A-Za-z0-9]*$")]


class Student(StrictModel):
    name: str = Field(min_length=1, max_length=150)
    roll: Roll
    class_id: str


class StudentEdit(Student):
    previous: Student


class NewTest(StrictModel):
    course_id: str
    title: str = Field(min_length=1, max_length=250)


class Revision(StrictModel):
    revision: int = Field(ge=0)


class RubricGeneration(Revision):
    model: str = Field(default=DEFAULT_RUBRIC_MODEL, json_schema_extra={"enum": list(TEACHER_RUBRIC_MODELS)})


class KeyPDF(Revision):
    data: str = Field(min_length=1, max_length=22000000)


class RubricEdit(Revision):
    rubric: ParsedKey


class ConfirmRoll(StrictModel):
    roll: Roll
    student_id: str | None = None


def ensure_section(conn, center, grade, section):
    """Resolve a section independently of subject selection. Caller holds the center lock."""
    row = conn.execute("SELECT class_id FROM school_sections WHERE center_id=? AND grade_key=? AND section_key=?",
                       (center, grade.lower(), section.lower())).fetchone()
    if row:
        return row["class_id"]
    display = f"{grade} {section}"
    existing = conn.execute("SELECT id FROM classes WHERE center_id=? AND LOWER(name)=LOWER(?)", (center, display)).fetchall()
    if len(existing) > 1:
        raise HTTPException(409, "Multiple classes have this label. Resolve the duplicate class before enrolling.")
    class_id = existing[0]["id"] if existing else uuid4().hex
    if not existing:
        conn.execute("INSERT INTO classes VALUES(?,?,?)", (class_id, center, display))
    conn.execute("INSERT INTO school_sections VALUES(?,?,?,?,?,?)",
                 (class_id, center, grade, section, grade.lower(), section.lower()))
    return class_id


def save_student(conn, center, body, uid=None):
    found(conn.lock_row("SELECT class_id FROM school_sections WHERE class_id=? AND center_id=?",
                        (body.class_id, center)).fetchone(), "Section unavailable.")
    name = label(body.name)
    if uid:
        current = found(conn.lock_row("""SELECT r.roll,r.class_id,u.name FROM school_roster r
            JOIN users u ON u.id=r.student_id WHERE r.student_id=? AND u.center_id=? AND r.active=1""",
            (uid, center)).fetchone(), "Student unavailable.")
        if current != body.previous.model_dump():
            raise HTTPException(409, "This student's details changed. Reload the roster before editing.")
    owner = conn.execute("SELECT student_id FROM school_roster WHERE class_id=? AND roll=?",
                         (body.class_id, body.roll)).fetchone()
    if owner and owner["student_id"] != uid:
        raise HTTPException(409, "That roll is already assigned in this section.")
    if uid:
        conn.execute("UPDATE users SET name=? WHERE id=?", (name, uid))
        conn.execute("UPDATE school_roster SET class_id=?,roll=? WHERE student_id=?", (body.class_id, body.roll, uid))
        if body.class_id == current["class_id"]:
            return uid
        conn.execute("DELETE FROM class_memberships WHERE class_id=? AND user_id=?", (current["class_id"], uid))
    else:
        uid = uuid4().hex
        conn.execute("""INSERT INTO users(id,center_id,email,name,password_hash,role,active)
            VALUES(?,?,?,?,'','STUDENT',0)""", (uid, center, uid+"@roster.invalid", name))
        conn.execute("INSERT INTO school_roster VALUES(?,?,?,1)", (uid, body.class_id, body.roll))
    conn.execute("INSERT INTO class_memberships VALUES(?,?) ON CONFLICT(class_id,user_id) DO NOTHING", (body.class_id, uid))
    return uid


def public_tests(conn, center):
    return [dict(r) for r in conn.execute("""SELECT t.id,t.title,t.published_key AS key_version,c.subject,
        c.id AS course_id,c.class_id,s.grade,s.section FROM school_tests t JOIN school_courses c ON c.id=t.course_id
        JOIN school_sections s ON s.class_id=c.class_id WHERE s.center_id=? AND c.active=1
        AND t.published_key IS NOT NULL ORDER BY s.grade,s.section,c.subject,t.created_at DESC""", (center,))]


def managed(conn,center):
    # A center may build its roster while existing QR uploads continue.
    return conn.execute(TESTS+" WHERE s.center_id=? AND t.published_key IS NOT NULL LIMIT 1",
                        (center,)).fetchone() is not None


def upload_target(conn, body, center):
    if not body.test_id:
        if body.key_version or managed(conn, center):
            raise HTTPException(422, "Select a published test for this upload.")
        return None
    test = found(conn.execute(TESTS + " WHERE t.id=? AND s.center_id=? AND c.active=1 AND t.published_key IS NOT NULL",
                              (body.test_id, center)).fetchone(), "Test unavailable for this center.")
    if test["published_key"] != body.key_version or (body.class_id and test["class_id"] != body.class_id):
        raise HTTPException(409, "The selected test changed. Refresh the test list.")
    return test


def pinned_copy(conn, sid):
    row = conn.execute("""SELECT p.identity_state,p.detected_roll,p.reason,d.ocr_code,d.ocr_attempt_id,p.key_id,p.test_id,k.pdf_sha256,
        k.key_json,k.worksheet_id,f.object_key FROM school_copies p JOIN parsed_keys k ON k.id=p.key_id
        JOIN submissions s ON s.id=p.submission_id JOIN lab_sources f ON f.center_id=s.center_id AND f.sha=k.pdf_sha256
        LEFT JOIN school_roll_diagnostics d ON d.submission_id=p.submission_id WHERE p.submission_id=?""", (sid,)).fetchone()
    return dict(row) if row else None


class HeaderReadError(Exception):
    pass


def header_crop(storage, object_key):
    try:
        page = engine.read_object(storage, object_key)
    except Exception as exc:
        # Storage adapters can fail during URL signing, HTTP retrieval, or a local read.
        logging.getLogger(__name__).warning("First-page storage read failed (%s)", type(exc).__name__)
        raise HeaderReadError("HEADER_FETCH_FAILED") from None
    try:
        return engine.image_bytes(page, crop=True)
    except (OSError, ValueError, Image.DecompressionBombError):
        raise HeaderReadError("HEADER_IMAGE_INVALID") from None


def save_identity(conn, sid, state, roll, student, code, resolved_by, attempt_id):
    reason = ISSUES[code].message if code else ""
    conn.execute("""INSERT INTO school_roll_diagnostics(submission_id,ocr_attempt_id,ocr_code) VALUES(?,?,?)
                 ON CONFLICT(submission_id) DO UPDATE SET ocr_attempt_id=excluded.ocr_attempt_id,ocr_code=excluded.ocr_code""",
                 (sid,attempt_id,code or None))
    if student:
        conn.execute("UPDATE submissions SET student_id=?,updated_at=? WHERE id=?", (student,now(),sid))
        conn.execute("""UPDATE submissions SET status='PENDING',failure_code=NULL WHERE id=?
                        AND status='FAILED' AND failure_code='ROLL_REVIEW'""",(sid,))
    conn.execute("""UPDATE school_copies SET identity_state=?,detected_roll=?,reason=?,resolved_by=?,resolved_at=?
                    WHERE submission_id=?""", (state,roll,reason,resolved_by,now(),sid))
    return identity_result({"identity_state":state,"detected_roll":roll,"reason":reason,
                            "ocr_attempt_id":attempt_id,"ocr_code":code})


def model_roll_candidate(conn, sid, reading):
    copy = found(conn.execute("""SELECT p.roster_json,s.worksheet_title,s.center_id,k.pdf_sha256 FROM school_copies p
                 JOIN submissions s ON s.id=p.submission_id JOIN parsed_keys k ON k.id=p.key_id
                 WHERE p.submission_id=?""", (sid,)).fetchone(), "Test submission unavailable.")
    roll = reading["roll"]
    student_id = json.loads(copy["roster_json"]).get(roll)
    student = conn.execute("SELECT name FROM users WHERE id=? AND center_id=?",
                           (student_id,copy["center_id"])).fetchone() if student_id else None
    reasons = {"missing":"The model could not find a labelled roll.", "unclear":"The model could not read one clear roll.",
               "readable":"The roll does not match this section's roster at upload."}
    return {"identity_state":"candidate" if student else "review", "detected_roll":roll,
            "student_name":student["name"] if student else None, "test":copy["worksheet_title"],
            "reason":"" if student else reasons[reading["status"]], "matching_pdf_hashes":[copy["pdf_sha256"]]}


def accept_model_roll(conn, sid, result, attempt_id, user):
    copy = conn.lock_row("SELECT * FROM school_copies WHERE submission_id=?", (sid,)).fetchone()
    roll = result.get("detected_roll")
    student = json.loads(copy["roster_json"]).get(roll)
    if result.get("identity_state") != "candidate" or not student:
        raise HTTPException(409, "Select a reading that matches the section roster or use Roll review.")
    if copy["identity_state"] in ("confirmed","matched"):
        assigned = conn.execute("SELECT student_id FROM submissions WHERE id=?", (sid,)).fetchone()
        if copy["detected_roll"] != roll or assigned["student_id"] != student:
            raise HTTPException(409, "This reading conflicts with the identity already recorded for this copy.")
        return
    save_identity(conn,sid,"confirmed",roll,student,None,user["id"],attempt_id)


def resolve_identity(database, storage, sid, user, *, manual=None, selected_id=None, retry_of=None):
    with database.connect() as conn:
        row = found(conn.execute("""SELECT p.*,s.center_id,f.object_key,d.ocr_code,d.ocr_attempt_id FROM school_copies p
            LEFT JOIN school_roll_diagnostics d ON d.submission_id=p.submission_id
            JOIN submissions s ON s.id=p.submission_id JOIN submission_pages f ON f.submission_id=s.id AND f.page_number=1
            WHERE s.id=? AND s.center_id=?""", (sid,user["center_id"])).fetchone(), "Test submission unavailable.")
    previous = identity_result(row)
    if row["identity_state"] in ("matched","confirmed"):
        return previous
    if row["identity_state"] == "review" and manual is None:
        if not retry_of or retry_of != previous["retry_token"]:
            return previous
    roll, code = manual, ""
    if manual is None:
        try:
            crop = header_crop(storage, row["object_key"])
        except HeaderReadError as exc:
            code = exc.args[0]
        else:
            roll, code = read_roll(crop)
    student = json.loads(row["roster_json"]).get(roll)
    with database.connect(write=True) as conn:
        current = conn.lock_row("SELECT * FROM school_copies WHERE submission_id=?", (sid,)).fetchone()
        diag = conn.execute("SELECT ocr_code,ocr_attempt_id FROM school_roll_diagnostics WHERE submission_id=?", (sid,)).fetchone()
        current_result = identity_result({**dict(current), "ocr_code":diag["ocr_code"] if diag else None,
                                          "ocr_attempt_id":diag["ocr_attempt_id"] if diag else None})
        if current["identity_state"] in ("matched","confirmed") or (
                manual is None and current_result["ocr_attempt_id"] != previous["ocr_attempt_id"]):
            return current_result
        if manual is not None:
            chosen = conn.lock_row("""SELECT r.student_id FROM school_roster r JOIN submissions s ON s.class_id=r.class_id
                                      WHERE s.id=? AND r.roll=? AND r.active=1""", (sid, roll)).fetchone()
            if not chosen:
                raise HTTPException(422, "Add that student to the selected section roster first.")
            if selected_id is not None and chosen["student_id"] != selected_id:
                raise HTTPException(409, "That roll was reassigned. Reload the roster and confirm the student.")
            student = chosen["student_id"]
        state = ("confirmed" if manual else "matched") if student else "review"
        if not student and not code:
            code = "ROLL_NOT_IN_ROSTER"
        attempt_id = uuid4().hex
        result = save_identity(conn,sid,state,roll,student,code,user["id"] if manual else "local-ocr",attempt_id)
    if code and ISSUES[code].status >= 500:
        logging.getLogger(__name__).warning("Local roll OCR attempt %s failed: %s", attempt_id, code)
    return result


def install_school(app, database, storage, admin, teacher, writer):
    @app.get("/lab/school")
    def school_page():
        return FileResponse(HERE/"school.html")

    @app.get("/school/workspace.js")
    def school_js():
        return FileResponse(HERE/"school.js")

    @app.get("/admin/school")
    def admin_school(user=Depends(admin)):
        with database.connect() as conn:
            courses = [dict(r) for r in conn.execute(COURSES + " WHERE s.center_id=? AND c.active=1 ORDER BY grade,section,subject",
                                                     (user["center_id"],))]
            sections = [dict(r) for r in conn.execute("""SELECT class_id,grade,section FROM school_sections
                WHERE center_id=? ORDER BY grade,section""", (user["center_id"],))]
            students = [dict(r) for r in conn.execute("""SELECT r.student_id,r.class_id,r.roll,u.name FROM school_roster r
                JOIN users u ON r.student_id=u.id WHERE u.center_id=? AND r.active=1 ORDER BY r.class_id,r.roll""",
                (user["center_id"],))]
            reviews = [dict(r) for r in conn.execute("""SELECT p.submission_id,p.identity_state,p.reason,p.detected_roll,d.ocr_code,d.ocr_attempt_id,t.title,s.name AS class_name,u.class_id
                FROM school_copies p JOIN school_tests t ON t.id=p.test_id JOIN submissions u ON u.id=p.submission_id
                LEFT JOIN school_roll_diagnostics d ON d.submission_id=p.submission_id
                JOIN classes s ON s.id=u.class_id WHERE u.center_id=? AND p.identity_state IN ('pending','review')
                ORDER BY u.created_at""", (user["center_id"],))]
        for review in reviews:
            review.update(identity_result(review))
            review.pop("ocr_code")
        return {"courses":courses,"sections":sections,"students":students,"reviews":reviews}

    def save_course(body, user, cid=None):
        grade,section,subject = map(label,(body.grade,body.section,body.subject))
        grade = "Class " + re.sub(r"^(class|grade)\s+", "", grade, flags=re.I)
        center = user["center_id"]
        with database.connect(write=True) as conn:
            conn.lock_row("SELECT id FROM centers WHERE id=?", (center,)).fetchone()
            old = None
            if cid:
                old = found(conn.execute(COURSES+" WHERE c.id=? AND s.center_id=? AND c.active=1",(cid,center)).fetchone(),"Course unavailable.")
                if (grade,section,subject)==(old["grade"],old["section"],old["subject"]):
                    return {"id":cid}
                if conn.execute("SELECT id FROM school_tests WHERE course_id=? LIMIT 1",(cid,)).fetchone():
                    raise HTTPException(409,"This combination has tests. Archive it and create the replacement.")
                if conn.execute("SELECT user_id FROM teacher_class_subjects WHERE class_id=? AND subject_key=?",
                                (old["class_id"],old["subject"].lower())).fetchone():
                    raise HTTPException(409,"Remove the teacher mapping before moving or renaming this combination.")
            class_id = ensure_section(conn, center, grade, section)
            prior=conn.execute("SELECT id,active FROM school_courses WHERE class_id=? AND subject_key=?",
                               (class_id,subject.lower())).fetchone()
            if prior and prior["id"]!=cid:
                if not cid and not prior["active"]:
                    conn.execute("UPDATE school_courses SET active=1 WHERE id=?",(prior["id"],))
                    return {"id":prior["id"]}
                raise HTTPException(409,"This combination already exists.")
            if cid:
                conn.execute("UPDATE school_courses SET class_id=?,subject=?,subject_key=? WHERE id=?",(class_id,subject,subject.lower(),cid))
            else:
                cid=uuid4().hex
                conn.execute("INSERT INTO school_courses VALUES(?,?,?,?,1)",(cid,class_id,subject,subject.lower()))
            return {"id":cid}

    @app.post("/admin/school/courses",status_code=201)
    def create_course(body: Course,user=Depends(admin)):
        return save_course(body,user)

    @app.put("/admin/school/courses/{cid}")
    def change_course(cid: str,body: Course,user=Depends(admin)):
        return save_course(body,user,cid)

    @app.delete("/admin/school/courses/{cid}")
    def archive(cid: str,user=Depends(admin)):
        with database.connect(write=True) as conn:
            found(conn.execute(COURSES+" WHERE c.id=? AND s.center_id=?",(cid,user["center_id"])).fetchone(),"Course unavailable.")
            conn.execute("UPDATE school_courses SET active=0 WHERE id=?",(cid,))
        return {"archived":True}

    @app.post("/admin/school/students",status_code=201)
    def enroll(body: Student,user=Depends(admin)):
        with database.connect(write=True) as conn:
            return {"id": save_student(conn, user["center_id"], body)}

    @app.put("/admin/school/students/{uid}")
    def edit_student(uid: str, body: StudentEdit, user=Depends(admin)):
        with database.connect(write=True) as conn:
            return {"id": save_student(conn, user["center_id"], body, uid)}

    @app.post("/admin/school/copies/{sid}/identify")
    def identify(sid: str,retry_of: str | None=None,user=Depends(admin)):
        return resolve_identity(database,storage,sid,user,retry_of=retry_of)

    @app.post("/admin/school/copies/{sid}/confirm")
    def confirm(sid: str,body: ConfirmRoll,user=Depends(admin)):
        return resolve_identity(database,storage,sid,user,manual=body.roll,selected_id=body.student_id)

    @app.get("/admin/school/copies/{sid}/crop")
    def inspect(sid: str,user=Depends(admin)):
        with database.connect() as conn:
            row=found(conn.execute("""SELECT f.object_key FROM submission_pages f JOIN submissions s ON s.id=f.submission_id
                JOIN school_copies p ON p.submission_id=s.id WHERE s.id=? AND s.center_id=? AND f.page_number=1""",
                (sid,user["center_id"])).fetchone(),"Copy unavailable.")
        try:
            crop = header_crop(storage,row["object_key"])
        except HeaderReadError as exc:
            issue = ISSUES[exc.args[0]]
            raise HTTPException(issue.status, issue.message) from None
        return Response(crop,media_type="image/jpeg",
                        headers={"Cache-Control":"no-store"})

    def teacher_test(conn,tid,user,revision=None):
        if revision is not None:
            conn.lock_row("SELECT id FROM school_tests WHERE id=?",(tid,)).fetchone()
        test=found(conn.execute(TESTS+" WHERE t.id=? AND s.center_id=? AND c.active=1 AND "+TEACHES,
                                (tid,user["center_id"],user["id"])).fetchone(),"Test unavailable for your assignments.")
        if revision is not None and revision!=test["revision"]:
            raise HTTPException(409,"This draft changed. Reopen it before saving.")
        return test

    @app.get("/teacher/web/tests")
    def teacher_home(user=Depends(teacher)):
        with database.connect() as conn:
            args=(user["center_id"],user["id"])
            courses=[dict(r) for r in conn.execute(COURSES+" WHERE c.active=1 AND s.center_id=? AND "+TEACHES+" ORDER BY grade,section,subject",args)]
            tests=[dict(r) for r in conn.execute("""SELECT t.id,t.title,t.course_id,t.published_key FROM school_tests t
                JOIN school_courses c ON c.id=t.course_id JOIN school_sections s ON s.class_id=c.class_id
                WHERE c.active=1 AND s.center_id=? AND """+TEACHES+" ORDER BY t.created_at DESC",args)]
        return {"courses":courses,"tests":tests,"models":TEACHER_RUBRIC_MODELS,"default_model":DEFAULT_RUBRIC_MODEL}

    @app.post("/teacher/web/tests",status_code=201)
    def create_test(body: NewTest,user=Depends(writer)):
        tid=uuid4().hex
        with database.connect(write=True) as conn:
            found(conn.execute(COURSES+" WHERE c.id=? AND c.active=1 AND s.center_id=? AND "+TEACHES,
                               (body.course_id,user["center_id"],user["id"])).fetchone(),"Course unavailable for your assignments.")
            conn.execute("INSERT INTO school_tests(id,course_id,title,owner_id,created_at) VALUES(?,?,?,?,?)",
                         (tid,body.course_id,label(body.title),user["id"],now()))
        return {"id":tid}

    @app.get("/teacher/web/tests/{tid}")
    def detail(tid: str,user=Depends(teacher)):
        with database.connect() as conn:
            test=teacher_test(conn,tid,user)
            test["rubric"]=json.loads(test.pop("draft_json") or "null")
            return test

    @app.post("/teacher/web/tests/{tid}/pdf")
    def attach_pdf(tid: str,body: KeyPDF,user=Depends(writer)):
        with database.connect() as conn:
            test=teacher_test(conn,tid,user)
        try:
            data=base64.b64decode(body.data,validate=True)
            if not data.startswith(b"%PDF-") or len(data)>app.state.settings.max_upload_bytes:
                raise ValueError("Select a PDF within the upload limit.")
            count=engine.pdf_pages(data)
        except (ValueError,binascii.Error) as exc:
            raise HTTPException(422,str(exc)) from exc
        digest=engine.sha(data)
        key=f"{storage.settings.object_prefix}/lab/{user['center_id']}/keys/{digest}.pdf"
        engine.save_pdf(storage,key,data)
        with database.connect(write=True) as conn:
            test=teacher_test(conn,tid,user,body.revision)
            conn.execute("""INSERT INTO lab_sources VALUES(?,?,?,?,?) ON CONFLICT(center_id,sha) DO NOTHING""",
                         (user["center_id"],digest,test["title"],key,count))
            # Possession of the exact PDF permits reuse of its existing normalized rubric.
            saved=conn.execute("""SELECT id,key_json FROM parsed_keys WHERE pdf_sha256=? AND substr(worksheet_id,1,7)<>'school-'
                                  ORDER BY created_at DESC,id LIMIT 1""",(digest,)).fetchone()
            prior=conn.execute("""SELECT k.id,k.key_json FROM school_test_versions v JOIN parsed_keys k ON k.id=v.key_id
                JOIN school_tests t ON t.id=v.test_id JOIN school_courses c ON c.id=t.course_id
                JOIN school_sections s ON s.class_id=c.class_id WHERE k.pdf_sha256=? AND s.center_id=?
                ORDER BY CASE WHEN t.id=? THEN 0 ELSE 1 END,CASE WHEN t.published_key=v.key_id THEN 0 ELSE 1 END,
                         v.published_at DESC,v.key_id LIMIT 1""",
                (digest,user["center_id"],tid)).fetchone()
            saved=prior or saved
            rubric_metrics.set_origin(conn, tid, "Reused saved rubric" if saved else "Manually prepared rubric",
                                      saved["id"] if saved else None)
            conn.execute("UPDATE school_tests SET pdf_sha=?,draft_json=?,revision=revision+1,parse_started=NULL WHERE id=?",
                         (digest,saved["key_json"] if saved else None,tid))
        return {"reused":bool(saved)}

    @app.get("/teacher/web/tests/{tid}/pdf")
    def view_pdf(tid: str,user=Depends(teacher)):
        with database.connect() as conn:
            test=teacher_test(conn,tid,user)
            source=found(conn.execute("SELECT object_key FROM lab_sources WHERE center_id=? AND sha=?",
                                      (user["center_id"],test["pdf_sha"])).fetchone(),"Upload a key first.")
        return Response(engine.read_object(storage,source["object_key"]),media_type="application/pdf",headers={"Cache-Control":"no-store"})

    @app.post("/teacher/web/tests/{tid}/parse")
    def parse(tid: str,body: RubricGeneration,user=Depends(writer)):
        model = body.model
        if model not in TEACHER_RUBRIC_MODELS:
            raise HTTPException(422,"Choose a rubric model from the available list.")
        config_error = engine.openrouter_config_error()
        if config_error:
            raise HTTPException(503,config_error)
        try:
            fx = rubric_metrics.exchange_rate()
        except ValueError as exc:
            raise HTTPException(503,"Configure a valid INR conversion rate.") from exc
        event_id = uuid4().hex
        with database.connect(write=True) as conn:
            test=teacher_test(conn,tid,user,body.revision)
            source=found(conn.execute("SELECT * FROM lab_sources WHERE center_id=? AND sha=?",
                                      (user["center_id"],test["pdf_sha"])).fetchone(),"Upload the test PDF first.")
            cutoff=(datetime.now(timezone.utc)-timedelta(minutes=10)).isoformat(timespec="seconds")
            if test["parse_started"] and test["parse_started"]>cutoff:
                raise HTTPException(409,"Rubric generation is in progress.")
            conn.execute("UPDATE school_tests SET parse_started=?,revision=revision+1 WHERE id=?",(now(),tid))
            conn.execute("""INSERT INTO school_rubric_generations(id,test_id,model,started_at,status,fx)
                            VALUES(?,?,?,?,'running',?)""",(event_id,tid,model,now(),fx))
        started = time.perf_counter()
        provider_start = provider_seconds = None
        result = {}
        def finish(conn, status):
            usage = result.get("usage")
            if provider_start is None:
                usage = {"cost":0,"prompt_tokens":0,"completion_tokens":0,"total_tokens":0}
            conn.execute("""UPDATE school_rubric_generations SET status=?,elapsed=?,provider_seconds=?,provider=?,
                generation_id=?,usage_json=? WHERE id=?""",(status,time.perf_counter()-started,provider_seconds,
                result.get("provider"),result.get("id"),engine.encoded(usage),event_id))
        try:
            images=engine.pdf_pages(engine.read_object(storage,source["object_key"]),render=True)
            prompt=engine.stage_prompt("rubric")
            provider_start = time.perf_counter()
            try:
                result=engine.call_openrouter(model,prompt,images)
            finally:
                provider_seconds=time.perf_counter()-provider_start
            choice=result["choices"][0]
            if choice.get("finish_reason") in ("length","error","content_filter"):
                raise ValueError("Incomplete rubric")
            value=engine.parse_output("rubric",choice["message"]["content"],source)
            with database.connect(write=True) as conn:
                teacher_test(conn,tid,user,body.revision+1)
                conn.execute("UPDATE school_tests SET draft_json=?,parse_started=NULL,revision=revision+1 WHERE id=?",(engine.encoded(value),tid))
                rubric_metrics.set_origin(conn, tid, "Teacher-generated rubric")
                finish(conn, "done")
        except Exception as exc:
            with database.connect(write=True) as conn:
                finish(conn, "failed")
                conn.execute("UPDATE school_tests SET parse_started=NULL WHERE id=? AND revision=?",(tid,body.revision+1))
            if isinstance(exc,HTTPException):
                raise
            if isinstance(exc,engine.OpenRouterError):
                logging.getLogger(__name__).warning("Teacher rubric %s (%s): %s",event_id,model,exc)
                raise HTTPException(502,str(exc)) from None
            raise HTTPException(502,"Rubric generation failed. Reopen the test to retry or edit manually.") from exc
        return {"generated":True}

    @app.put("/teacher/web/tests/{tid}/draft")
    def save(tid: str,body: RubricEdit,user=Depends(writer)):
        with database.connect(write=True) as conn:
            test=teacher_test(conn,tid,user,body.revision)
            src=found(conn.execute("SELECT page_count FROM lab_sources WHERE sha=? AND center_id=?",
                                   (test["pdf_sha"],user["center_id"])).fetchone(),"Attach a PDF first.")
            if any(i.source_page>src["page_count"] for i in body.rubric.items):
                raise HTTPException(422,"A rubric item cites a page outside the PDF.")
            conn.execute("UPDATE school_tests SET draft_json=?,revision=revision+1,parse_started=NULL WHERE id=?",
                         (engine.encoded(body.rubric.model_dump()),tid))
        return {"saved":True}

    @app.post("/teacher/web/tests/{tid}/publish")
    def publish(tid: str,body: Revision,user=Depends(writer)):
        with database.connect(write=True) as conn:
            test=teacher_test(conn,tid,user,body.revision)
            if not test["pdf_sha"] or not test["draft_json"] or test["parse_started"]:
                raise HTTPException(409,"Review a completed rubric before publishing.")
            rubric=ParsedKey.model_validate_json(test["draft_json"])
            # Pin the same dotted identifiers that the desktop grader validates.
            for item in rubric.items:
                dotted=re.sub(r"\s*\(\s*([A-Za-z0-9]+)\s*\)",r".\1",item.question_id.strip())
                item.question_id=re.sub(r"\s*\.\s*",".",dotted).rstrip(".").lower()
            try:
                rubric=ParsedKey.model_validate(rubric.model_dump())
            except ValueError as exc:
                raise HTTPException(422,"Question IDs must remain distinct in dotted form, for example 1.a.") from exc
            raw=engine.encoded(rubric.model_dump())
            key_id=uuid4().hex
            conn.execute("INSERT INTO parsed_keys VALUES(?,?,?,?,?,?,?,?)",(key_id,"school-"+key_id,test["pdf_sha"],
                         "teacher-v1",raw,engine.sha(raw.encode()),rubric.max_score,now()))
            conn.execute("UPDATE school_tests SET published_key=?,revision=revision+1 WHERE id=?",(key_id,tid))
            conn.execute("INSERT INTO school_test_versions VALUES(?,?,?,?)",(key_id,tid,user["id"],now()))
            rubric_metrics.freeze(conn, key_id, tid)
        return {"key_version":key_id}
