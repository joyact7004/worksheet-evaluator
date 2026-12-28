"""Local checkpoint and retry tests; no model calls or external files needed."""

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import batch_runner as batch
import api_batch_runner as api_batch
from batch_telemetry import BatchTelemetry, TRACE_FILE, track
from benchmark_report import collect, token_cost
from grade_worksheet import prepare_normalized_key, run_codex


KEY = {
    "worksheet_title": "Test worksheet",
    "marking_basis": "specified",
    "max_score": 1,
    "marking_notes": "",
    "items": [{
        "question_id": "1", "question_summary": "Test item", "question_type": "mcq",
        "max_marks": 1, "expected_answer": "A", "scoring_guidance": "One mark for A",
        "source_page": 1, "marks_source": "specified", "review_required": False, "review_reason": "",
    }],
}
RESULT = {
    "worksheet_title": "Test worksheet", "status": "evaluated", "score": 1, "max_score": 1,
    "remarks": "Correct.",
    "items": [{
        "question_id": "1", "max_marks": 1, "awarded_marks": 1, "student_answer": "A",
        "expected_answer": "A", "evidence": "Image 1", "reason": "Correct",
        "review_required": False, "review_reason": "",
    }],
}


class BatchRunnerTests(unittest.TestCase):
    def test_desktop_report_after_resume_keeps_costs_and_missing_usage_distinct(self):
        def simulate(*args):
            trace = args[-1]
            with track(trace, "grade", submission_id="private-pupil-name") as step:
                step.model_called = True
                step.events = self.root / "grade.events.jsonl"
                step.events.write_text(json.dumps({"type": "turn.completed", "usage": {
                    "input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 200,
                }}), encoding="utf-8")
            raise ValueError("simulated failure")

        with patch.object(api_batch, "_run_api_batch", side_effect=simulate), \
                patch.object(api_batch, "record_evaluation_event"), self.assertRaisesRegex(ValueError, "simulated failure"):
            api_batch.run_api_batch(None, "case", {}, self.root, model="gpt-5.2-codex")
        first = collect(self.root)
        self.assertEqual(first["status"], "failed")
        self.assertAlmostEqual(token_cost(first["all"], (1.75, .175, 14)), .00329)

        def resume(*args):
            with track(args[-1], "transcript") as step:
                step.model_called = True
            return {"batch": {"status": "DONE"}, "items": []}

        with patch.object(api_batch, "_run_api_batch", side_effect=resume), \
                patch.object(api_batch, "record_evaluation_event"):
            api_batch.run_api_batch(None, "case", {}, self.root)
        snapshot = collect(self.root)
        self.assertEqual(snapshot["invocations"], 2)
        self.assertEqual(snapshot["all"]["calls"], 2)
        self.assertEqual(snapshot["all"]["observed"], 1)
        self.assertIsNone(token_cost(snapshot["stages"]["transcript"], (1, 1, 1)))
        html = (self.root / "report.html").read_text(encoding="utf-8")
        self.assertIn("gpt-5.2-codex", html)
        self.assertNotIn("private-pupil-name", html)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="batch-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.key = self.root / "key.pdf"
        self.key.write_bytes(b"placeholder PDF")
        self.page = self.root / "page.png"
        self.page.write_bytes(b"placeholder image")
        self.manifest = {"batch_id": "test", "submissions": [self.item("student-1"), self.item("student-2")]}
        self.db = batch.open_checkpoint(self.root, self.manifest)
        self.addCleanup(self.db.close)

    def item(self, submission_id):
        return {
            "submission_id": submission_id, "worksheet_id": "worksheet-1",
            "key_pdf": str(self.key), "pages": [str(self.page)], "rotate": [0],
        }

    def row(self, sid):
        return self.db.execute("SELECT * FROM submissions WHERE submission_id=?", (sid,)).fetchone()

    def prepare(self):
        def write_key(_pages, output, _timeout, **_):
            (output / "normalized-key.json").write_text(json.dumps(KEY), encoding="utf-8")
            return KEY

        with patch.object(batch, "prepare_key", return_value=(batch.file_hash(self.key), [self.page])), \
                patch.object(batch, "prepare_normalized_key", side_effect=write_key) as parse:
            batch.preflight(self.db, self.manifest["submissions"], self.root, 5)
        return parse.call_count

    def test_heading_identification_saves_student_identity_before_matching_key(self):
        from unittest.mock import Mock

        heading = {'student_name': 'Sample Student', 'class_label': 'Class 6', 'section': 'A',
                   'subject': 'Science', 'chapter': 'Chapter 10', 'worksheet_number': '2',
                   'worksheet_title': 'Animal Life Cycles', 'uncertainties': []}
        remote = {'batch': {'id': 'camera-batch'}, 'items': [{'submission_id': 'camera-copy',
                  'state': 'QUEUED', 'worksheet_id': 'UNIDENTIFIED', 'class_name': 'Unassigned class',
                  'guest': 1, 'identity_pending': True}]}
        client = Mock()
        client.request.side_effect = [
            {'lease_token': 'token', 'pages': [{'page_number': 1, 'url': 'http://test/image'}]},
            {'worksheet_id': 'UNIDENTIFIED', 'student_name': 'Sample Student', 'class_name': 'Class 6 A'},
            {'worksheet_id': 'worksheet-1'}, remote,
        ]
        key = {**KEY, 'worksheet_title': 'Class 6 Science Chapter 10 Worksheet 2 Animal Life Cycles'}
        with patch.object(api_batch, 'prepare_key', return_value=('hash', [self.page])), \
                patch.object(api_batch, 'prepare_normalized_key', return_value=key), \
                patch.object(api_batch, 'read_heading', return_value=heading), \
                patch.object(api_batch, 'download_page'):
            api_batch.identify_pending(client, remote, {'worksheets': {'worksheet-1': str(self.key)}}, self.root, 5)
        requests = client.request.call_args_list
        self.assertEqual(requests[1].kwargs['json'], {'lease_token': 'token', 'student_name': 'Sample Student',
                         'class_label': 'Class 6', 'section': 'A'})
        self.assertEqual(requests[2].kwargs['json']['worksheet_id'], 'worksheet-1')

    def test_unnumbered_chapter_end_test_requires_one_matching_identity(self):
        heading = dict(class_label="Class 7", subject="Science", chapter="Chapter 9 - Life Processes",
                       worksheet_title="Chapter-End Test", worksheet_number="")
        title = "Class 7 Science — Chapter 9 — Life Processes — Chapter End Test - Key"
        keys = {"right": title, "subject": title.replace("Science", "Social Science"),
                "grade": title.replace("Class 7", "Class 8"), "chapter": title.replace("9", "90"),
                "topic": title.replace("Life Processes", "Light"), "worksheet": title.replace("End Test", "Summary"),
                "numbered": title + " Worksheet 1"}
        self.assertEqual(api_batch.matching_keys(heading, keys), ["right"])
        self.assertCountEqual(api_batch.matching_keys(heading, {**keys, "duplicate": title}), ["right", "duplicate"])
        for field in ("class_label", "subject", "chapter", "worksheet_title"):
            with self.subTest(field=field):
                self.assertEqual(api_batch.matching_keys({**heading, field: ""}, keys), [])
        self.assertEqual(api_batch.matching_keys({**heading, "worksheet_title": "Revision"}, keys), [])

    def completed_artifact(self, sid, attempt):
        directory = self.root / "submissions" / sid / f"attempt-{attempt}"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "evaluation.json").write_text(json.dumps(RESULT), encoding="utf-8")
        (directory / "key-sha256.txt").write_text(batch.file_hash(self.key), encoding="utf-8")
        return directory / "evaluation.json"

    def test_shared_key_preflight_and_resume(self):
        self.assertEqual(self.prepare(), 1)
        self.assertEqual(self.row("student-1")["key_path"], self.row("student-2")["key_path"])
        path = self.completed_artifact("student-1", 1)
        with self.db:
            self.db.execute("UPDATE submissions SET attempts=1 WHERE submission_id='student-1'")
        self.assertEqual(self.prepare(), 0)
        self.assertEqual(self.row("student-1")["state"], "EVALUATED")
        self.assertEqual(self.row("student-1")["attempts"], 1)
        self.assertEqual(self.row("student-1")["result_path"], str(path))

    def test_fresh_pc_can_pin_the_backend_rubric_without_a_model_call(self):
        client = Mock()
        client.request.return_value = {"key": copy.deepcopy(KEY)}
        remote = api_batch.RemoteBatch(client, "test", None, None)
        digest = batch.file_hash(self.key)
        registered = remote.lookup_key("worksheet-1", digest)
        self.assertEqual(remote.lookup_key("worksheet-1", digest), registered)
        client.request.assert_called_once()
        self.assertEqual(client.request.call_args.kwargs["params"]["pdf_sha256"], digest)
        with patch("grade_worksheet.run_codex") as call:
            key = prepare_normalized_key([self.page], self.root, 5, registered_key=registered)
        call.assert_not_called()
        self.assertEqual(key, KEY)
        self.assertEqual(json.loads((self.root / "normalized-key.json").read_text(encoding="utf-8")), KEY)

    def test_missing_key_skips_without_attempt(self):
        self.key.unlink()
        batch.preflight(self.db, self.manifest["submissions"], self.root, 5)
        for item in self.manifest["submissions"]:
            row = self.row(item["submission_id"])
            self.assertEqual((row["state"], row["failure_code"], row["attempts"]),
                             ("FAILED", "MISSING_KEY", 0))

    def test_two_retries_then_success_and_exhaustion(self):
        self.prepare()
        calls = {}

        def fake_attempt(item, _row, _directory, _timeout):
            sid = item["submission_id"]
            calls[sid] = calls.get(sid, 0) + 1
            if sid == "student-2" or calls[sid] < 3:
                raise RuntimeError("Simulated grader failure")
            return self.completed_artifact(sid, calls[sid]), RESULT

        with patch.object(batch, "run_attempt", side_effect=fake_attempt):
            batch.execute(self.db, self.manifest["submissions"], self.root, 2, 5)
        self.assertEqual(calls, {"student-1": 3, "student-2": 3})
        self.assertEqual((self.row("student-1")["state"], self.row("student-1")["attempts"]),
                         ("EVALUATED", 3))
        self.assertEqual((self.row("student-2")["state"], self.row("student-2")["attempts"]),
                         ("FAILED", 3))

    def test_completed_batch_does_not_schedule_again(self):
        self.prepare()
        for item in self.manifest["submissions"]:
            sid = item["submission_id"]
            batch.commit_result(self.db, sid, self.completed_artifact(sid, 1), RESULT)
        with patch.object(batch, "run_attempt") as worker:
            batch.execute(self.db, self.manifest["submissions"], self.root, 2, 5)
        worker.assert_not_called()

    def test_pause_leaves_queued_copies_for_resume(self):
        self.prepare()
        (self.root / "pause.request").touch()
        with patch.object(batch, "run_attempt") as worker:
            batch.execute(self.db, self.manifest["submissions"], self.root, 2, 5)
        worker.assert_not_called()
        self.assertEqual(self.row("student-1")["state"], "QUEUED")
        self.assertFalse((self.root / "pause.request").exists())

    def test_true_false_scores_only_zero_or_one(self):
        key = copy.deepcopy(KEY)
        key["items"][0]["question_type"] = "true_false"
        key["items"][0]["expected_answer"] = "False"
        result = copy.deepcopy(RESULT)
        result["items"][0]["student_answer"] = "F"
        result["items"][0]["expected_answer"] = "False"
        batch.validate_scores(result, key)
        result["score"] = 0.5
        result["items"][0]["awarded_marks"] = 0.5
        with self.assertRaisesRegex(ValueError, "binary score"):
            batch.validate_scores(result, key)
        result["score"] = 0
        result["items"][0]["awarded_marks"] = 0
        result["items"][0]["student_answer"] = "T"
        batch.validate_scores(result, key)

    def test_model_selection_and_usage_survive_a_failed_call_and_resume(self):
        trace = BatchTelemetry(self.root / TRACE_FILE)
        self.assertEqual(trace.prepare("test-model"), "test-model")
        output = self.root / "transcript.txt"
        started = []

        def fake_codex(command, stdout, **_):
            started.append(command[command.index("--model") + 1])
            _, rows = trace.snapshot()
            self.assertEqual(rows[-1]["state"], "running")
            stdout.write(json.dumps({"type": "turn.completed", "usage": {
                "input_tokens": 120, "cached_input_tokens": 80, "output_tokens": 20,
            }}) + "\n")
            if len(started) == 1:
                return Mock(returncode=1, stderr="Simulated failure")
            output.write_text("read A", encoding="utf-8")
            return Mock(returncode=0, stderr="")

        with patch("grade_worksheet.resolve_local_tool", return_value="codex"), \
                patch("grade_worksheet.subprocess.run", side_effect=fake_codex):
            with self.assertRaisesRegex(RuntimeError, "Simulated failure"):
                with track(trace, "transcript", submission_id="student-1", detail="Attempt 1") as step:
                    run_codex("read", [], self.root, output, 5, model="test-model", step=step)
            model = trace.prepare(None)
            with track(trace, "transcript", submission_id="student-1", detail="Attempt 2") as step:
                run_codex("read", [], self.root, output, 5, model=model, step=step)
        self.assertEqual(started, ["test-model", "test-model"])
        _, rows = trace.snapshot()
        self.assertEqual([row["state"] for row in rows], ["failed", "done"])
        self.assertEqual(sum(row["input_tokens"] + row["output_tokens"] for row in rows), 280)
        self.assertEqual(sum(row["cached_input_tokens"] for row in rows), 160)
        self.assertTrue(all(row["elapsed"] >= 0 for row in rows))


if __name__ == "__main__":
    unittest.main()
