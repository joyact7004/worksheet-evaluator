import base64
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
