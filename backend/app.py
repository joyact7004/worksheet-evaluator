from contextlib import asynccontextmanager
from datetime import date, datetime
import base64
import binascii
import hashlib
import json
import math
import re
import secrets
import tempfile
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.responses import HTMLResponse
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg import OperationalError

from .config import Settings
from .db import Database
from .models import (
    ApproveRequest, BatchRequest, ClaimRequest, EvaluationRequest, FailureRequest,
    KeyRequest, LeaseRequest, Login, OverrideRequest, ParsedKey, SubmissionRequest, GuestSubmission, IdentificationRequest,
    ClassroomCreate, TeacherCreate, TeacherAccountUpdate, TeacherAssignments, TeacherProfileUpdate, TeacherWebLogin,
    QuestionReviewRequest, ImprovementFeedbackRequest, GuidanceSnapshotRequest, WebPublishRequest,
    SubmissionIdentityUpdate, SchoolTeacherUpdate,
)
from .security import expiry, now, token_hash, verify_password, hash_password
from .storage import LocalStorage, storage_for
from .api_diagnostics import record_api_failure
from .report_data import report_questions
from .report_html import render_report
from .submission_identity import UNKNOWN_NAME, UNKNOWN_CLASS, unassigned_class_id, match_class
from .lab import LabWorker, install_lab
from . import school, rubric_metrics


TEACHER_COOKIE = "alc_teacher_session"
TEACHER_SUBJECT_SCOPE = """ AND (
    NOT EXISTS (SELECT 1 FROM teacher_class_subjects t WHERE t.class_id=m.class_id AND t.user_id=m.user_id)
    OR EXISTS (SELECT 1 FROM teacher_class_subjects t WHERE t.class_id=m.class_id AND t.user_id=m.user_id
               AND t.subject_key=LOWER(TRIM(s.subject)))
)"""
NO_STORE = {"Cache-Control": "no-store"}


def new_id():
    return uuid4().hex


def get_or_404(row, detail="Resource not found"):
    if row is None:
        raise HTTPException(404, detail)
    return dict(row)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def create_app(settings=None):
    settings = settings or Settings.from_environment()
    database = Database(settings.database_url, settings.database_schema)

    @asynccontextmanager
    async def lifespan(app):
        database.initialize()
        with lab_worker.lifespan():
            yield

    app = FastAPI(title="ALC Worksheet Evaluator", version="0.1.0", lifespan=lifespan)
    storage = storage_for(settings)
    lab_worker = LabWorker(database, storage)
    bearer = HTTPBearer(auto_error=False)
    app.state.database = database
    app.state.storage = storage
    app.state.settings = settings

    @app.exception_handler(OperationalError)
    async def database_unavailable(request: Request, exc: OperationalError):
        reference = new_id()[:12]
        record_api_failure(request, exc, reference)
        return JSONResponse(status_code=503, content={
            "detail": f"Database connection unavailable. Please retry. Reference {reference}",
            "error_reference": reference,
        })

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        reference = new_id()[:12]
        record_api_failure(request, exc, reference)
        return JSONResponse(status_code=500, content={
            "detail": f"Backend error. Reference {reference}", "error_reference": reference,
        })

    def session_user(token):
        if not token or len(token) > 128:
            return None
        with database.connect() as conn:
            row = conn.execute(
                """SELECT u.id,u.center_id,u.name,u.email,u.role,c.timezone
                   FROM sessions s JOIN users u ON u.id=s.user_id JOIN centers c ON c.id=u.center_id
                   WHERE s.token_hash=? AND s.expires_at>? AND u.active=1""",
                (token_hash(token), now()),
            ).fetchone()
        return dict(row) if row is not None else None

    def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if credentials is None:
            raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
        user = session_user(credentials.credentials)
        if user is None:
            raise HTTPException(401, "Invalid or expired session", headers={"WWW-Authenticate": "Bearer"})
        return user

    def role(required):
        def check(user=Depends(current_user)):
            if user["role"] != required:
                raise HTTPException(403, f"{required} access required")
            return user
        return check

    student = role("STUDENT")
    admin = role("ADMIN")
    teacher = role("TEACHER")
    install_lab(app, database, storage, admin, lab_worker)

    def upload_urls(conn, submission_id):
        pages = conn.execute(
            "SELECT page_number,object_key,content_type FROM submission_pages WHERE submission_id=? ORDER BY page_number",
            (submission_id,),
        ).fetchall()
        return [{
            "page_number": row["page_number"],
            "url": storage.upload_url(row["object_key"], row["content_type"]),
            "headers": storage.upload_headers(row["content_type"]),
        } for row in pages]

    def download_urls(conn, submission_id):
        return [{
            "page_number": row["page_number"], "content_type": row["content_type"],
            "applied_rotation_degrees": row["applied_rotation_degrees"],
            "url": storage.download_url(row["object_key"]),
        } for row in conn.execute(
            """SELECT p.page_number,p.object_key,p.content_type,COALESCE(r.applied_rotation_degrees,0) AS applied_rotation_degrees
               FROM submission_pages p LEFT JOIN submission_page_rotations r USING(submission_id,page_number)
               WHERE p.submission_id=? ORDER BY p.page_number""",
            (submission_id,),
        ).fetchall()]

    def batch_detail(conn, batch_id, user):
        batch = get_or_404(conn.execute(
            "SELECT * FROM batch_jobs WHERE id=? AND center_id=?", (batch_id, user["center_id"])
        ).fetchone(), "Batch not found")
        rows = conn.execute(
            """SELECT i.submission_id,i.state,i.attempts,i.failure_code,i.error,
                      s.worksheet_id,s.worksheet_title,s.subject,s.class_id,s.student_id,s.status AS submission_status,
                      u.name AS student_name,c.name AS class_name,e.id AS evaluation_id,
                      CASE WHEN u.active=0 AND u.email=u.id || '@guest.invalid' THEN 1 ELSE 0 END AS guest,
                      e.ai_score,e.max_score,e.approval_status,d.pending_class_id,pc.name AS pending_class_name
               FROM batch_items i JOIN submissions s ON s.id=i.submission_id
               JOIN users u ON u.id=s.student_id JOIN classes c ON c.id=s.class_id
               LEFT JOIN evaluations e ON e.submission_id=s.id
               LEFT JOIN submission_identity d ON d.submission_id=s.id LEFT JOIN classes pc ON pc.id=d.pending_class_id
               WHERE i.batch_id=? ORDER BY i.submission_id""", (batch_id,),
        ).fetchall()
        items = [dict(row) for row in rows]
        for item in items:
            item["identity_pending"] = bool(item["guest"] and (item["student_name"] == UNKNOWN_NAME
                                       or item["class_id"] == unassigned_class_id(user["center_id"])))
            if item["state"] == "QUEUED":
                item["pages"] = download_urls(conn, item["submission_id"])
                pinned = school.pinned_copy(conn, item["submission_id"])
                if pinned:
                    item["school_key"] = {"id": pinned["key_id"], "sha": pinned["pdf_sha256"],
                        "url": storage.download_url(pinned["object_key"]), "key": json.loads(pinned["key_json"]),
                        "identity_state": pinned["identity_state"]}
        setup_keys = {item["worksheet_id"][7:] for item in items if item["worksheet_id"].startswith("school-")}
        setups = [rubric_metrics.recorded_setup(conn, key, user["center_id"]) for key in sorted(setup_keys)]
        return {"batch": batch, "items": items, "teacher_rubrics": [s for s in setups if s is not None]}

    def item_for_admin(conn, batch_id, submission_id, user, lock=False):
        sql = """SELECT i.*,s.worksheet_id,s.class_id FROM batch_items i
                 JOIN batch_jobs b ON b.id=i.batch_id JOIN submissions s ON s.id=i.submission_id
                 WHERE i.batch_id=? AND i.submission_id=? AND b.center_id=?"""
        execute = conn.lock_row if lock else conn.execute
        return get_or_404(execute(sql, (batch_id, submission_id, user["center_id"])).fetchone(), "Batch item not found")

    def check_lease(item, lease_token):
        if (item["state"] != "QUEUED" or not item["lease_token"]
                or item["lease_token"] != lease_token or item["lease_expires_at"] <= now()):
            raise HTTPException(409, "The evaluation lease is missing, expired or no longer active")

    def finish_batch(conn, batch_id):
        remaining = conn.execute(
            "SELECT COUNT(*) AS count FROM batch_items WHERE batch_id=? AND state='QUEUED'", (batch_id,)
        ).fetchone()["count"]
        if remaining == 0:
            conn.execute("UPDATE batch_jobs SET status='COMPLETED',completed_at=? WHERE id=? AND status='RUNNING'",
                         (now(), batch_id))

    def teacher_evaluation(conn, evaluation_id, user, lock=False):
        sql = """SELECT e.*,s.class_id,s.student_id,s.worksheet_title,s.subject,s.submission_date,
                        u.name AS student_name,(SELECT name FROM classes WHERE id=s.class_id) AS class_name
                 FROM evaluations e JOIN submissions s ON s.id=e.submission_id
                 JOIN users u ON u.id=s.student_id
                 JOIN class_memberships m ON m.class_id=s.class_id
                 WHERE e.id=? AND m.user_id=? AND s.center_id=? AND (u.active<>0 OR u.name<>?)"""
        execute = conn.lock_row if lock else conn.execute
        return get_or_404(execute(sql + TEACHER_SUBJECT_SCOPE, (evaluation_id, user["id"], user["center_id"], UNKNOWN_NAME)).fetchone(),
                          "Evaluation not found")

    def final_question_marks(conn, row, ai):
        snapshot = conn.execute("""SELECT revision,marks_json FROM teacher_question_reviews
            WHERE evaluation_id=? AND revision<=? ORDER BY revision DESC LIMIT 1""",
            (row["id"], row["revision"])).fetchone()
        # An older client may have changed only the overall total. Its question marks are unknown.
        later_total_change = conn.execute("""SELECT revision FROM teacher_overrides
            WHERE evaluation_id=? AND revision>? AND revision<=? AND previous_score<>new_score
            LIMIT 1""", (row["id"], snapshot["revision"] if snapshot else -1, row["revision"])).fetchone()
        if later_total_change:
            return None
        marks = (json.loads(snapshot["marks_json"]) if snapshot else
                 {item["question_id"]: item["awarded_marks"] for item in ai["items"]})
        return marks if math.isclose(math.fsum(marks.values()), row["final_score"], rel_tol=1e-7, abs_tol=1e-6) else None

    def final_question_feedback(conn, row):
        snapshot = conn.execute("""SELECT feedback_json FROM teacher_question_feedback
            WHERE evaluation_id=? AND revision<=? ORDER BY revision DESC LIMIT 1""",
            (row["id"], row["revision"])).fetchone()
        return json.loads(snapshot["feedback_json"]) if snapshot else {}

    def review_detail(conn, row, *, audit=True):
        result = dict(row)
        result["ai_raw_json"] = json.loads(result["ai_raw_json"])
        result["final_question_marks"] = final_question_marks(conn, row, result["ai_raw_json"])
        result["final_question_feedback"] = final_question_feedback(conn, row)
        key = json.loads(conn.execute("SELECT key_json FROM parsed_keys WHERE id=?",
                                      (row["parsed_key_id"],)).fetchone()["key_json"])
        result["question_types"] = {item["question_id"]: item["question_type"] for item in key["items"]}
        result["question_summaries"] = {item["question_id"]: item["question_summary"] for item in key["items"]}
        result.pop("ai_hash", None)
        if not audit:
            return result
        result["question_review_history"] = [
            {"revision": snap["revision"], "marks": json.loads(snap["marks_json"])} for snap in conn.execute(
                "SELECT revision,marks_json FROM teacher_question_reviews WHERE evaluation_id=? AND revision<=? ORDER BY revision",
                (row["id"], row["revision"])).fetchall()]
        result["improvement_feedback"] = [dict(note) for note in conn.execute(
            """SELECT f.*,u.name AS teacher_name FROM ai_improvement_feedback f JOIN users u ON u.id=f.teacher_id
               WHERE f.evaluation_id=? ORDER BY f.created_at,f.id""", (row["id"],)).fetchall()]
        context = conn.execute("""SELECT g.id AS snapshot_id,g.rules_hash,g.rules_json,v.grader_version
            FROM evaluation_grading_guidance v JOIN batch_grading_guidance g ON g.id=v.snapshot_id
            WHERE v.evaluation_id=?""", (row["id"],)).fetchone()
        result["grading_guidance"] = ({"snapshot_id": context["snapshot_id"], "rules_hash": context["rules_hash"],
                                       "grader_version": context["grader_version"], "rules": json.loads(context["rules_json"])}
                                      if context else None)
        return result

    @app.get("/health")
    def health():
        with database.connect() as conn:
            conn.execute("SELECT 1")
        return {"status": "ok", "database": "postgresql" if database.postgres else "sqlite",
                "storage": settings.storage_backend}

    @app.get("/upload", response_class=HTMLResponse)
    def upload_page():
        return HTMLResponse((__import__("pathlib").Path(__file__).parent / "student_upload.html").read_text(encoding="utf-8"))

    def web_teacher(request):
        user = session_user(request.cookies.get(TEACHER_COOKIE))
        return user if user and user["role"] == "TEACHER" else None

    def require_web_teacher(request: Request):
        user = web_teacher(request)
        if not user:
            raise HTTPException(401, "Sign in to continue", headers=NO_STORE)
        return user

    def web_review_writer(request: Request, user=Depends(require_web_teacher)):
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
            raise HTTPException(415, "Use JSON to save the review")
        return user

    @app.get("/", include_in_schema=False)
    def teacher_login_page(request: Request):
        if web_teacher(request):
            return RedirectResponse("/teacher", status_code=303, headers=NO_STORE)
        return FileResponse(Path(__file__).with_name("teacher_login.html"), media_type="text/html", headers=NO_STORE)

    @app.get("/teacher", include_in_schema=False)
    def teacher_queue_page(request: Request):
        if not web_teacher(request):
            return RedirectResponse("/", status_code=303, headers=NO_STORE)
        return FileResponse(Path(__file__).with_name("teacher_queue.html"), media_type="text/html", headers=NO_STORE)

    @app.get("/teacher/tests", include_in_schema=False)
    def teacher_tests_page(request: Request):
        if not web_teacher(request):
            return RedirectResponse("/?view=tests", status_code=303, headers=NO_STORE)
        return FileResponse(Path(__file__).with_name("school.html"), media_type="text/html", headers=NO_STORE)

    @app.get("/teacher/review/{evaluation_id}", include_in_schema=False)
    def teacher_review_page(evaluation_id: str, request: Request):
        user = web_teacher(request)
        if not user:
            return RedirectResponse("/", status_code=303, headers=NO_STORE)
        with database.connect() as conn:
            teacher_evaluation(conn, evaluation_id, user)
        return FileResponse(Path(__file__).with_name("teacher_review.html"), media_type="text/html", headers=NO_STORE)

    @app.post("/teacher/web/login", include_in_schema=False)
    def teacher_web_login(request: Request, body: TeacherWebLogin):
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
            raise HTTPException(415, "Use JSON to sign in")
        result = start_session(body.username, body.password, teacher_only=True)
        response = Response(status_code=204, headers=NO_STORE)
        local_http = request.url.scheme == "http" and request.url.hostname in {"localhost", "127.0.0.1", "::1"}
        response.set_cookie(TEACHER_COOKIE, result["access_token"], max_age=settings.session_ttl_hours * 3600,
                            httponly=True, secure=not local_http, samesite="strict")
        return response

    @app.post("/teacher/web/logout", include_in_schema=False)
    def teacher_web_logout(request: Request):
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
            raise HTTPException(415, "Use JSON to sign out")
        if web_teacher(request):
            with database.connect(write=True) as conn:
                conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(request.cookies[TEACHER_COOKIE]),))
        response = Response(status_code=204, headers=NO_STORE)
        response.delete_cookie(TEACHER_COOKIE)
        return response

    def upload_center(conn, center_id):
        if not center_id:
            centers = conn.execute("SELECT id,timezone FROM centers ORDER BY id LIMIT 2").fetchall()
            if len(centers) != 1:
                raise HTTPException(400, "Please scan the QR code provided by your center.")
            return dict(centers[0])
        return get_or_404(conn.execute("SELECT id,timezone FROM centers WHERE id=?", (center_id,)).fetchone(),
                          "Center not found. Please scan your center's QR code.")

    school.install_school(app, database, storage, admin, require_web_teacher, web_review_writer)

    @app.get("/public/tests")
    def public_tests(center_id: str | None = None):
        with database.connect() as conn:
            center = upload_center(conn, center_id)["id"]
            return {"managed": school.managed(conn,center), "tests": school.public_tests(conn,center)}

    @app.get("/public/center")
    def public_center(center_id: str | None = None):
        with database.connect() as conn:
            return {"center_id": upload_center(conn, center_id)["id"]}

    @app.get("/public/classes")
    def public_classes(center_id: str | None = None):
        with database.connect() as conn:
            center_id = upload_center(conn, center_id)["id"]
            return [dict(row) for row in conn.execute(
                "SELECT id,name,center_id FROM classes WHERE center_id=? AND id<>? ORDER BY name",
                (center_id, unassigned_class_id(center_id))
            ).fetchall()]

    @app.post("/public/submissions", status_code=201)
    def guest_submission(body: GuestSubmission):
        from .security import hash_password
        import httpx
        name = " ".join((body.student_name or "").split()) or UNKNOWN_NAME
        with database.connect() as conn:
            center = upload_center(conn, body.center_id)
            center_id = center["id"]
            test = school.upload_target(conn,body,center_id)
            class_id = test["class_id"] if test else body.class_id or unassigned_class_id(center_id)
            if body.class_id:
                validate_class_ids(conn, [class_id], center_id)
        pages = []
        for page in body.pages:
            try:
                data = base64.b64decode(page.data, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise HTTPException(422, "Invalid image data") from exc
            if not 0 < len(data) <= settings.max_upload_bytes:
                raise HTTPException(413, "Image is empty or exceeds the upload limit")
            pages.append(data)
        sid, uid, timestamp = new_id(), new_id(), now()
        if test:
            uid = "school-pending-" + class_id
            name = UNKNOWN_NAME
        extensions = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
        objects = []
        for n, (page, data) in enumerate(zip(body.pages, pages), 1):
            key = "/".join(filter(None, (settings.object_prefix, "submissions", center_id, sid,
                                          f"page-{n}.{extensions[page.content_type]}")))
            try:
                response = httpx.put(storage.upload_url(key, page.content_type),
                                     headers=storage.upload_headers(page.content_type), content=data, timeout=60)
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise HTTPException(502, "Image upload failed. Please retry.") from exc
            objects.append((n, key, page.content_type, len(data), page.applied_rotation_degrees))
        with database.connect(write=True) as conn:
            if not test and not body.class_id:
                conn.execute("INSERT INTO classes(id,center_id,name) VALUES(?,?,?) ON CONFLICT(id) DO NOTHING",
                             (class_id, center_id, UNKNOWN_CLASS))
            conn.execute("""INSERT INTO users(id,center_id,email,name,password_hash,role,active)
                            VALUES(?,?,?,?,?,'STUDENT',0) ON CONFLICT(id) DO NOTHING""",
                         (uid, center_id, f"{uid}@guest.invalid", name, "" if test else hash_password(secrets.token_urlsafe(24))))
            if body.class_id and not test:
                conn.execute("INSERT INTO class_memberships(class_id,user_id) VALUES(?,?)", (class_id, uid))
            conn.execute("""INSERT INTO submissions(id,center_id,student_id,class_id,worksheet_id,subject,worksheet_title,
                            submission_date,created_at,updated_at,status) VALUES(?,?,?,?,?,?,?,?,?,?,'PENDING')""",
                         (sid, center_id, uid, class_id, "school-"+test["published_key"] if test else "UNIDENTIFIED",
                          test["subject"] if test else "", test["title"] if test else "Awaiting worksheet identification",
                          datetime.now(ZoneInfo(center["timezone"])).date().isoformat(),
                          timestamp, timestamp))
            if test:
                roster={r["roll"]:r["student_id"] for r in conn.execute(
                    "SELECT roll,student_id FROM school_roster WHERE class_id=? AND active=1",(class_id,))}
                conn.execute("""INSERT INTO school_copies(submission_id,test_id,key_id,roster_json,identity_state)
                                VALUES(?,?,?,?,'pending')""",(sid,test["id"],test["published_key"],canonical(roster)))
            for n, key, content_type, size, rotation in objects:
                conn.execute("""INSERT INTO submission_pages(submission_id,page_number,object_key,content_type,byte_size)
                                VALUES(?,?,?,?,?)""", (sid, n, key, content_type, size))
                if rotation:
                    conn.execute("""INSERT INTO submission_page_rotations(submission_id,page_number,applied_rotation_degrees)
                                    VALUES(?,?,?)""", (sid, n, rotation))
        return {"submission_id": sid, "status": "PENDING"}

    @app.put("/student/submissions/{submission_id}/pages/{page_number}")
    async def upload_student_page(submission_id: str, page_number: int, request: Request, user=Depends(student)):
        import httpx
        with database.connect() as conn:
            page = get_or_404(conn.execute(
                """SELECT p.object_key,p.content_type FROM submission_pages p
                   JOIN submissions s ON s.id=p.submission_id
                   WHERE s.id=? AND s.student_id=? AND s.status='UPLOADING' AND p.page_number=?""",
                (submission_id, user["id"], page_number),
            ).fetchone(), "Upload page not found")
        content = bytearray()
        async for chunk in request.stream():
            content.extend(chunk)
            if len(content) > settings.max_upload_bytes:
                raise HTTPException(413, "Image exceeds upload limit")
        if not content:
            raise HTTPException(400, "Empty image")
        headers = storage.upload_headers(page["content_type"])
        if isinstance(storage, LocalStorage):
            # Write through the same local storage path using the signed endpoint.
            url = storage.upload_url(page["object_key"], page["content_type"])
        else:
            url = storage.upload_url(page["object_key"], page["content_type"])
        async with httpx.AsyncClient(timeout=60) as client:
            try:
                response = await client.put(url, headers=headers, content=bytes(content))
            except httpx.HTTPError as exc:
                raise HTTPException(502, "Storage upload failed") from exc
        if response.status_code not in (200, 201):
            raise HTTPException(409 if response.status_code in (409, 412) else 502, "Storage upload failed")
        return {"page_number": page_number, "uploaded": True}

    def start_session(identifier, password, *, teacher_only=False):
        identifier = identifier.strip().lower()
        with database.connect(write=True) as conn:
            sql = """SELECT u.id,u.role,u.password_hash FROM users u
                     WHERE u.active=1 AND (u.email=? OR EXISTS (
                         SELECT 1 FROM teacher_usernames t WHERE t.user_id=u.id AND t.username=?
                     ))"""
            if teacher_only:
                sql += " AND u.role='TEACHER'"
            user = conn.lock_row(sql, (identifier, identifier)).fetchone()
            if user is None or not verify_password(password, user["password_hash"]):
                raise HTTPException(401, "Invalid sign-in details")
            token = secrets.token_urlsafe(48)
            expires = expiry(settings.session_ttl_hours * 3600)
            conn.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
                         (token_hash(token), user["id"], expires))
        return {"access_token": token, "token_type": "bearer", "expires_at": expires, "role": user["role"]}

    @app.post("/auth/login")
    def login(body: Login):
        return start_session(body.email, body.password)

    @app.get("/auth/me")
    def me(user=Depends(current_user)):
        return user

    @app.post("/auth/logout", status_code=204)
    def logout(credentials: HTTPAuthorizationCredentials = Depends(bearer), user=Depends(current_user)):
        with database.connect(write=True) as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(credentials.credentials),))

    @app.get("/classes")
    def classes(user=Depends(current_user)):
        with database.connect() as conn:
            if user["role"] == "ADMIN":
                rows = conn.execute("SELECT id,name FROM classes WHERE center_id=? AND id<>?",
                                    (user["center_id"], unassigned_class_id(user["center_id"]))).fetchall()
            else:
                rows = conn.execute(
                    """SELECT c.id,c.name FROM classes c JOIN class_memberships m ON m.class_id=c.id
                       WHERE m.user_id=? AND c.center_id=?""", (user["id"], user["center_id"]),
                ).fetchall()
        return [dict(row) for row in rows]

    def validate_class_ids(conn, ids, center_id):
        for class_id in ids:
            if (class_id == unassigned_class_id(center_id) or
                    conn.execute("SELECT id FROM classes WHERE id=? AND center_id=?", (class_id, center_id)).fetchone() is None):
                raise HTTPException(422, "A selected class does not belong to your center")

    @app.post("/admin/classes", status_code=201)
    def create_class(body: ClassroomCreate, user=Depends(admin)):
        name = body.class_name
        if not name.lower().startswith("class "):
            name = "Class " + name
        name += " " + body.section
        with database.connect(write=True) as conn:
            conn.lock_row("SELECT id FROM centers WHERE id=?", (user["center_id"],)).fetchone()
            if conn.execute("SELECT id FROM classes WHERE center_id=? AND LOWER(name)=LOWER(?)",
                            (user["center_id"], name)).fetchone():
                raise HTTPException(409, "This class and section already exist")
            class_id = new_id()
            conn.execute("INSERT INTO classes(id,center_id,name) VALUES(?,?,?)", (class_id, user["center_id"], name))
        return {"id": class_id, "name": name}

    @app.get("/admin/teachers")
    def list_teachers(user=Depends(admin)):
        with database.connect() as conn:
            teachers = [dict(row) for row in conn.execute(
                """SELECT u.id,u.name,t.username,
                   CASE WHEN u.email=u.id || '@teacher.invalid' THEN NULL ELSE u.email END AS email
                   FROM users u LEFT JOIN teacher_usernames t ON t.user_id=u.id
                   WHERE u.center_id=? AND u.role='TEACHER' AND u.active=1 ORDER BY u.name""",
                (user["center_id"],)).fetchall()]
            assignments = conn.execute("""SELECT m.user_id,m.class_id,t.subject FROM class_memberships m
                JOIN users u ON u.id=m.user_id JOIN classes c ON c.id=m.class_id
                LEFT JOIN teacher_class_subjects t ON t.user_id=m.user_id AND t.class_id=m.class_id
                WHERE u.center_id=? AND c.center_id=? AND u.role='TEACHER' ORDER BY c.name,t.subject""",
                (user["center_id"], user["center_id"])).fetchall()
        for item in teachers:
            item["assignments"] = [{"class_id": row["class_id"], "subject": row["subject"]}
                                   for row in assignments if row["user_id"] == item["id"]]
            item["class_ids"] = list(dict.fromkeys(row["class_id"] for row in item["assignments"]))
        return teachers

    def set_teacher_username(conn, teacher_id, username):
        if conn.execute("SELECT id FROM users WHERE LOWER(email)=? AND id<>?",(username,teacher_id)).fetchone():
            raise HTTPException(409,"This username is already in use")
        conn.execute("DELETE FROM teacher_usernames WHERE user_id=?", (teacher_id,))
        inserted = conn.execute("""INSERT INTO teacher_usernames(user_id,username) VALUES(?,?)
                                   ON CONFLICT(username) DO NOTHING""", (teacher_id, username))
        if inserted.rowcount != 1:
            raise HTTPException(409, "This username is already in use")

    @app.post("/admin/teachers", status_code=201)
    def create_teacher(body: TeacherCreate, user=Depends(admin)):
        uid = new_id()
        password_hash = hash_password(body.password)
        with database.connect(write=True) as conn:
            validate_class_ids(conn, body.class_ids, user["center_id"])
            inserted = conn.execute("""INSERT INTO users(id,center_id,email,name,password_hash,role,active)
                VALUES(?,?,?,?,?,'TEACHER',1) ON CONFLICT(email) DO NOTHING""",
                (uid, user["center_id"], body.email or f"{uid}@teacher.invalid", body.name, password_hash))
            if inserted.rowcount != 1:
                raise HTTPException(409, "An account with this email already exists")
            if body.username is not None:
                set_teacher_username(conn, uid, body.username)
            for class_id in body.class_ids:
                conn.execute("INSERT INTO class_memberships(class_id,user_id) VALUES(?,?)", (class_id, uid))
        return {"id": uid, "name": body.name, "email": body.email, "username": body.username, "class_ids": body.class_ids}

    def lock_teacher(conn, teacher_id, center_id):
        get_or_404(conn.lock_row("SELECT id FROM users WHERE id=? AND center_id=? AND role='TEACHER' AND active=1",
                                 (teacher_id, center_id)).fetchone(), "Teacher not found")

    def save_school_teacher(body,user,uid=None):
        if not body.username or (not uid and not body.password):
            raise HTTPException(422,"Enter a username and an initial password for a new teacher.")
        try:
            profile=TeacherProfileUpdate(username=body.username,assignments=body.assignments)
        except ValueError as exc:
            raise HTTPException(422,"Select distinct subjects or an existing all-subjects assignment.") from exc
        secret=hash_password(body.password) if body.password else None
        with database.connect(write=True) as conn:
            class_ids=list(dict.fromkeys(a.class_id for a in profile.assignments))
            validate_class_ids(conn,class_ids,user["center_id"])
            if uid:
                lock_teacher(conn,uid,user["center_id"])
                conn.execute("UPDATE users SET name=?,password_hash=COALESCE(?,password_hash) WHERE id=?",(body.name,secret,uid))
                if secret:
                    conn.execute("DELETE FROM sessions WHERE user_id=?",(uid,))
            else:
                uid=new_id()
                conn.execute("""INSERT INTO users(id,center_id,email,name,password_hash,role) VALUES(?,?,?,?,?,'TEACHER')""",
                             (uid,user["center_id"],uid+"@teacher.invalid",body.name,secret))
            for a in profile.assignments:
                exists=conn.execute("""SELECT 1 FROM class_memberships m LEFT JOIN teacher_class_subjects x
                    ON m.class_id=x.class_id AND m.user_id=x.user_id WHERE m.user_id=? AND m.class_id=?
                    AND COALESCE(x.subject_key,'')=?""",(uid,a.class_id,(a.subject or "").lower())).fetchone()
                if not exists and (not a.subject or not conn.execute(
                    "SELECT id FROM school_courses WHERE class_id=? AND subject_key=? AND active=1",
                    (a.class_id,a.subject.lower())).fetchone()):
                    raise HTTPException(422,"Choose an active class, section and subject combination.")
            set_teacher_username(conn,uid,body.username)
            conn.execute("DELETE FROM class_memberships WHERE user_id=?",(uid,))
            for cid in class_ids:
                conn.execute("INSERT INTO class_memberships VALUES(?,?)",(cid,uid))
            for a in profile.assignments:
                if a.subject:
                    conn.execute("INSERT INTO teacher_class_subjects VALUES(?,?,?,?)",(a.class_id,uid,a.subject,a.subject.lower()))
        return {"id":uid}

    @app.post("/admin/school/teachers",status_code=201)
    def new_school_teacher(body: SchoolTeacherUpdate,user=Depends(admin)):
        return save_school_teacher(body,user)

    @app.put("/admin/school/teachers/{uid}")
    def edit_school_teacher(uid: str,body: SchoolTeacherUpdate,user=Depends(admin)):
        return save_school_teacher(body,user,uid)

    @app.put("/admin/teachers/{teacher_id}")
    def edit_teacher(teacher_id: str, body: TeacherAccountUpdate, user=Depends(admin)):
        password_hash = hash_password(body.password) if body.password is not None else None
        with database.connect(write=True) as conn:
            lock_teacher(conn, teacher_id, user["center_id"])
            if body.username is not None:
                set_teacher_username(conn, teacher_id, body.username)
            conn.execute("UPDATE users SET name=?, password_hash=COALESCE(?,password_hash) WHERE id=?",
                         (body.name, password_hash, teacher_id))
            if password_hash is not None:
                conn.execute("DELETE FROM sessions WHERE user_id=?", (teacher_id,))
        return {"id": teacher_id, "name": body.name}

    @app.delete("/admin/teachers/{teacher_id}", status_code=204)
    def delete_teacher(teacher_id: str, user=Depends(admin)):
        with database.connect(write=True) as conn:
            get_or_404(conn.lock_row("SELECT id FROM users WHERE id=? AND center_id=? AND role='TEACHER'",
                                     (teacher_id, user["center_id"])).fetchone(), "Teacher not found")
            conn.execute("UPDATE users SET active=0 WHERE id=?", (teacher_id,))
            conn.execute("DELETE FROM sessions WHERE user_id=?", (teacher_id,))
            conn.execute("DELETE FROM class_memberships WHERE user_id=?", (teacher_id,))
            conn.execute("DELETE FROM teacher_usernames WHERE user_id=?", (teacher_id,))

    @app.put("/admin/teachers/{teacher_id}/assignments")
    def update_teacher_profile(teacher_id: str, body: TeacherProfileUpdate, user=Depends(admin)):
        class_ids = list(dict.fromkeys(assignment.class_id for assignment in body.assignments))
        with database.connect(write=True) as conn:
            lock_teacher(conn, teacher_id, user["center_id"])
            validate_class_ids(conn, class_ids, user["center_id"])
            if body.username is not None:
                set_teacher_username(conn, teacher_id, body.username)
            conn.execute("DELETE FROM class_memberships WHERE user_id=?", (teacher_id,))
            for class_id in class_ids:
                conn.execute("INSERT INTO class_memberships(class_id,user_id) VALUES(?,?)", (class_id, teacher_id))
            for assignment in body.assignments:
                if assignment.subject is not None:
                    conn.execute("""INSERT INTO teacher_class_subjects(class_id,user_id,subject,subject_key)
                        VALUES(?,?,?,?)""", (assignment.class_id, teacher_id, assignment.subject, assignment.subject.lower()))
        return {"id": teacher_id, "assignments": [a.model_dump() for a in body.assignments]}

    @app.put("/admin/teachers/{teacher_id}/classes")
    def assign_teacher(teacher_id: str, body: TeacherAssignments, user=Depends(admin)):
        with database.connect(write=True) as conn:
            lock_teacher(conn, teacher_id, user["center_id"])
            validate_class_ids(conn, body.class_ids, user["center_id"])
            current = {row["class_id"] for row in conn.execute(
                "SELECT class_id FROM class_memberships WHERE user_id=?", (teacher_id,)).fetchall()}
            requested = set(body.class_ids)
            for class_id in current - requested:
                conn.execute("DELETE FROM class_memberships WHERE user_id=? AND class_id=?", (teacher_id, class_id))
            for class_id in requested - current:
                conn.execute("INSERT INTO class_memberships(class_id,user_id) VALUES(?,?)", (class_id, teacher_id))
        return {"id": teacher_id, "class_ids": body.class_ids}

    @app.put("/storage/{key:path}")
    async def local_upload(key: str, request: Request, expires: int, content_type: str, signature: str):
        if not isinstance(storage, LocalStorage):
            raise HTTPException(404, "Use the signed object-storage URL")
        storage.verify("PUT", key, expires, content_type, signature)
        size = await storage.upload(key, request, content_type)
        return {"byte_size": size}

    @app.get("/storage/{key:path}")
    def local_download(key: str, expires: int, content_type: str, signature: str):
        if not isinstance(storage, LocalStorage):
            raise HTTPException(404, "Use the signed object-storage URL")
        storage.verify("GET", key, expires, content_type, signature)
        path = storage.path(key)
        if not path.is_file():
            raise HTTPException(404, "Image not found")
        return FileResponse(path)

    @app.post("/student/submissions", status_code=201)
    def reserve_submission(body: SubmissionRequest, user=Depends(student)):
        sid = new_id()
        timestamp = now()
        selected_date = datetime.now(ZoneInfo(user["timezone"])).date().isoformat()
        with database.connect(write=True) as conn:
            membership = conn.execute(
                """SELECT c.id FROM classes c JOIN class_memberships m ON m.class_id=c.id
                   WHERE c.id=? AND c.center_id=? AND m.user_id=?""",
                (body.class_id, user["center_id"], user["id"]),
            ).fetchone()
            if membership is None:
                raise HTTPException(403, "Student is not assigned to this class")
            conn.execute(
                """INSERT INTO submissions(id,center_id,student_id,class_id,worksheet_id,subject,worksheet_title,
                          submission_date,created_at,updated_at,status) VALUES(?,?,?,?,?,?,?,?,?,?,'UPLOADING')""",
                (sid, user["center_id"], user["id"], body.class_id, body.worksheet_id, body.subject,
                 body.worksheet_title, selected_date, timestamp, timestamp),
            )
            extensions = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
            for number, page in enumerate(body.pages, 1):
                prefix = "/".join(filter(None, (settings.object_prefix, "submissions", user["center_id"], sid)))
                key = f"{prefix}/page-{number}.{extensions[page.content_type]}"
                conn.execute("INSERT INTO submission_pages(submission_id,page_number,object_key,content_type) VALUES(?,?,?,?)",
                             (sid, number, key, page.content_type))
            urls = upload_urls(conn, sid)
        return {"submission_id": sid, "status": "UPLOADING", "submission_date": selected_date, "pages": urls}

    @app.post("/student/submissions/{submission_id}/upload-urls")
    def refresh_upload_urls(submission_id: str, user=Depends(student)):
        with database.connect() as conn:
            row = get_or_404(conn.execute("SELECT status FROM submissions WHERE id=? AND student_id=?",
                                           (submission_id, user["id"])).fetchone())
            if row["status"] != "UPLOADING":
                raise HTTPException(409, "Submission has already been finalized")
            return {"submission_id": submission_id, "pages": upload_urls(conn, submission_id)}

    @app.post("/student/submissions/{submission_id}/complete")
    def complete_submission(submission_id: str, user=Depends(student)):
        with database.connect(write=True) as conn:
            row = get_or_404(conn.lock_row("SELECT * FROM submissions WHERE id=? AND student_id=?",
                                           (submission_id, user["id"])).fetchone())
            if row["status"] != "UPLOADING":
                return {"submission_id": submission_id, "status": row["status"]}
            pages = conn.execute("SELECT * FROM submission_pages WHERE submission_id=?", (submission_id,)).fetchall()
            for page in pages:
                try:
                    size = storage.stat(page["object_key"])
                except FileNotFoundError as exc:
                    raise HTTPException(409, f"Page {page['page_number']} has not been uploaded") from exc
                if not 0 < size <= settings.max_upload_bytes:
                    raise HTTPException(409, f"Page {page['page_number']} has an invalid size")
                conn.execute("UPDATE submission_pages SET byte_size=? WHERE submission_id=? AND page_number=?",
                             (size, submission_id, page["page_number"]))
            conn.execute("UPDATE submissions SET status='PENDING',updated_at=? WHERE id=?", (now(), submission_id))
        return {"submission_id": submission_id, "status": "PENDING"}

    @app.get("/student/submissions")
    def student_submissions(user=Depends(student)):
        with database.connect() as conn:
            rows = conn.execute(
                """SELECT s.id,s.worksheet_id,s.worksheet_title,s.subject,s.submission_date,s.status,
                          e.approval_status
                   FROM submissions s LEFT JOIN evaluations e ON e.submission_id=s.id
                   WHERE s.student_id=? ORDER BY s.created_at DESC""", (user["id"],),
            ).fetchall()
        return [dict(row) for row in rows]

    @app.get("/student/submissions/{submission_id}/report")
    def student_report(submission_id: str, user=Depends(student)):
        with database.connect() as conn:
            row = get_or_404(conn.execute(
                """SELECT e.id AS evaluation_id,e.id,e.revision,e.ai_raw_json,e.parsed_key_id,s.worksheet_title,s.subject,e.final_score,e.max_score,
                          e.final_remarks,e.approved_at
                   FROM evaluations e JOIN submissions s ON s.id=e.submission_id
                   WHERE s.id=? AND s.student_id=? AND e.approval_status='APPROVED'""",
                (submission_id, user["id"]),
            ).fetchone(), "Approved report is not available")
            ai = json.loads(row.pop("ai_raw_json"))
            marks = final_question_marks(conn, row, ai)
            key = json.loads(conn.execute("SELECT key_json FROM parsed_keys WHERE id=?",
                                          (row.pop("parsed_key_id"),)).fetchone()["key_json"])
            summaries = {item["question_id"]: item["question_summary"] for item in key["items"]}
            row["questions"] = report_questions(ai, marks, summaries, final_question_feedback(conn, row))
            row.pop("id")
            row.pop("revision")
            row["question_marks"] = ([{"question_id": item["question_id"], "final_marks": marks[item["question_id"]],
                                       "max_marks": item["max_marks"]} for item in ai["items"]]
                                     if marks is not None else None)
        return row

    @app.get("/admin/batch-preview")
    def batch_preview(date: date, user=Depends(admin)):
        with database.connect() as conn:
            rows = conn.execute(
                """SELECT worksheet_id,worksheet_title,COUNT(*) AS pending_count FROM submissions
                   WHERE center_id=? AND submission_date=? AND status='PENDING'
                   GROUP BY worksheet_id,worksheet_title ORDER BY worksheet_id""",
                (user["center_id"], date.isoformat()),
            ).fetchall()
            dates = conn.execute("""SELECT submission_date,COUNT(*) AS pending_count FROM submissions
                WHERE center_id=? AND status='PENDING' GROUP BY submission_date ORDER BY submission_date DESC""",
                (user["center_id"],)).fetchall()
        return {"date": date, "pending_count": sum(row["pending_count"] for row in rows),
                "unique_worksheets": len({row["worksheet_id"] for row in rows}),
                "worksheets": [dict(row) for row in rows], "pending_dates": [dict(row) for row in dates]}

    @app.post("/admin/batches", status_code=201)
    def start_batch(body: BatchRequest, user=Depends(admin)):
        bid, timestamp = new_id(), now()
        selected_date = body.date.isoformat()
        with database.connect(write=True) as conn:
            inserted = conn.execute(
                """INSERT INTO batch_jobs(id,center_id,created_by,selected_date,idempotency_key,status,created_at)
                   VALUES(?,?,?,?,?,'RUNNING',?) ON CONFLICT(center_id,idempotency_key) DO NOTHING""",
                (bid, user["center_id"], user["id"], selected_date, body.idempotency_key, timestamp),
            ).rowcount
            if not inserted:
                existing = conn.execute("SELECT id,selected_date FROM batch_jobs WHERE center_id=? AND idempotency_key=?",
                                        (user["center_id"], body.idempotency_key)).fetchone()
                if existing["selected_date"] != selected_date:
                    raise HTTPException(409, "Idempotency key reused for another date")
                return batch_detail(conn, existing["id"], user)
            candidates = conn.execute(
                "SELECT id FROM submissions WHERE center_id=? AND submission_date=? AND status='PENDING' ORDER BY id",
                (user["center_id"], selected_date),
            ).fetchall()
            for candidate in candidates:
                sid = candidate["id"]
                if conn.execute("UPDATE submissions SET status='QUEUED',updated_at=? WHERE id=? AND status='PENDING'",
                                (timestamp, sid)).rowcount:
                    conn.execute("INSERT INTO batch_items(batch_id,submission_id,state) VALUES(?,?,'QUEUED')", (bid, sid))
            finish_batch(conn, bid)
            return batch_detail(conn, bid, user)

    @app.get("/admin/batches/{batch_id}")
    def get_batch(batch_id: str, user=Depends(admin)):
        with database.connect() as conn:
            return batch_detail(conn, batch_id, user)

    @app.get("/admin/batches")
    def list_batches(date: date | None = None, user=Depends(admin)):
        sql = """SELECT b.id,b.selected_date,b.status,b.created_at,b.completed_at,
                        COUNT(i.submission_id) AS total_count,
                        SUM(CASE WHEN i.state='EVALUATED' THEN 1 ELSE 0 END) AS evaluated_count,
                        SUM(CASE WHEN i.state='FAILED' THEN 1 ELSE 0 END) AS failed_count
                 FROM batch_jobs b LEFT JOIN batch_items i ON i.batch_id=b.id WHERE b.center_id=?"""
        params = [user["center_id"]]
        if date is not None:
            sql += " AND b.selected_date=?"
            params.append(date.isoformat())
        sql += " GROUP BY b.id,b.selected_date,b.status,b.created_at,b.completed_at ORDER BY b.created_at DESC"
        with database.connect() as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    @app.post("/admin/submissions/{submission_id}/retry")
    def retry_submission(submission_id: str, user=Depends(admin)):
        with database.connect(write=True) as conn:
            row = get_or_404(conn.lock_row("SELECT status FROM submissions WHERE id=? AND center_id=?",
                                           (submission_id, user["center_id"])).fetchone())
            if row["status"] == "PENDING":
                return {"submission_id": submission_id, "status": "PENDING"}
            if row["status"] != "FAILED":
                raise HTTPException(409, "Only failed submissions can be returned to pending")
            conn.execute("UPDATE submissions SET status='PENDING',failure_code=NULL,updated_at=? WHERE id=?",
                         (now(), submission_id))
        return {"submission_id": submission_id, "status": "PENDING"}

    @app.get("/admin/parsed-keys")
    def get_parsed_key(worksheet_id: str, pdf_sha256: str, parser_version: str, user=Depends(admin)):
        with database.connect() as conn:
            if worksheet_id.startswith("school-"):
                get_or_404(conn.execute("""SELECT v.key_id FROM school_test_versions v JOIN school_tests t ON t.id=v.test_id
                    JOIN school_courses c ON c.id=t.course_id JOIN school_sections s ON s.class_id=c.class_id
                    WHERE v.key_id=? AND s.center_id=?""", (worksheet_id[7:], user["center_id"])).fetchone(), "Parsed key not found")
            row = get_or_404(conn.execute(
                """SELECT id,key_hash,key_json,max_score FROM parsed_keys
                   WHERE worksheet_id=? AND pdf_sha256=? AND parser_version=?""",
                (worksheet_id, pdf_sha256, parser_version),
            ).fetchone(), "Parsed key not found")
        return {"parsed_key_id": row["id"], "key_hash": row["key_hash"], "max_score": row["max_score"],
                "key": json.loads(row["key_json"])}

    def submission_identity_rows(conn, center_id, condition, value):
        rows = conn.execute("""SELECT s.id AS submission_id,s.submission_date,s.status,s.failure_code,
                   s.worksheet_id,s.worksheet_title,s.subject,s.class_id,u.name AS student_name,c.name AS class_name,
                   CASE WHEN u.active=0 AND u.email=u.id || '@guest.invalid' THEN 1 ELSE 0 END AS guest,
                   e.id AS evaluation_id,e.approval_status,d.detected_student_name,d.detected_class_label,d.detected_section,
                   d.pending_class_id,pc.name AS pending_class_name
            FROM submissions s JOIN users u ON u.id=s.student_id JOIN classes c ON c.id=s.class_id
            LEFT JOIN evaluations e ON e.submission_id=s.id LEFT JOIN submission_identity d ON d.submission_id=s.id
            LEFT JOIN classes pc ON pc.id=d.pending_class_id
            WHERE s.center_id=? AND """ + condition + " ORDER BY s.created_at DESC", (center_id, value)).fetchall()
        result = [dict(row) for row in rows]
        for row in result:
            row["identity_pending"] = bool(row["guest"] and (row["student_name"] == UNKNOWN_NAME
                                      or row["class_id"] == unassigned_class_id(center_id)))
        return result

    @app.get("/admin/submissions")
    def admin_submissions(date: date, user=Depends(admin)):
        with database.connect() as conn:
            return submission_identity_rows(conn, user["center_id"], "s.submission_date=?", date.isoformat())

    @app.get("/admin/submissions/{submission_id}")
    def admin_submission(submission_id: str, user=Depends(admin)):
        with database.connect() as conn:
            rows = submission_identity_rows(conn, user["center_id"], "s.id=?", submission_id)
            row = get_or_404(rows[0] if rows else None, "Submission not found")
            row["pages"] = download_urls(conn, submission_id)
            return row

    def set_guest_class(conn, submission_id, student_id, class_id):
        conn.execute("UPDATE submissions SET class_id=?,updated_at=? WHERE id=?", (class_id, now(), submission_id))
        conn.execute("DELETE FROM class_memberships WHERE user_id=?", (student_id,))
        conn.execute("INSERT INTO class_memberships(class_id,user_id) VALUES(?,?)", (class_id, student_id))

    def apply_pending_class(conn, submission_id):
        row = conn.execute("""SELECT d.pending_class_id,s.student_id FROM submission_identity d
            JOIN submissions s ON s.id=d.submission_id WHERE d.submission_id=?""", (submission_id,)).fetchone()
        if row and row["pending_class_id"]:
            set_guest_class(conn, submission_id, row["student_id"], row["pending_class_id"])
            conn.execute("UPDATE submission_identity SET pending_class_id=NULL WHERE submission_id=?", (submission_id,))
            return True
        return False

    @app.put("/admin/submissions/{submission_id}/identity")
    def edit_submission_identity(submission_id: str, body: SubmissionIdentityUpdate, user=Depends(admin)):
        with database.connect(write=True) as conn:
            row = get_or_404(conn.lock_row("""SELECT s.id,s.student_id,s.class_id,s.status,u.email,u.active
                FROM submissions s JOIN users u ON u.id=s.student_id WHERE s.id=? AND s.center_id=?""",
                (submission_id, user["center_id"])).fetchone(), "Submission not found")
            if row["active"] or row["email"] != f'{row["student_id"]}@guest.invalid':
                raise HTTPException(409, "Only camera-uploaded student identities can be edited here")
            if school.pinned_copy(conn,submission_id):
                raise HTTPException(409,"Use the roll review in Class & teacher management for this test.")
            if body.class_id is not None:
                validate_class_ids(conn, [body.class_id], user["center_id"])
                if row["status"] == "QUEUED":
                    # Keep the current grading scope stable until the in-progress evaluation is committed.
                    pending = body.class_id if body.class_id != row["class_id"] else None
                    conn.execute("""INSERT INTO submission_identity(submission_id,detected_student_name,detected_class_label,
                        detected_section,pending_class_id) VALUES(?,'','','',?) ON CONFLICT(submission_id)
                        DO UPDATE SET pending_class_id=excluded.pending_class_id""", (submission_id, pending))
                elif body.class_id != row["class_id"]:
                    set_guest_class(conn, submission_id, row["student_id"], body.class_id)
            if body.student_name is not None:
                conn.execute("UPDATE users SET name=? WHERE id=?", (body.student_name, row["student_id"]))
                conn.execute("UPDATE submissions SET updated_at=? WHERE id=?", (now(), submission_id))
            return submission_identity_rows(conn, user["center_id"], "s.id=?", submission_id)[0]

    @app.get("/admin/evaluations/{evaluation_id}")
    def admin_evaluation(evaluation_id: str, user=Depends(admin)):
        with database.connect() as conn:
            row = get_or_404(conn.execute(
                """SELECT e.*,s.class_id,s.student_id,s.subject,s.worksheet_title,u.name AS student_name FROM evaluations e
                   JOIN submissions s ON s.id=e.submission_id JOIN users u ON u.id=s.student_id WHERE e.id=? AND s.center_id=?""",
                (evaluation_id, user["center_id"]),
            ).fetchone(), "Evaluation not found")
            result = review_detail(conn, row)
            result["pages"] = download_urls(conn, row["submission_id"])
            result["overrides"] = [dict(event) for event in conn.execute(
                "SELECT * FROM teacher_overrides WHERE evaluation_id=? ORDER BY revision", (evaluation_id,)
            ).fetchall()]
        return result

    @app.post("/admin/batches/{batch_id}/items/{submission_id}/claim")
    def claim(batch_id: str, submission_id: str, body: ClaimRequest, user=Depends(admin)):
        with database.connect(write=True) as conn:
            item = item_for_admin(conn, batch_id, submission_id, user, lock=True)
            if item["state"] != "QUEUED":
                raise HTTPException(409, "Batch item is already terminal")
            if item["lease_token"] and item["lease_expires_at"] > now():
                if item["lease_owner"] != body.worker_id:
                    raise HTTPException(409, "Batch item is leased by another worker")
                token = item["lease_token"]
            else:
                token = secrets.token_urlsafe(32)
                conn.execute("""UPDATE batch_items SET lease_owner=?,lease_token=?,attempts=attempts+1
                                WHERE batch_id=? AND submission_id=?""",
                             (body.worker_id, token, batch_id, submission_id))
            expires_at = expiry(settings.item_lease_seconds)
            conn.execute("UPDATE batch_items SET lease_expires_at=? WHERE batch_id=? AND submission_id=?",
                         (expires_at, batch_id, submission_id))
            return {"lease_token": token, "expires_at": expires_at, "pages": download_urls(conn, submission_id)}

    @app.post("/admin/batches/{batch_id}/items/{submission_id}/renew")
    def renew(batch_id: str, submission_id: str, body: LeaseRequest, user=Depends(admin)):
        with database.connect(write=True) as conn:
            item = item_for_admin(conn, batch_id, submission_id, user, lock=True)
            check_lease(item, body.lease_token)
            expires_at = expiry(settings.item_lease_seconds)
            conn.execute("UPDATE batch_items SET lease_expires_at=? WHERE batch_id=? AND submission_id=?",
                         (expires_at, batch_id, submission_id))
        return {"expires_at": expires_at}

    @app.put("/admin/batches/{batch_id}/items/{submission_id}/identification")
    def identify_submission(batch_id: str, submission_id: str, body: IdentificationRequest, user=Depends(admin)):
        with database.connect(write=True) as conn:
            item = item_for_admin(conn, batch_id, submission_id, user, lock=True)
            check_lease(item, body.lease_token)
            if school.pinned_copy(conn,submission_id):
                raise HTTPException(409,"This submission uses a published test and section roster.")
            if body.worksheet_id is not None:
                if item["worksheet_id"] not in ("UNIDENTIFIED", body.worksheet_id):
                    raise HTTPException(409, "Worksheet identification already set")
                conn.execute("""UPDATE submissions SET worksheet_id=?,subject=?,worksheet_title=?,updated_at=? WHERE id=?""",
                             (body.worksheet_id, body.subject, body.worksheet_title, now(), submission_id))
            if any(field is not None for field in (body.student_name, body.class_label, body.section)):
                student_row = conn.execute("""SELECT u.id,u.name,u.email,u.active FROM users u
                    JOIN submissions s ON s.student_id=u.id WHERE s.id=?""", (submission_id,)).fetchone()
                if not student_row["active"] and student_row["email"] == f'{student_row["id"]}@guest.invalid':
                    name = " ".join((body.student_name or "").split())
                    class_label, section = (body.class_label or "").strip(), (body.section or "").strip()
                    conn.execute("""INSERT INTO submission_identity(submission_id,detected_student_name,detected_class_label,
                        detected_section) VALUES(?,?,?,?) ON CONFLICT(submission_id)
                        DO UPDATE SET detected_student_name=excluded.detected_student_name,
                        detected_class_label=excluded.detected_class_label,detected_section=excluded.detected_section""",
                        (submission_id, name, class_label, section))
                    if student_row["name"] == UNKNOWN_NAME and name:
                        conn.execute("UPDATE users SET name=? WHERE id=?", (name, student_row["id"]))
                    if item["worksheet_id"] == "UNIDENTIFIED":
                        manual_class_applied = apply_pending_class(conn, submission_id)
                        if not manual_class_applied and item["class_id"] == unassigned_class_id(user["center_id"]):
                            classes = conn.execute("SELECT id,name FROM classes WHERE center_id=? AND id<>?",
                                (user["center_id"], item["class_id"])).fetchall()
                            class_id = match_class(classes, class_label, section)
                            if class_id:
                                set_guest_class(conn, submission_id, student_row["id"], class_id)
            return submission_identity_rows(conn, user["center_id"], "s.id=?", submission_id)[0]

    @app.post("/admin/parsed-keys", status_code=201)
    def put_key(body: KeyRequest, user=Depends(admin)):
        if body.worksheet_id.startswith("school-"):
            raise HTTPException(409, "Publish this test rubric from the teacher workspace.")
        key_value = body.key.model_dump()
        key_hash = digest(key_value)
        key_id = new_id()
        with database.connect(write=True) as conn:
            conn.execute(
                """INSERT INTO parsed_keys(id,worksheet_id,pdf_sha256,parser_version,key_json,key_hash,max_score,created_at)
                   VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(worksheet_id,pdf_sha256,parser_version) DO NOTHING""",
                (key_id, body.worksheet_id, body.pdf_sha256, body.parser_version,
                 canonical(key_value), key_hash, body.key.max_score, now()),
            )
            existing = conn.execute(
                "SELECT id,key_hash,max_score FROM parsed_keys WHERE worksheet_id=? AND pdf_sha256=? AND parser_version=?",
                (body.worksheet_id, body.pdf_sha256, body.parser_version),
            ).fetchone()
            if existing["key_hash"] != key_hash:
                raise HTTPException(409, "A different rubric already exists for this key version")
        return {"parsed_key_id": existing["id"], "key_hash": key_hash, "max_score": existing["max_score"]}

    @app.post("/admin/batches/{batch_id}/grading-guidance")
    def grading_guidance(batch_id: str, body: GuidanceSnapshotRequest, user=Depends(admin)):
        with database.connect(write=True) as conn:
            get_or_404(conn.lock_row("SELECT id FROM batch_jobs WHERE id=? AND center_id=?",
                                     (batch_id, user["center_id"])).fetchone(), "Batch not found")
            get_or_404(conn.execute("""SELECT k.id FROM parsed_keys k JOIN submissions s ON s.worksheet_id=k.worksheet_id
                JOIN batch_items i ON i.submission_id=s.id WHERE i.batch_id=? AND s.class_id=? AND k.id=?
                AND s.center_id=? LIMIT 1""", (batch_id, body.class_id, body.parsed_key_id, user["center_id"])).fetchone(),
                "Key and class are not part of this batch")
            existing = conn.execute("""SELECT * FROM batch_grading_guidance WHERE batch_id=? AND class_id=? AND parsed_key_id=?""",
                                    (batch_id, body.class_id, body.parsed_key_id)).fetchone()
            if existing:
                return {"snapshot_id": existing["id"], "rules_hash": existing["rules_hash"],
                        "rules": json.loads(existing["rules_json"])}
            notes = conn.execute("""SELECT f.id,f.question_id,f.guidance FROM ai_improvement_feedback f
                JOIN evaluations e ON e.id=f.evaluation_id JOIN submissions s ON s.id=e.submission_id
                WHERE s.center_id=? AND s.class_id=? AND e.parsed_key_id=? AND e.approval_status='APPROVED'
                AND f.source_revision<=e.revision AND NOT EXISTS (
                    SELECT 1 FROM teacher_overrides o WHERE o.evaluation_id=e.id AND o.action='OVERRIDE'
                    AND o.revision>f.source_revision)
                ORDER BY f.created_at,f.id""", (user["center_id"], body.class_id, body.parsed_key_id)).fetchall()
            rules, seen = [], set()
            for note in notes:
                identity = (note["question_id"], note["guidance"].strip().casefold())
                if identity not in seen:
                    rules.append(dict(note))
                    seen.add(identity)
            snapshot_id, rules_hash = new_id(), digest(rules)
            conn.execute("""INSERT INTO batch_grading_guidance(id,batch_id,class_id,parsed_key_id,rules_json,rules_hash,created_at)
                VALUES(?,?,?,?,?,?,?)""", (snapshot_id, batch_id, body.class_id, body.parsed_key_id,
                                           canonical(rules), rules_hash, now()))
            return {"snapshot_id": snapshot_id, "rules_hash": rules_hash, "rules": rules}

    @app.put("/admin/batches/{batch_id}/items/{submission_id}/evaluation")
    def commit_evaluation(batch_id: str, submission_id: str, body: EvaluationRequest, user=Depends(admin)):
        evaluation = body.evaluation.model_dump()
        evaluation_hash = digest(evaluation)
        with database.connect(write=True) as conn:
            item = item_for_admin(conn, batch_id, submission_id, user, lock=True)
            existing = conn.execute("SELECT id,batch_id,parsed_key_id,ai_hash FROM evaluations WHERE submission_id=?",
                                    (submission_id,)).fetchone()
            if existing:
                context = conn.execute("""SELECT v.snapshot_id,v.grader_version,g.rules_hash FROM evaluation_grading_guidance v
                    JOIN batch_grading_guidance g ON g.id=v.snapshot_id WHERE v.evaluation_id=?""",
                                       (existing["id"],)).fetchone()
                same_context = ((context["snapshot_id"], context["rules_hash"], context["grader_version"])
                                if context else (None, None, None)) == (
                    body.guidance_snapshot_id, body.guidance_rules_hash, body.grader_version)
                if (existing["batch_id"] == batch_id and existing["parsed_key_id"] == body.parsed_key_id
                        and existing["ai_hash"] == evaluation_hash and same_context):
                    return {"evaluation_id": existing["id"], "status": "EVALUATED"}
                raise HTTPException(409, "An immutable AI evaluation already exists")
            check_lease(item, body.lease_token)
            key_row = get_or_404(conn.execute("SELECT * FROM parsed_keys WHERE id=? AND worksheet_id=?",
                                             (body.parsed_key_id, item["worksheet_id"])).fetchone(), "Parsed key not found")
            pinned = school.pinned_copy(conn,submission_id)
            if pinned and (pinned["key_id"]!=body.parsed_key_id or pinned["identity_state"] not in ("matched","confirmed")):
                raise HTTPException(409,"Resolve the roll number and use the pinned teacher rubric.")
            if body.guidance_snapshot_id:
                get_or_404(conn.execute("""SELECT id FROM batch_grading_guidance WHERE id=? AND batch_id=? AND class_id=?
                    AND parsed_key_id=? AND rules_hash=?""", (body.guidance_snapshot_id, batch_id, item["class_id"],
                    body.parsed_key_id, body.guidance_rules_hash)).fetchone(),
                    "Grading guidance snapshot does not match this evaluation")
            try:
                body.evaluation.validate_against(ParsedKey.model_validate_json(key_row["key_json"]))
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            eid, timestamp = new_id(), now()
            conn.execute(
                """INSERT INTO evaluations(id,submission_id,batch_id,parsed_key_id,ai_score,max_score,ai_remarks,
                          ai_raw_json,ai_hash,ai_needs_review,final_score,final_remarks,approval_status,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'PENDING_REVIEW',?,?)""",
                (eid, submission_id, batch_id, body.parsed_key_id, body.evaluation.score, body.evaluation.max_score,
                 body.evaluation.remarks, canonical(evaluation), evaluation_hash,
                 int(body.evaluation.status == "needs_review"), body.evaluation.score, body.evaluation.remarks,
                 timestamp, timestamp),
            )
            if body.guidance_snapshot_id:
                conn.execute("INSERT INTO evaluation_grading_guidance(evaluation_id,snapshot_id,grader_version) VALUES(?,?,?)",
                             (eid, body.guidance_snapshot_id, body.grader_version))
            conn.execute("UPDATE batch_items SET state='EVALUATED',lease_token=NULL WHERE batch_id=? AND submission_id=?",
                         (batch_id, submission_id))
            conn.execute("UPDATE submissions SET status='EVALUATED',failure_code=NULL,updated_at=? WHERE id=?",
                         (timestamp, submission_id))
            apply_pending_class(conn, submission_id)
            finish_batch(conn, batch_id)
        return {"evaluation_id": eid, "status": "EVALUATED", "approval_status": "PENDING_REVIEW"}

    @app.post("/admin/batches/{batch_id}/items/{submission_id}/fail")
    def fail_item(batch_id: str, submission_id: str, body: FailureRequest, user=Depends(admin)):
        with database.connect(write=True) as conn:
            item = item_for_admin(conn, batch_id, submission_id, user, lock=True)
            if item["state"] == "FAILED" and item["failure_code"] == body.failure_code:
                return {"status": "FAILED", "failure_code": body.failure_code}
            check_lease(item, body.lease_token)
            conn.execute("""UPDATE batch_items SET state='FAILED',failure_code=?,error=?,lease_token=NULL
                            WHERE batch_id=? AND submission_id=?""",
                         (body.failure_code, body.error, batch_id, submission_id))
            conn.execute("UPDATE submissions SET status='FAILED',failure_code=?,updated_at=? WHERE id=?",
                         (body.failure_code, now(), submission_id))
            if body.failure_code=="ROLL_REVIEW":
                pinned=school.pinned_copy(conn,submission_id)
                if pinned and pinned["identity_state"] in ("matched","confirmed"):
                    conn.execute("UPDATE submissions SET status='PENDING',failure_code=NULL WHERE id=?",(submission_id,))
            apply_pending_class(conn, submission_id)
            finish_batch(conn, batch_id)
        return {"status": "FAILED", "failure_code": body.failure_code}

    def teacher_queue(user, class_id=None):
        sql = """SELECT e.id,e.submission_id,e.ai_score,e.final_score,e.max_score,e.ai_needs_review,
                        e.approval_status,e.revision,s.worksheet_title,s.subject,s.class_id,u.name AS student_name,
                        c.name AS class_name,s.submission_date
                 FROM evaluations e JOIN submissions s ON s.id=e.submission_id
                 JOIN class_memberships m ON m.class_id=s.class_id JOIN users u ON u.id=s.student_id
                 JOIN classes c ON c.id=s.class_id
                 WHERE m.user_id=? AND s.center_id=? AND (u.active<>0 OR u.name<>?)""" + TEACHER_SUBJECT_SCOPE
        params = [user["id"], user["center_id"], UNKNOWN_NAME]
        if class_id is not None:
            sql += " AND s.class_id=?"
            params.append(class_id)
        with database.connect() as conn:
            return [dict(row) for row in conn.execute(sql + " ORDER BY e.created_at DESC", params).fetchall()]

    @app.get("/teacher/evaluations")
    def teacher_list(class_id: str | None = None, user=Depends(teacher)):
        return teacher_queue(user, class_id)

    @app.get("/teacher/web/queue", include_in_schema=False)
    def teacher_web_queue(request: Request):
        user = web_teacher(request)
        if not user:
            raise HTTPException(401, "Sign in to see your review queue", headers=NO_STORE)
        return JSONResponse({"teacher_name": user["name"], "evaluations": teacher_queue(user)}, headers=NO_STORE)

    @app.get("/teacher/evaluations/{evaluation_id}")
    def teacher_detail(evaluation_id: str, user=Depends(teacher)):
        with database.connect() as conn:
            row = teacher_evaluation(conn, evaluation_id, user)
            result = review_detail(conn, row)
            result["pages"] = download_urls(conn, row["submission_id"])
            result["overrides"] = [dict(event) for event in conn.execute(
                "SELECT * FROM teacher_overrides WHERE evaluation_id=? ORDER BY revision", (evaluation_id,)
            ).fetchall()]
        return result

    @app.get("/teacher/web/review/{evaluation_id}", include_in_schema=False)
    def teacher_web_detail(evaluation_id: str, user=Depends(require_web_teacher)):
        with database.connect() as conn:
            row = teacher_evaluation(conn, evaluation_id, user)
            detail = review_detail(conn, row, audit=False)
            result = {key: detail[key] for key in (
                "id", "revision", "approval_status", "student_name", "class_name", "subject", "worksheet_title",
                "submission_date", "final_score", "max_score", "final_remarks", "ai_needs_review",
                "question_types", "question_summaries", "final_question_marks", "final_question_feedback",
            )}
            result["questions"] = detail["ai_raw_json"]["items"]
            result["pages"] = download_urls(conn, row["submission_id"])
        return JSONResponse(result, headers=NO_STORE)

    @app.get("/teacher/review/{evaluation_id}/report", include_in_schema=False)
    def teacher_web_report(evaluation_id: str, user=Depends(require_web_teacher)):
        with database.connect() as conn:
            row = teacher_evaluation(conn, evaluation_id, user)
            if row["approval_status"] != "APPROVED":
                raise HTTPException(404, "Approved report is not available", headers=NO_STORE)
            detail = review_detail(conn, row, audit=False)
        return HTMLResponse(render_report(detail, {"student_name": row["student_name"]}), headers=NO_STORE)

    @app.put("/teacher/evaluations/{evaluation_id}/override")
    def override(evaluation_id: str, body: OverrideRequest, user=Depends(teacher)):
        with database.connect(write=True) as conn:
            row = teacher_evaluation(conn, evaluation_id, user, lock=True)
            if row["revision"] != body.revision:
                raise HTTPException(409, "Evaluation changed; refresh before editing")
            if body.final_score > row["max_score"]:
                raise HTTPException(422, "Final score exceeds maximum")
            revision, timestamp = body.revision + 1, now()
            conn.execute("""UPDATE evaluations SET final_score=?,final_remarks=?,revision=?,updated_at=?,
                            approval_status='PENDING_REVIEW',approved_at=NULL,approved_by=NULL WHERE id=?""",
                         (body.final_score, body.final_remarks, revision, timestamp, evaluation_id))
            conn.execute(
                """INSERT INTO teacher_overrides(id,evaluation_id,teacher_id,revision,action,previous_score,new_score,
                          previous_remarks,new_remarks,reason,created_at) VALUES(?,?,?,?,'OVERRIDE',?,?,?,?,?,?)""",
                (new_id(), evaluation_id, user["id"], revision, row["final_score"], body.final_score,
                 row["final_remarks"], body.final_remarks, body.reason, timestamp),
            )
        return {"evaluation_id": evaluation_id, "revision": revision, "approval_status": "PENDING_REVIEW"}

    def save_question_review(conn, row, body, user):
        ai = json.loads(row["ai_raw_json"])
        items = {item["question_id"]: item for item in ai["items"]}
        marks = {item.question_id: item.final_marks for item in body.marks}
        if len(marks) != len(body.marks) or set(marks) != set(items):
            raise HTTPException(422, "Supply one mark for every existing question")
        if body.question_feedback is not None and body.question_feedback.keys() - items.keys():
            raise HTTPException(422, "Feedback includes a question outside this evaluation")
        key = json.loads(conn.execute("SELECT key_json FROM parsed_keys WHERE id=?",
                                      (row["parsed_key_id"],)).fetchone()["key_json"])
        true_false = {item["question_id"] for item in key["items"] if item["question_type"] == "true_false"}
        for qid, mark in marks.items():
            if mark > items[qid]["max_marks"]:
                raise HTTPException(422, f"Question {qid}: marks exceed maximum")
            if qid in true_false and mark not in (0, items[qid]["max_marks"]):
                raise HTTPException(422, f"Question {qid}: award 0 or {items[qid]['max_marks']:g} for the True/False choice")
        reason = body.reason.strip()
        if not reason:
            raise HTTPException(422, "Enter a reason for changes")
        score = math.fsum(marks.values())
        if math.isclose(score, row["max_score"], rel_tol=1e-7, abs_tol=1e-6):
            score = row["max_score"]
        if score > row["max_score"]:
            raise HTTPException(422, "Final score exceeds maximum")
        evaluation_id, revision, timestamp = row["id"], row["revision"] + 1, now()
        conn.execute("""UPDATE evaluations SET final_score=?,final_remarks=?,revision=?,updated_at=?,
                        approval_status='PENDING_REVIEW',approved_at=NULL,approved_by=NULL WHERE id=?""",
                     (score, body.final_remarks, revision, timestamp, evaluation_id))
        conn.execute("""INSERT INTO teacher_overrides(id,evaluation_id,teacher_id,revision,action,previous_score,new_score,
                      previous_remarks,new_remarks,reason,created_at) VALUES(?,?,?,?,'OVERRIDE',?,?,?,?,?,?)""",
                     (new_id(), evaluation_id, user["id"], revision, row["final_score"], score,
                      row["final_remarks"], body.final_remarks, reason, timestamp))
        conn.execute("INSERT INTO teacher_question_reviews(evaluation_id,revision,marks_json) VALUES(?,?,?)",
                     (evaluation_id, revision, canonical(marks)))
        if body.question_feedback is not None:
            feedback = {qid: note.strip() for qid, note in body.question_feedback.items() if note.strip()}
            conn.execute("INSERT INTO teacher_question_feedback(evaluation_id,revision,feedback_json) VALUES(?,?,?)",
                         (evaluation_id, revision, canonical(feedback)))
        return {**row, "revision": revision, "final_score": score, "final_remarks": body.final_remarks,
                "approval_status": "PENDING_REVIEW"}

    @app.put("/teacher/evaluations/{evaluation_id}/question-review")
    def question_review(evaluation_id: str, body: QuestionReviewRequest, user=Depends(teacher)):
        with database.connect(write=True) as conn:
            row = teacher_evaluation(conn, evaluation_id, user, lock=True)
            if row["revision"] != body.revision:
                raise HTTPException(409, "Evaluation changed; refresh before editing")
            result = save_question_review(conn, row, body, user)
        return {"evaluation_id": evaluation_id, "revision": result["revision"], "final_score": result["final_score"],
                "approval_status": result["approval_status"]}

    @app.put("/teacher/web/review/{evaluation_id}", include_in_schema=False)
    def teacher_web_save(evaluation_id: str, body: QuestionReviewRequest, user=Depends(web_review_writer)):
        return JSONResponse(question_review(evaluation_id, body, user), headers=NO_STORE)

    @app.post("/teacher/evaluations/{evaluation_id}/improvement-feedback", status_code=201)
    def improvement_feedback(evaluation_id: str, body: ImprovementFeedbackRequest, user=Depends(teacher)):
        with database.connect(write=True) as conn:
            row = teacher_evaluation(conn, evaluation_id, user, lock=True)
            if row["revision"] != body.revision:
                raise HTTPException(409, "Evaluation changed; refresh before saving guidance")
            ai = json.loads(row["ai_raw_json"])
            ai_marks, final_marks = None, None
            if body.question_id is not None:
                item = next((item for item in ai["items"] if item["question_id"] == body.question_id), None)
                if item is None:
                    raise HTTPException(422, "Question does not belong to this evaluation")
                ai_marks = item["awarded_marks"]
                marks = final_question_marks(conn, row, ai)
                if marks is not None:
                    final_marks = marks[body.question_id]
            # Identical submissions within a revision are safe to retry.
            existing = conn.execute("""SELECT id,question_id FROM ai_improvement_feedback WHERE evaluation_id=?
                AND teacher_id=? AND source_revision=? AND guidance=?""",
                (evaluation_id, user["id"], body.revision, body.guidance)).fetchall()
            for note in existing:
                if note["question_id"] == body.question_id:
                    return {"id": note["id"], "status": "CAPTURED"}
            feedback_id = new_id()
            conn.execute("""INSERT INTO ai_improvement_feedback(id,evaluation_id,teacher_id,source_revision,
                question_id,guidance,ai_marks,final_marks,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (feedback_id, evaluation_id, user["id"], body.revision, body.question_id,
                 body.guidance, ai_marks, final_marks, now()))
        return {"id": feedback_id, "status": "CAPTURED"}

    @app.post("/teacher/evaluations/{evaluation_id}/approve")
    def approve(evaluation_id: str, body: ApproveRequest, user=Depends(teacher)):
        with database.connect(write=True) as conn:
            row = teacher_evaluation(conn, evaluation_id, user, lock=True)
            if row["revision"] != body.revision:
                raise HTTPException(409, "Evaluation changed; refresh before approval")
            return approve_review(conn, row, user, body.review_confirmed)

    def approve_review(conn, row, user, review_confirmed):
        evaluation_id, revision = row["id"], row["revision"]
        if row["approval_status"] == "APPROVED":
            return {"evaluation_id": evaluation_id, "revision": revision, "approval_status": "APPROVED"}
        if row["ai_needs_review"] and not review_confirmed:
            raise HTTPException(422, "Confirm that all flagged answers have been reviewed")
        revision, timestamp = revision + 1, now()
        conn.execute("""UPDATE evaluations SET approval_status='APPROVED',approved_by=?,approved_at=?,
                        revision=?,updated_at=? WHERE id=?""",
                     (user["id"], timestamp, revision, timestamp, evaluation_id))
        conn.execute("""INSERT INTO teacher_overrides(id,evaluation_id,teacher_id,revision,action,previous_score,new_score,
                      previous_remarks,new_remarks,reason,created_at) VALUES(?,?,?,?,'APPROVE',?,?,?,?,?,?)""",
                     (new_id(), evaluation_id, user["id"], revision, row["final_score"], row["final_score"],
                      row["final_remarks"], row["final_remarks"], "Teacher approved publication", timestamp))
        return {"evaluation_id": evaluation_id, "revision": revision, "approval_status": "APPROVED"}

    @app.post("/teacher/web/review/{evaluation_id}/publish", include_in_schema=False)
    def teacher_web_publish(evaluation_id: str, body: WebPublishRequest, user=Depends(web_review_writer)):
        with database.connect(write=True) as conn:
            row = teacher_evaluation(conn, evaluation_id, user, lock=True)
            if row["revision"] != body.revision:
                raise HTTPException(409, "Evaluation changed; refresh before approval")
            if body.changes is not None:
                row = save_question_review(conn, row, body.changes, user)
            elif row["approval_status"] != "APPROVED" and final_question_marks(conn, row, json.loads(row["ai_raw_json"])) is None:
                raise HTTPException(422, "Review and enter every question mark before publishing")
            result = approve_review(conn, row, user, body.review_confirmed)
        return JSONResponse(result, headers=NO_STORE)

    return app


app = create_app()
