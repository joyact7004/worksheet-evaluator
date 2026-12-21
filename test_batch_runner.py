"""Local checkpoint and retry tests; no model calls or external files needed."""

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import batch_runner as batch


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
        def write_key(_pages, output, _timeout):
            (output / "normalized-key.json").write_text(json.dumps(KEY), encoding="utf-8")
            return KEY

        with patch.object(batch, "prepare_key", return_value=(batch.file_hash(self.key), [self.page])), \
                patch.object(batch, "prepare_normalized_key", side_effect=write_key) as parse:
            batch.preflight(self.db, self.manifest["submissions"], self.root, 5)
        return parse.call_count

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


if __name__ == "__main__":
    unittest.main()
