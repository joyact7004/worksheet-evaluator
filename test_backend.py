import base64
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Settings
from backend.security import hash_password


IMAGE = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a+n8AAAAASUVORK5CYII="
)
KEY = {
    "worksheet_title": "Science practice", "marking_basis": "specified", "max_score": 1,
    "marking_notes": "True/False: binary marks",
    "items": [{
        "question_id": "1", "question_summary": "A statement", "question_type": "true_false",
        "max_marks": 1, "expected_answer": "False", "scoring_guidance": "F or False receives 1",
        "source_page": 1, "marks_source": "specified", "review_required": False, "review_reason": "",
    }],
}
AI = {
    "worksheet_title": "Science practice", "status": "needs_review", "score": 1, "max_score": 1,
    "remarks": "Check the marking.",
    "items": [{
        "question_id": "1", "max_marks": 1, "awarded_marks": 1, "student_answer": "F",
        "expected_answer": "False", "evidence": "Page 1", "reason": "Correct provisional choice",
        "review_required": True, "review_reason": "Mark is slightly unclear",
    }],
}


class BackendWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        test_db = os.getenv("ALC_TEST_DATABASE_URL", "sqlite:///" + (root / "db.sqlite3").as_posix())
        settings = replace(Settings.from_environment(), database_url=test_db,
                           storage_backend="local", local_storage_root=root / "objects",
                           public_base_url="http://testserver")
        self.app = create_app(settings)
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        with self.app.state.database.connect(write=True) as conn:
            conn.execute("INSERT INTO centers VALUES(?,?,?)", ("c", "Test center", "Asia/Kolkata"))
            conn.execute("INSERT INTO classes VALUES(?,?,?)", ("a", "c", "Class A"))
            conn.execute("INSERT INTO classes VALUES(?,?,?)", ("b", "c", "Class B"))
            for uid, role, class_id in [("admin", "ADMIN", None), ("teacher", "TEACHER", "a"),
                                        ("other-teacher", "TEACHER", "b"), ("student", "STUDENT", "a"),
                                        ("other-student", "STUDENT", "b")]:
                conn.execute("INSERT INTO users(id,center_id,email,name,password_hash,role) VALUES(?,?,?,?,?,?)",
                             (uid, "c", uid+"@example.com", uid, hash_password("test-password-123"), role))
                if class_id:
                    conn.execute("INSERT INTO class_memberships VALUES(?,?)", (class_id, uid))

    def login(self, uid):
        response = self.client.post("/auth/login", json={"email": uid+"@example.com", "password": "test-password-123"})
        self.assertEqual(response.status_code, 200, response.text)
        return {"Authorization": "Bearer " + response.json()["access_token"]}

    def reserve(self, headers):
        response = self.client.post("/student/submissions", headers=headers, json={
            "class_id": "a", "worksheet_id": "ws-1", "subject": "Science", "worksheet_title": "Science practice",
            "pages": [{"content_type": "image/png"}],
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_guest_upload_persists_applied_rotation_for_each_page(self):
        from io import BytesIO
        from PIL import Image

        # The browser bakes its clockwise turn into the submitted image bytes.
        image = Image.new("RGB", (5, 3), "white")
        image.putpixel((0, 0), (255, 0, 0))
        rotated = BytesIO()
        image.transpose(Image.Transpose.ROTATE_270).save(rotated, "PNG")
        page = {"content_type":"image/png", "data":base64.b64encode(rotated.getvalue()).decode(),
                "applied_rotation_degrees":90}
        payload = {"center_id":"c","pages":[page,{"content_type":"image/png","data":base64.b64encode(IMAGE).decode()}]}
        with patch("httpx.put", side_effect=lambda url, headers, content, timeout:
                   self.client.put(url, headers=headers, content=content)) as put:
            bad = self.client.post("/public/submissions",json={**payload,"pages":[{**page,"applied_rotation_degrees":45}]})
            self.assertEqual(bad.status_code,422)
            put.assert_not_called()
            response = self.client.post("/public/submissions",json=payload)
        self.assertEqual(response.status_code,201,response.text)
        sid = response.json()["submission_id"]
        saved = self.client.get("/admin/submissions/"+sid,headers=self.login("admin")).json()["pages"]
        self.assertEqual([p["applied_rotation_degrees"] for p in saved],[90,0])
        with Image.open(BytesIO(self.client.get(saved[0]["url"]).content)) as reopened:
            self.assertEqual(reopened.size,(3,5))
            self.assertEqual(reopened.getpixel((2,0)),(255,0,0))
        self.assertEqual(self.client.get(saved[1]["url"]).content,IMAGE)

    def test_student_submissions_accept_more_than_ten_pages(self):
        pages = [{"content_type": "image/png", "data": base64.b64encode(IMAGE).decode("ascii")}
                 for _ in range(12)]
        with patch("httpx.put", side_effect=lambda url, headers, content, timeout:
                   self.client.put(url, headers=headers, content=content)):
            guest = self.client.post("/public/submissions", json={
                "center_id": "c", "class_id": "a", "student_name": "Multi-page student", "pages": pages,
            })
        self.assertEqual(guest.status_code, 201, guest.text)
        sid = guest.json()["submission_id"]
        with self.app.state.database.connect() as conn:
            stored = conn.execute("SELECT page_number,object_key,byte_size FROM submission_pages WHERE submission_id=? ORDER BY page_number",
                                  (sid,)).fetchall()
        self.assertEqual([row["page_number"] for row in stored], list(range(1, 13)))
        self.assertTrue(all(row["byte_size"] == len(IMAGE) for row in stored))
        self.assertEqual(len({row["object_key"] for row in stored}), 12)
        with self.app.state.database.connect(write=True) as conn:
            conn.execute("UPDATE submissions SET submission_date=? WHERE id=?", ("2000-01-01", sid))
        admin = self.login("admin")
        preview = self.client.get("/admin/batch-preview", headers=admin, params={"date": "2000-01-02"}).json()
        self.assertEqual(preview["pending_count"], 0)
        self.assertEqual(preview["pending_dates"], [{"submission_date": "2000-01-01", "pending_count": 1}])
        student = self.login("student")
        reserved = self.client.post("/student/submissions", headers=student, json={
            "class_id": "a", "worksheet_id": "ws-1", "subject": "Science", "worksheet_title": "Science practice",
            "pages": [{"content_type": page["content_type"]} for page in pages],
        })
        self.assertEqual(reserved.status_code, 201, reserved.text)
        self.assertEqual([page["page_number"] for page in reserved.json()["pages"]], list(range(1, 13)))

    def test_public_upload_class_lookup_one_center_or_qr(self):
        direct = self.client.get("/public/classes")
        self.assertEqual(direct.status_code, 200, direct.text)
        self.assertEqual({entry["center_id"] for entry in direct.json()}, {"c"})
        self.assertEqual({entry["id"] for entry in direct.json()}, {"a", "b"})
        with self.app.state.database.connect(write=True) as conn:
            conn.execute("INSERT INTO centers VALUES(?,?,?)", ("other", "Other center", "UTC"))
            conn.execute("INSERT INTO classes VALUES(?,?,?)", ("other-a", "other", "Class A"))
        self.assertEqual(self.client.get("/public/classes").status_code, 400)
        with_qr = self.client.get("/public/classes", params={"center_id": "c"})
        self.assertEqual({entry["id"] for entry in with_qr.json()}, {"a", "b"})

    def test_camera_upload_detects_identity_and_admin_can_correct_it(self):
        from backend.submission_identity import UNKNOWN_NAME, unassigned_class_id

        with self.app.state.database.connect(write=True) as conn:
            conn.execute("UPDATE classes SET name=? WHERE id=?", ("Class 6 A", "a"))
            conn.execute("UPDATE classes SET name=? WHERE id=?", ("Class 6 B", "b"))
        self.assertEqual(self.client.get('/public/center').json(), {'center_id': 'c'})
        with patch('httpx.put', side_effect=lambda url, headers, content, timeout:
                   self.client.put(url, headers=headers, content=content)):
            response = self.client.post('/public/submissions', json={'pages': [
                {'content_type': 'image/png', 'data': base64.b64encode(IMAGE).decode('ascii')}]})
        self.assertEqual(response.status_code, 201, response.text)
        sid = response.json()['submission_id']
        admin, teacher, other_teacher = [self.login(i) for i in ('admin', 'teacher', 'other-teacher')]
        detail_path = f'/admin/submissions/{sid}'
        identity_path = detail_path + '/identity'
        detail = self.client.get(detail_path, headers=admin).json()
        self.assertEqual(detail['student_name'], UNKNOWN_NAME)
        self.assertEqual(detail['class_id'], unassigned_class_id('c'))
        self.assertTrue(detail['identity_pending'])
        self.assertEqual({c['id'] for c in self.client.get('/classes', headers=admin).json()}, {'a', 'b'})
        self.assertEqual({c['id'] for c in self.client.get('/public/classes').json()}, {'a', 'b'})
        self.assertEqual(self.client.get(detail_path, headers=teacher).status_code, 403)
        self.assertEqual(self.client.put(identity_path, headers=teacher, json={'student_name': 'Changed'}).status_code, 403)
        day = detail['submission_date']
        uploads = self.client.get('/admin/submissions', headers=admin, params={'date': day}).json()
        self.assertEqual([item['submission_id'] for item in uploads], [sid])
        batch = self.client.post('/admin/batches', headers=admin, json={'date': day, 'idempotency_key': 'camera-test-01'}).json()
        endpoint = f"/admin/batches/{batch['batch']['id']}/items/{sid}"
        lease = self.client.post(endpoint+'/claim', headers=admin, json={'worker_id': 'runner'}).json()['lease_token']
        detection = {'lease_token': lease, 'student_name': '  Sample   Student ', 'class_label': 'Class 6', 'section': ''}
        result = self.client.put(endpoint+'/identification', headers=admin, json=detection).json()
        self.assertEqual(result['student_name'], 'Sample Student')
        self.assertTrue(result['identity_pending'])
        self.assertEqual(result['detected_class_label'], 'Class 6')
        result = self.client.put(endpoint+'/identification', headers=admin, json={**detection, 'section': 'A'}).json()
        self.assertEqual(result['class_id'], 'a')
        self.assertFalse(result['identity_pending'])
        self.assertEqual(self.client.put(identity_path, headers=admin, json={'student_name': 'Corrected Name'}).status_code, 200)
        result = self.client.put(endpoint+'/identification', headers=admin, json={**detection, 'section': 'B',
            'worksheet_id': 'ws-1', 'subject': 'Science', 'worksheet_title': 'Science practice'}).json()
        self.assertEqual(result['class_id'], 'a')
        self.assertEqual(result['student_name'], 'Corrected Name')
        self.assertEqual(result['worksheet_id'], 'ws-1')
        queued_correction = self.client.put(identity_path, headers=admin, json={'class_id': 'b'})
        self.assertEqual(queued_correction.status_code, 200, queued_correction.text)
        self.assertEqual(queued_correction.json()['class_id'], 'a')
        self.assertEqual(queued_correction.json()['pending_class_id'], 'b')
        key = self.client.post('/admin/parsed-keys', headers=admin, json={'worksheet_id': 'ws-1',
            'pdf_sha256': 'a'*64, 'parser_version': 'test-v1', 'key': KEY}).json()
        guidance = self.client.post(f"/admin/batches/{batch['batch']['id']}/grading-guidance", headers=admin,
            json={'class_id': 'a', 'parsed_key_id': key['parsed_key_id']}).json()
        evaluated = self.client.put(endpoint+'/evaluation', headers=admin, json={'lease_token': lease,
            'parsed_key_id': key['parsed_key_id'], 'evaluation': AI, 'guidance_snapshot_id': guidance['snapshot_id'],
            'guidance_rules_hash': guidance['rules_hash'], 'grader_version': 'a'*64})
        self.assertEqual(evaluated.status_code, 200, evaluated.text)
        eid = evaluated.json()['evaluation_id']
        report = f'/teacher/evaluations/{eid}'
        self.assertEqual(self.client.get(report, headers=teacher).status_code, 404)
        self.assertEqual(self.client.get(report, headers=other_teacher).status_code, 200)
        self.assertIsNone(self.client.get(detail_path, headers=admin).json()['pending_class_id'])
        corrected = self.client.put(identity_path, headers=admin, json={'student_name': 'Final Name', 'class_id': 'a'})
        self.assertEqual(corrected.status_code, 200, corrected.text)
        self.assertEqual(self.client.get(report, headers=other_teacher).status_code, 404)
        self.assertEqual(self.client.get(report, headers=teacher).json()['student_name'], 'Final Name')
        with self.app.state.database.connect() as conn:
            memberships = conn.execute('SELECT m.class_id FROM class_memberships m JOIN submissions s ON s.student_id=m.user_id WHERE s.id=?', (sid,)).fetchall()
        self.assertEqual([row['class_id'] for row in memberships], ['a'])

    def test_database_connection_error_returns_reference(self):
        from psycopg import OperationalError
        with patch.object(self.app.state.database, "connect", side_effect=OperationalError("database offline")), \
                patch("backend.app.record_api_failure") as log:
            response = self.client.get("/health")
        self.assertEqual(response.status_code, 503)
        self.assertIn(response.json()["error_reference"], response.json()["detail"])
        self.assertEqual(log.call_args.args[2], response.json()["error_reference"])

    def test_batch_history_exposes_current_submission_status_after_retry(self):
        student, admin = self.login("student"), self.login("admin")
        reserved = self.reserve(student)
        sid = reserved["submission_id"]
        page = reserved["pages"][0]
        self.assertEqual(self.client.put(page["url"], headers=page["headers"], content=IMAGE).status_code, 200)
        self.assertEqual(self.client.post(f"/student/submissions/{sid}/complete", headers=student).status_code, 200)
        batch_body = {"date": reserved["submission_date"], "idempotency_key": "retry-first-batch"}
        batch = self.client.post("/admin/batches", headers=admin, json=batch_body).json()
        bid = batch["batch"]["id"]
        item = f"/admin/batches/{bid}/items/{sid}"
        lease = self.client.post(item + "/claim", headers=admin, json={"worker_id": "test"}).json()
        self.assertEqual(self.client.post(item + "/fail", headers=admin, json={
            "lease_token": lease["lease_token"], "failure_code": "TEST", "error": "Example failure",
        }).status_code, 200)
        self.assertEqual(self.client.post(f"/admin/submissions/{sid}/retry", headers=admin).status_code, 200)
        history = self.client.get(f"/admin/batches/{bid}", headers=admin).json()["items"][0]
        self.assertEqual((history["state"], history["submission_status"]), ("FAILED", "PENDING"))
        self.assertEqual(self.client.post("/admin/batches", headers=admin, json={
            **batch_body, "idempotency_key": "retry-second-batch",
        }).status_code, 201)
        history = self.client.get(f"/admin/batches/{bid}", headers=admin).json()["items"][0]
        self.assertEqual((history["state"], history["submission_status"]), ("FAILED", "QUEUED"))

    def test_admin_class_and_teacher_management(self):
        admin, teacher = self.login('admin'), self.login('teacher')
        data = {'class_name': '6', 'section': 'A'}
        self.assertEqual(self.client.post('/admin/classes', headers=teacher, json=data).status_code, 403)
        created = self.client.post('/admin/classes', headers=admin, json=data)
        self.assertEqual(created.status_code, 201, created.text)
        cid = created.json()['id']
        self.assertEqual(created.json()['name'], 'Class 6 A')
        self.assertEqual(self.client.post('/admin/classes', headers=admin, json={'class_name': 'class 6', 'section': 'a'}).status_code, 409)
        self.assertIn(cid, [c['id'] for c in self.client.get('/public/classes', params={'center_id': 'c'}).json()])
        payload = {'name': 'New Teacher', 'email': ' NEW@example.com ', 'password': 'secure-password-123', 'class_ids': [cid]}
        response = self.client.post('/admin/teachers', headers=admin, json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        tid = response.json()['id']
        self.assertNotIn('password', str(self.client.get('/admin/teachers', headers=admin).json()))
        self.assertEqual(self.client.post('/admin/teachers', headers=admin, json=payload).status_code, 409)
        login = self.client.post('/auth/login', json={'email': 'new@example.com', 'password': payload['password']})
        new_teacher = {'Authorization': 'Bearer ' + login.json()['access_token']}
        self.assertEqual([c['id'] for c in self.client.get('/classes', headers=new_teacher).json()], [cid])
        with self.app.state.database.connect(write=True) as conn:
            conn.execute('INSERT INTO centers VALUES(?,?,?)', ('other', 'Other', 'UTC'))
            conn.execute('INSERT INTO classes VALUES(?,?,?)', ('foreign', 'other', 'Class 9 A'))
        path = f'/admin/teachers/{tid}/classes'
        self.assertEqual(self.client.put(path, headers=admin, json={'class_ids': ['foreign']}).status_code, 422)
        self.assertEqual([c['id'] for c in self.client.get('/classes', headers=new_teacher).json()], [cid])
        self.assertEqual(self.client.put(path, headers=teacher, json={'class_ids': []}).status_code, 403)
        self.assertEqual(self.client.put(path, headers=admin, json={'class_ids': ['a', 'b']}).status_code, 200)
        self.assertEqual({c['id'] for c in self.client.get('/classes', headers=new_teacher).json()}, {'a', 'b'})
        self.assertEqual(self.client.put(path, headers=admin, json={'class_ids': []}).status_code, 200)
        self.assertEqual(self.client.get('/classes', headers=new_teacher).json(), [])

    def test_admin_can_edit_and_delete_teacher_accounts(self):
        admin, other_teacher = self.login('admin'), self.login('other-teacher')
        create = {'name': 'Trial Teacher', 'username': 'trial.teacher', 'password': '1234', 'class_ids': ['a']}
        self.assertEqual(self.client.post('/admin/teachers', headers=admin, json={**create, 'password': ''}).status_code, 422)
        response = self.client.post('/admin/teachers', headers=admin, json=create)
        self.assertEqual(response.status_code, 201, response.text)
        teacher_id = response.json()['id']
        path = f'/admin/teachers/{teacher_id}'
        self.assertEqual(self.client.post('/admin/teachers', headers=admin, json=create).status_code, 409)
        payload = {'name': 'Updated Teacher', 'username': 'updated.teacher', 'password': '7'}
        self.assertEqual(self.client.put(path, headers=admin, json={**payload, 'password': ''}).status_code, 422)
        self.assertEqual(self.client.put(path, headers=other_teacher, json=payload).status_code, 403)
        self.assertEqual(self.client.delete(path, headers=other_teacher).status_code, 403)
        self.assertEqual(self.client.delete('/admin/teachers/admin', headers=admin).status_code, 404)
        credentials = {'username': create['username'], 'password': create['password']}
        with TestClient(self.app, base_url='https://testserver') as browser:
            self.assertEqual(browser.post('/teacher/web/login', json=credentials).status_code, 204)
            self.assertEqual(self.client.put(path, headers=admin, json=payload).status_code, 200)
            self.assertEqual(browser.get('/teacher/web/queue').status_code, 401)
            self.assertEqual(browser.post('/teacher/web/login', json=credentials).status_code, 401)
            self.assertEqual(browser.post('/teacher/web/login', json={
                'username': payload['username'], 'password': payload['password'],
            }).status_code, 204)
            row = next(t for t in self.client.get('/admin/teachers', headers=admin).json() if t['id'] == teacher_id)
            self.assertEqual((row['name'], row['username'], row['class_ids']), ('Updated Teacher', 'updated.teacher', ['a']))
            self.assertEqual(self.client.delete(path, headers=admin).status_code, 204)
            self.assertEqual(self.client.delete(path, headers=admin).status_code, 204)
            self.assertEqual(browser.get('/teacher/web/queue').status_code, 401)
            self.assertEqual(browser.post('/teacher/web/login', json={
                'username': payload['username'], 'password': payload['password'],
            }).status_code, 401)
        self.assertNotIn(teacher_id, [t['id'] for t in self.client.get('/admin/teachers', headers=admin).json()])
        self.assertEqual(self.client.put(path, headers=admin, json=payload).status_code, 404)

    def test_html_report_requires_approval_and_escapes_content(self):
        from desktop.report import render_report
        detail = {'approval_status': 'PENDING_REVIEW'}
        with self.assertRaises(ValueError):
            render_report(detail, {})
        detail.update(approval_status='APPROVED', final_score=1, max_score=2, final_remarks='<script>alert(1)</script>',
                      worksheet_title='Test', subject='Science', revision=1, approved_at='now')
        html = render_report(detail, {'student_name': '<Student>'})
        self.assertIn('&lt;script&gt;', html)
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;Student&gt;', html)

    def test_report_question_status_and_feedback(self):
        from desktop.report import render_report
        from backend.report_data import report_questions

        items = [
            {**AI['items'][0], 'question_id': '1', 'student_answer': 'F'},
            {**AI['items'][0], 'question_id': '2', 'awarded_marks': 0, 'student_answer': '<T>',
             'reason': 'The statement is false.'},
            {**AI['items'][0], 'question_id': '3', 'max_marks': 2, 'awarded_marks': 1,
             'student_answer': 'One part', 'reason': 'The second part is missing.'},
            {**AI['items'][0], 'question_id': '4', 'awarded_marks': 1, 'reason': 'AI said correct.'},
        ]
        marks = {'1': 1, '2': 0, '3': 1, '4': 0}
        summaries = {'1': 'A statement', '2': 'Another statement'}
        ai = {'items': items}
        questions = report_questions(ai, marks, summaries)
        self.assertEqual([q['status'] for q in questions], ['correct', 'incorrect', 'partial', 'incorrect'])
        self.assertEqual(questions[0]['feedback'], '')
        self.assertEqual(questions[1]['feedback'], 'The statement is false.')
        self.assertIn('teacher adjusted', questions[3]['feedback'])
        self.assertTrue(all(q['status'] == 'unavailable' for q in report_questions(ai, None, summaries)))
        detail = dict(approval_status='APPROVED', final_score=2, max_score=5, final_remarks='',
                      ai_raw_json=ai, final_question_marks=marks, question_summaries=summaries)
        html = render_report(detail, {})
        self.assertEqual(html.count('<details class="question '), 4)
        self.assertIn('Your answer', html)
        self.assertIn('Expected answer', html)
        self.assertIn('&lt;T&gt;', html)
        self.assertIn('The statement is false.', html)
        self.assertIn('The second part is missing.', html)
        self.assertNotIn('AI said correct.', html)

    def test_upload_batch_commit_review_and_publish(self):
        student, admin, teacher = [self.login(i) for i in ("student", "admin", "teacher")]
        other_teacher, other_student = [self.login(i) for i in ("other-teacher", "other-student")]
        item = self.reserve(student)
        sid, date = item["submission_id"], item["submission_date"]
        self.assertEqual(self.client.post(f"/student/submissions/{sid}/complete", headers=student).status_code, 409)
        page = item["pages"][0]
        upload = self.client.put(page["url"], headers=page["headers"], content=IMAGE)
        self.assertEqual(upload.status_code, 200, upload.text)
        self.assertEqual(self.client.put(page["url"], headers=page["headers"], content=IMAGE).status_code, 409)
        self.assertEqual(self.client.post(f"/student/submissions/{sid}/complete", headers=student).json()["status"], "PENDING")
        self.assertEqual(self.client.get("/admin/batch-preview", params={"date": date}, headers=admin).json()["pending_count"], 1)
        batch = self.client.post("/admin/batches", headers=admin, json={"date": date, "idempotency_key": "test-start-01"})
        self.assertEqual(batch.status_code, 201, batch.text)
        bid = batch.json()["batch"]["id"]
        duplicate = self.client.post("/admin/batches", headers=admin, json={"date": date, "idempotency_key": "test-start-01"})
        self.assertEqual(duplicate.json()["batch"]["id"], bid)
        self.assertEqual(self.client.get("/admin/batch-preview", params={"date": date}, headers=student).status_code, 403)
        item_path = f"/admin/batches/{bid}/items/{sid}"
        claim = self.client.post(item_path+"/claim", headers=admin, json={"worker_id": "runner"})
        self.assertEqual(claim.status_code, 200, claim.text)
        lease = claim.json()["lease_token"]
        self.assertEqual(self.client.get(claim.json()["pages"][0]["url"]).content, IMAGE)
        self.assertEqual(self.client.post(item_path+"/claim", headers=admin, json={"worker_id": "other"}).status_code, 409)
        key_data = {**KEY, "max_score": 3, "items": KEY["items"] + [{
            "question_id": "2", "question_summary": "Explain a concept", "question_type": "short_answer",
            "max_marks": 2, "expected_answer": "Two details", "scoring_guidance": "One mark per detail",
            "source_page": 1, "marks_source": "specified", "review_required": False, "review_reason": "",
        }]}
        ai_data = {**AI, "score": 2, "max_score": 3, "items": AI["items"] + [{
            "question_id": "2", "max_marks": 2, "awarded_marks": 1, "student_answer": "One detail",
            "expected_answer": "Two details", "evidence": "Page 1", "reason": "One detail correct",
            "review_required": False, "review_reason": "",
        }]}
        key = self.client.post("/admin/parsed-keys", headers=admin, json={
            "worksheet_id": "ws-1", "pdf_sha256": "a"*64, "parser_version": "test-v1", "key": key_data,
        })
        self.assertEqual(key.status_code, 201, key.text)
        payload = {"lease_token": lease, "parsed_key_id": key.json()["parsed_key_id"], "evaluation": ai_data}
        commit = self.client.put(item_path+"/evaluation", headers=admin, json=payload)
        self.assertEqual(commit.status_code, 200, commit.text)
        eid = commit.json()["evaluation_id"]
        created_teacher = self.client.post('/admin/teachers', headers=admin, json={
            'name': 'Web Teacher', 'username': 'teacher.science', 'password': 'web-password-123',
        })
        self.assertEqual(created_teacher.status_code, 201, created_teacher.text)
        web_teacher_id = created_teacher.json()['id']
        assignment_path = f'/admin/teachers/{web_teacher_id}/assignments'
        self.assertEqual(self.client.put(assignment_path, headers=teacher,
            json={'assignments': [{'class_id': 'a', 'subject': 'Science'}]}).status_code, 403)
        self.assertEqual(self.client.put(assignment_path, headers=admin,
            json={'assignments': [{'class_id': 'a', 'subject': 'Mathematics'}]}).status_code, 200)
        web_login = {'username': 'Teacher.Science', 'password': 'web-password-123'}
        with TestClient(self.app, base_url='https://testserver') as browser:
            self.assertIn('Teacher sign-in', browser.get('/').text)
            self.assertEqual(browser.get('/teacher', follow_redirects=False).headers['location'], '/')
            self.assertEqual(browser.get('/teacher/web/queue').status_code, 401)
            self.assertEqual(browser.get('/upload?center=c').status_code, 200)
            self.assertEqual(browser.post('/teacher/web/login', json={
                'username': 'admin@example.com', 'password': 'test-password-123',
            }).status_code, 401)
            signed_in = browser.post('/teacher/web/login', json=web_login)
            self.assertEqual(signed_in.status_code, 204, signed_in.text)
            self.assertIn('httponly', signed_in.headers['set-cookie'].lower())
            self.assertIn('secure', signed_in.headers['set-cookie'].lower())
            self.assertEqual(browser.get('/', follow_redirects=False).headers['location'], '/teacher')
            self.assertIn('Review queue', browser.get('/teacher').text)
            self.assertEqual(browser.get('/teacher/web/queue').json()['evaluations'], [])
            desktop_login = browser.post('/auth/login', json={'email': web_login['username'],
                                         'password': web_login['password']}).json()
            scoped_teacher = {'Authorization': 'Bearer ' + desktop_login['access_token']}
            self.assertEqual(self.client.get(f'/teacher/evaluations/{eid}', headers=scoped_teacher).status_code, 404)
            self.assertEqual(self.client.put(assignment_path, headers=admin, json={
                'username': 'science.teacher', 'assignments': [{'class_id': 'a', 'subject': 'sCiEnCe'}],
            }).status_code, 200)
            self.assertEqual(browser.post('/teacher/web/login', json=web_login).status_code, 401)
            self.assertEqual([row['id'] for row in browser.get('/teacher/web/queue').json()['evaluations']], [eid])
            self.assertEqual(self.client.get(f'/teacher/evaluations/{eid}', headers=scoped_teacher).status_code, 200)
            self.assertEqual(browser.post('/teacher/web/logout', json={}).status_code, 204)
            self.assertEqual(browser.get('/teacher/web/queue').status_code, 401)
        self.assertEqual(self.client.put(item_path+"/evaluation", headers=admin, json=payload).json()["evaluation_id"], eid)
        self.assertEqual(self.client.get(f"/admin/batches/{bid}", headers=admin).json()["batch"]["status"], "COMPLETED")
        report = f"/student/submissions/{sid}/report"
        self.assertEqual(self.client.get(report, headers=student).status_code, 404)
        self.assertEqual(self.client.get(f"/teacher/evaluations/{eid}", headers=other_teacher).status_code, 404)
        self.assertEqual(self.client.post(f"/teacher/evaluations/{eid}/approve", headers=teacher,
                                         json={"revision": 0, "review_confirmed": False}).status_code, 422)
        override = self.client.put(f"/teacher/evaluations/{eid}/override", headers=teacher,
                                   json={"revision": 0, "final_score": 0, "final_remarks": "Reviewed",
                                         "reason": "Selected answer is incorrect"})
        self.assertEqual(override.status_code, 200, override.text)
        approval = self.client.post(f"/teacher/evaluations/{eid}/approve", headers=teacher,
                                    json={"revision": 1, "review_confirmed": True})
        self.assertEqual(approval.status_code, 200, approval.text)
        self.assertEqual(self.client.get(report, headers=student).json()["final_score"], 0)
        self.assertEqual(self.client.get(report, headers=other_student).status_code, 404)
        detail = self.client.get(f"/teacher/evaluations/{eid}", headers=teacher).json()
        self.assertEqual(detail["ai_score"], 2)
        self.assertEqual(detail["ai_raw_json"]["score"], 2)
        self.assertIsNone(detail["final_question_marks"])
        self.assertEqual([entry["action"] for entry in detail["overrides"]], ["OVERRIDE", "APPROVE"])
        self.assertEqual(self.client.put(f"/teacher/evaluations/{eid}/override", headers=teacher,
                                         json={"revision": 2, "final_score": 1, "final_remarks": "Edited",
                                               "reason": "Further review"}).status_code, 200)
        self.assertEqual(self.client.get(report, headers=student).status_code, 404)

        review_path = f"/teacher/evaluations/{eid}/question-review"
        note_path = f"/teacher/evaluations/{eid}/improvement-feedback"
        marks = [{"question_id": "1", "final_marks": 0}, {"question_id": "2", "final_marks": 1.5}]
        review = {"revision": 3, "marks": marks, "final_remarks": "Question review", "reason": "Partial credit"}
        self.assertEqual(self.client.put(review_path, headers=other_teacher, json=review).status_code, 404)
        self.assertEqual(self.client.put(review_path, headers=teacher,
            json={**review, "marks": [{**marks[0], "final_marks": 0.5}, marks[1]]}).status_code, 422)
        self.assertEqual(self.client.put(review_path, headers=teacher,
            json={**review, "marks": [marks[0]]}).status_code, 422)
        self.assertEqual(self.client.put(review_path, headers=teacher,
            json={**review, "marks": [marks[0], {**marks[1], "final_marks": 2.5}]}).status_code, 422)
        saved = self.client.put(review_path, headers=teacher, json=review)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["final_score"], 1.5)
        self.assertEqual(self.client.put(review_path, headers=teacher, json=review).status_code, 409)
        note = {"revision": 4, "question_id": "2", "guidance": "Award partial credit for correctly described components"}
        self.assertEqual(self.client.post(note_path, headers=other_teacher, json=note).status_code, 404)
        self.assertEqual(self.client.post(note_path, headers=teacher, json={**note, "revision": 3}).status_code, 409)
        self.assertEqual(self.client.post(note_path, headers=teacher, json={**note, "question_id": "unknown"}).status_code, 422)
        entry = self.client.post(note_path, headers=teacher, json=note)
        self.assertEqual(entry.status_code, 201, entry.text)
        self.assertEqual(self.client.post(note_path, headers=teacher, json=note).json()["id"], entry.json()["id"])
        detail = self.client.get(f"/teacher/evaluations/{eid}", headers=teacher).json()
        self.assertEqual(detail["final_question_marks"], {"1": 0, "2": 1.5})
        self.assertEqual(detail["ai_raw_json"], ai_data)
        self.assertEqual(detail["revision"], 4)
        self.assertEqual(detail["improvement_feedback"][0]["final_marks"], 1.5)
        self.assertEqual(detail["improvement_feedback"][0]["ai_marks"], 1)
        self.assertEqual(self.client.get(report, headers=student).status_code, 404)

        def new_batch(label):
            reserved = self.reserve(student)
            new_sid = reserved["submission_id"]
            new_page = reserved["pages"][0]
            self.assertEqual(self.client.put(new_page["url"], headers=new_page["headers"], content=IMAGE).status_code, 200)
            self.assertEqual(self.client.post(f"/student/submissions/{new_sid}/complete", headers=student).status_code, 200)
            created = self.client.post("/admin/batches", headers=admin,
                                       json={"date": reserved["submission_date"], "idempotency_key": label})
            self.assertEqual(created.status_code, 201, created.text)
            return created.json()["batch"]["id"], new_sid

        waiting_batch, _ = new_batch("guidance-before-approval")
        scope = {"class_id": "a", "parsed_key_id": key.json()["parsed_key_id"]}
        waiting_path = f"/admin/batches/{waiting_batch}/grading-guidance"
        before = self.client.post(waiting_path, headers=admin, json=scope)
        self.assertEqual(before.status_code, 200, before.text)
        self.assertEqual(before.json()["rules"], [])
        self.assertEqual(self.client.post(waiting_path, headers=teacher, json=scope).status_code, 403)
        self.assertEqual(self.client.post(f"/teacher/evaluations/{eid}/approve", headers=teacher,
                                          json={"revision": 4, "review_confirmed": True}).status_code, 200)
        self.assertEqual(self.client.post(note_path, headers=teacher,
                                          json={"revision": 5, "guidance": "Worksheet-level guidance"}).status_code, 201)
        published = self.client.get(report, headers=student).json()
        self.assertEqual(published["final_score"], 1.5)
        self.assertEqual(published["question_marks"], [{"question_id": "1", "final_marks": 0, "max_marks": 1},
                                                        {"question_id": "2", "final_marks": 1.5, "max_marks": 2}])
        self.assertNotIn("improvement_feedback", published)
        self.assertEqual([q['status'] for q in published['questions']], ['incorrect', 'partial'])
        self.assertEqual(published['questions'][0]['student_answer'], 'F')
        self.assertEqual(published['questions'][0]['expected_answer'], 'False')
        self.assertEqual(published['questions'][1]['question_summary'], 'Explain a concept')
        self.assertNotIn('evidence', published['questions'][0])
        self.assertNotIn('review_reason', published['questions'][0])
        detail = self.client.get(f"/teacher/evaluations/{eid}", headers=teacher).json()
        from desktop.report import render_report
        html = render_report(detail, {"student_name": "Test student"})
        self.assertIn("1.5 / 2", html)
        self.assertNotIn("Worksheet-level guidance", html)

        # In-progress batches keep the exact same guidance even after another teacher approves a review.
        self.assertEqual(self.client.post(waiting_path, headers=admin, json=scope).json(), before.json())
        next_bid, next_sid = new_batch("guidance-after-approval")
        guidance_path = f"/admin/batches/{next_bid}/grading-guidance"
        pinned = self.client.post(guidance_path, headers=admin, json=scope)
        self.assertEqual(pinned.status_code, 200, pinned.text)
        self.assertEqual(len(pinned.json()["rules"]), 2)
        self.assertEqual({rule["question_id"] for rule in pinned.json()["rules"]}, {"2", None})
        self.assertEqual(set(pinned.json()["rules"][0]), {"id", "question_id", "guidance"})
        self.assertEqual(self.client.post(guidance_path, headers=admin, json={**scope, "class_id": "b"}).status_code, 404)
        new_key = self.client.post("/admin/parsed-keys", headers=admin, json={
            "worksheet_id": "ws-1", "pdf_sha256": "b"*64, "parser_version": "test-v1", "key": key_data,
        }).json()
        self.assertEqual(self.client.post(guidance_path, headers=admin,
                                          json={**scope, "parsed_key_id": new_key["parsed_key_id"]}).json()["rules"], [])
        self.assertEqual(self.client.post(note_path, headers=teacher,
            json={"revision": 5, "guidance": "A later note"}).status_code, 201)
        self.assertEqual(self.client.post(guidance_path, headers=admin, json=scope).json(), pinned.json())
        item_path = f"/admin/batches/{next_bid}/items/{next_sid}"
        lease = self.client.post(item_path+"/claim", headers=admin, json={"worker_id": "runner"}).json()["lease_token"]
        with_guidance = {**payload, "lease_token": lease, "guidance_snapshot_id": pinned.json()["snapshot_id"],
                         "guidance_rules_hash": pinned.json()["rules_hash"], "grader_version": "c"*64}
        self.assertEqual(self.client.put(item_path+"/evaluation", headers=admin,
            json={**with_guidance, "guidance_snapshot_id": before.json()["snapshot_id"]}).status_code, 404)
        committed = self.client.put(item_path+"/evaluation", headers=admin, json=with_guidance)
        self.assertEqual(committed.status_code, 200, committed.text)
        new_eid = committed.json()["evaluation_id"]
        self.assertEqual(self.client.put(item_path+"/evaluation", headers=admin, json=with_guidance).json()["evaluation_id"], new_eid)
        new_detail = self.client.get(f"/teacher/evaluations/{new_eid}", headers=teacher).json()
        self.assertEqual(new_detail["grading_guidance"]["snapshot_id"], pinned.json()["snapshot_id"])
        self.assertEqual(new_detail["grading_guidance"]["rules"], pinned.json()["rules"])

        web_path = f"/teacher/web/review/{new_eid}"
        page_path = f"/teacher/review/{new_eid}"
        new_report = f"/student/submissions/{next_sid}/report"
        changes = {
            "marks": marks,
            "final_remarks": "Review the stages again.",
            "reason": "Verified against the original photo",
            "question_feedback": {"1": "Compare the <first> stage.", "2": "One detail needs an example."},
        }
        with TestClient(self.app, base_url="https://testserver") as browser:
            self.assertEqual(browser.get(web_path).status_code, 401)
            self.assertEqual(browser.post("/teacher/web/login", json={
                "username": "other-teacher@example.com", "password": "test-password-123",
            }).status_code, 204)
            self.assertEqual(browser.get(page_path).status_code, 404)
            self.assertEqual(browser.get(web_path).status_code, 404)
            self.assertEqual(browser.post(web_path + "/publish", json={
                "revision": 0, "review_confirmed": True, "changes": changes,
            }).status_code, 404)
            self.assertEqual(browser.post("/teacher/web/login", json={
                "username": "teacher@example.com", "password": "test-password-123",
            }).status_code, 204)
            self.assertIn("Original photos", browser.get(page_path).text)
            detail = browser.get(web_path).json()
            self.assertEqual(browser.get(detail["pages"][0]["url"]).content, IMAGE)
            self.assertEqual(browser.get(page_path + "/report").status_code, 404)
            self.assertEqual(browser.put(web_path, json={"revision": 0, **changes,
                "question_feedback": {"invalid": "Unknown question"}}).status_code, 422)
            saved = browser.put(web_path, json={"revision": 0, **changes})
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(saved.json()["revision"], 1)
            self.assertEqual(browser.get(web_path).json()["final_question_feedback"], changes["question_feedback"])
            self.assertEqual(self.client.get(new_report, headers=student).status_code, 404)
            final_changes = {**changes, "final_remarks": "Review one stage at a time."}
            self.assertEqual(browser.post(web_path + "/publish", json={
                "revision": 1, "review_confirmed": False, "changes": final_changes,
            }).status_code, 422)
            unchanged = browser.get(web_path).json()
            self.assertEqual(unchanged["revision"], 1)
            self.assertEqual(unchanged["final_remarks"], changes["final_remarks"])
            result = browser.post(web_path + "/publish", json={
                "revision": 1, "review_confirmed": True, "changes": final_changes,
            })
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["revision"], 3)
            self.assertEqual(result.json()["approval_status"], "APPROVED")
            self.assertEqual(browser.put(web_path, json={"revision": 1, **changes}).status_code, 409)
            html = browser.get(page_path + "/report")
            self.assertEqual(html.status_code, 200)
            self.assertIn("Compare the &lt;first&gt; stage.", html.text)
            self.assertNotIn(changes["reason"], html.text)
            student_result = self.client.get(new_report, headers=student).json()
            self.assertEqual(student_result["final_remarks"], final_changes["final_remarks"])
            self.assertEqual(student_result["questions"][0]["feedback"], changes["question_feedback"]["1"])
            self.assertEqual(student_result["questions"][0]["feedback_source"], "teacher")
            self.assertEqual(browser.post("/teacher/web/logout", json={}).status_code, 204)
            self.assertEqual(browser.get(page_path + "/report").status_code, 401)
        self.assertEqual(self.client.delete('/admin/teachers/teacher', headers=admin).status_code, 204)
        self.assertEqual(self.client.get(new_report, headers=student).json(), student_result)
        self.assertEqual(self.client.get(f'/teacher/evaluations/{new_eid}', headers=teacher).status_code, 401)


if __name__ == "__main__":
    unittest.main()
