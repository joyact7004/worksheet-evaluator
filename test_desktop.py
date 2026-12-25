"""Regression checks for the admin desktop sign-in and worksheet viewer."""

from io import BytesIO
import os
import unittest
from unittest.mock import Mock, patch

import httpx
from PIL import Image
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QPushButton

from api_batch_runner import ApiError
from desktop.app import AdminPage, MainWindow, ManagementPage
from desktop.widgets import rows


class AdminDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        for change in (
            patch("desktop.app.read_registry", return_value={"worksheets": {}}),
            patch("desktop.app.discover_keys", side_effect=lambda registry: registry),
            patch.object(AdminPage, "refresh"),
            patch.object(ManagementPage, "refresh"),
        ):
            change.start()
            self.addCleanup(change.stop)
        self.client = Mock()
        self.window = MainWindow()

    def tearDown(self):
        self.window.pool.waitForDone(2000)
        self.qt.processEvents()
        self.window.close()

    def wait_until(self, condition):
        for _ in range(200):
            if condition():
                return
            QTest.qWait(5)
        self.fail("The desktop operation did not finish")

    def open_workspace(self):
        self.window.open_workspace(self.client, {"role": "ADMIN", "name": "Test admin", "center_id": "center & 1"})
        return self.window.admin

    def test_upload_qr_opens_with_hosted_link_and_center(self):
        admin = self.open_workspace()
        button = next(item for item in admin.findChildren(QPushButton) if item.text() == "Student upload QR")
        dialogs = []
        with patch.object(QDialog, "exec", lambda dialog: dialogs.append(dialog)):
            button.click()
        self.assertEqual(len(dialogs), 1)
        labels = dialogs[0].findChildren(QLabel)
        self.assertIn("https://worksheet-evaluator-1.onrender.com/upload?center=center+%26+1",
                      [item.text() for item in labels])
        self.assertTrue(any(item.pixmap() and not item.pixmap().isNull() for item in labels))

    def test_upload_link_is_available_when_qr_generation_fails(self):
        admin = self.open_workspace()
        dialogs = []
        with patch("qrcode.make", side_effect=ValueError("QR test failure")), \
                patch("desktop.app.record_evaluation_event") as log, \
                patch.object(QDialog, "exec", lambda dialog: dialogs.append(dialog)):
            admin.show_upload_qr()
        log.assert_called_once()
        labels = [item.text() for item in dialogs[0].findChildren(QLabel)]
        self.assertIn("https://worksheet-evaluator-1.onrender.com/upload?center=center+%26+1", labels)

    def test_sign_in_uses_fixed_backend_and_rejects_teacher(self):
        login = self.window.login
        self.assertEqual(len(login.findChildren(QLineEdit)), 2)
        login.email.setText("teacher@example.invalid")
        login.password.setText("example")
        self.client.request.return_value = {"role": "TEACHER", "name": "Test teacher"}
        with patch("desktop.app.BackendClient", return_value=self.client) as connect:
            login.signin.click()
            self.wait_until(login.signin.isEnabled)
        connect.assert_called_once_with("https://worksheet-evaluator-1.onrender.com/",
                                        "teacher@example.invalid", "example")
        self.client.request.assert_any_call("POST", "/auth/logout")
        self.client.close.assert_called_once()
        self.assertIs(self.window.root.currentWidget(), login)
        self.assertIn("admin account", login.error.text())

    def test_open_evaluated_worksheet_shows_photo_and_marks(self):
        admin = self.open_workspace()
        item = {"submission_id": "sample", "worksheet_title": "Practice", "student_name": "Student",
                "class_name": "6 A", "state": "EVALUATED", "evaluation_id": "review",
                "ai_score": 1, "max_score": 1}
        admin.set_batch({"batch": {"id": "test", "status": "COMPLETED"}, "items": [item]})
        admin.items.selectRow(0)
        url = "https://example.invalid/photo.png"
        self.client.request.return_value = {
            "worksheet_title": "Practice", "student_name": "Student", "pages": [{"url": url}],
            "ai_score": 1, "final_score": 1, "max_score": 1, "final_question_marks": {"1": 1},
            "ai_raw_json": {"items": [{"question_id": "1", "awarded_marks": 1, "max_marks": 1,
                                      "student_answer": "4", "expected_answer": "4"}]},
            "approval_status": "PENDING_REVIEW", "created_at": "2026-12-24T00:00:00Z",
        }
        with patch("desktop.worksheet.httpx.Client") as get_photos:
            content = BytesIO()
            Image.new("RGB", (16, 24), "white").save(content, format="PNG")
            photos = get_photos.return_value.__enter__.return_value
            photos.get.return_value = httpx.Response(200, request=httpx.Request("GET", url),
                                                     content=content.getvalue())
            admin.open_batch_item.click()
            self.wait_until(lambda: self.window.review is not None and not self.window.review.busy)
        page = self.window.review
        self.client.request.assert_called_once_with("GET", "/admin/evaluations/review")
        self.assertFalse(page.viewer.images[0].isNull())
        self.assertEqual(page.final_score.text(), "1/1")
        self.assertIn("Student answer: 4", page.question_text.toPlainText())
        self.assertIn("AI evaluation created", page.audit.toPlainText())

    def test_uploaded_worksheet_can_be_reopened_after_a_request_error(self):
        admin = self.open_workspace()
        item = {"submission_id": "pending", "worksheet_title": "Awaiting identification"}
        admin.upload_items = {"pending": item}
        rows(admin.uploads, [("pending", ["Student", "Worksheet", "Pending"])])
        admin.uploads.selectRow(0)
        self.client.request.side_effect = [
            ApiError("Service temporarily unavailable"),
            {**item, "status": "PENDING", "pages": []},
        ]
        with patch("desktop.worksheet.record_evaluation_event") as log:
            admin.open_upload.click()
            self.wait_until(lambda: self.window.review is not None and not self.window.review.busy)
            page = self.window.review
            self.assertEqual(page.status.text(), "Unable to load")
            self.assertFalse(page.retry.isHidden())
            log.assert_called_once()
            page.retry.click()
            self.wait_until(lambda: not page.busy)
        self.assertEqual(page.status.text(), "Pending")
        self.assertEqual([call.args[1] for call in self.client.request.call_args_list],
                         ["/admin/submissions/pending"] * 2)
        self.window.close_review()
        self.assertIsNone(self.window.review)
