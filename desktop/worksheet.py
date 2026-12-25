"""Read-only worksheet and evaluation details for the desktop admin."""

import httpx
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QSplitter, QTabWidget, QTextEdit, QVBoxLayout, QWidget

from evaluation_log import record_evaluation_event, safe_detail
from .widgets import ImageViewer, button, card, label, metric, rows, selected, table


class WorksheetPage(QWidget):
    def __init__(self, app, item):
        super().__init__()
        self.app = app
        self.item = item
        self.submission_id = item["submission_id"]
        self.evaluation_id = item.get("evaluation_id")
        self.busy = False
        self.questions = {}
        self.question_feedback = {}

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        back = button("‹ Back")
        back.clicked.connect(app.close_review)
        top.addWidget(back)
        self.title = label("", "title", True)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        top.addWidget(self.title, 1)
        self.status = label("Loading…", "badge")
        top.addWidget(self.status)
        layout.addLayout(top)
        self.subtitle = label("", "muted")
        self.subtitle.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.subtitle)
        self.set_identity(item)

        message = QHBoxLayout()
        self.notice = label("", "warning", True)
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.retry = button("Reload worksheet", glyph="refresh", tone="info")
        self.retry.clicked.connect(self.load)
        self.retry.hide()
        self.notice.hide()
        message.addWidget(self.notice, 1)
        message.addWidget(self.retry)
        layout.addLayout(message)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        original, original_layout = card("Original worksheet")
        self.viewer = ImageViewer()
        original_layout.addWidget(self.viewer, 1)
        splitter.addWidget(original)
        if self.evaluation_id:
            details, detail_layout = card("Evaluation")
            scores = QHBoxLayout()
            ai, self.ai_score = metric("AI score", "blue", "document")
            final, self.final_score = metric("Final score", "mint", "check")
            scores.addWidget(ai)
            scores.addWidget(final)
            detail_layout.addLayout(scores)
            self.flags = label("", "warning", True)
            detail_layout.addWidget(self.flags)
            tabs = QTabWidget()
            assessment = QWidget()
            assessment_layout = QVBoxLayout(assessment)
            self.remarks = label("", "muted", True)
            self.remarks.setTextFormat(Qt.TextFormat.PlainText)
            assessment_layout.addWidget(self.remarks)
            self.question_table = table(["Question", "AI mark", "Final mark", "Review"])
            self.question_table.itemSelectionChanged.connect(self.show_question)
            assessment_layout.addWidget(self.question_table, 3)
            self.question_text = QTextEdit()
            self.question_text.setReadOnly(True)
            assessment_layout.addWidget(self.question_text, 2)
            self.audit = QTextEdit()
            self.audit.setReadOnly(True)
            tabs.addTab(assessment, "Assessment")
            tabs.addTab(self.audit, "Audit history")
            detail_layout.addWidget(tabs, 1)
            splitter.addWidget(details)
            splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(0, 1)
        layout.addWidget(splitter, 1)

    def set_identity(self, detail):
        self.title.setText(detail.get("worksheet_title") or self.item.get("worksheet_title") or "Worksheet")
        self.subtitle.setText(" · ".join(filter(None, (detail.get("student_name") or self.item.get("student_name"),
                                                       detail.get("subject") or self.item.get("subject")))))

    def load(self):
        if self.busy:
            return
        self.busy = True
        self.status.setText("Loading…")
        self.notice.hide()
        self.retry.hide()
        client = self.app.client
        route = (f"/admin/evaluations/{self.evaluation_id}" if self.evaluation_id else
                 f"/admin/submissions/{self.submission_id}")

        def fetch():
            detail = client.request("GET", route)
            images = []
            with httpx.Client(timeout=30, follow_redirects=True) as photos:
                for page in detail["pages"]:
                    try:
                        response = photos.get(page["url"])
                        response.raise_for_status()
                        images.append(response.content)
                    except httpx.HTTPError:
                        images.append(b"")
            return detail, images

        def ready(result):
            try:
                detail, images = result
                self.set_identity(detail)
                self.viewer.set_images(images)
                if self.evaluation_id:
                    self.show_evaluation(detail)
                else:
                    self.status.setText(detail.get("status", "Uploaded").replace("_", " ").title())
                unavailable = sum(image.isNull() for image in self.viewer.images)
                if unavailable:
                    self.show_notice(f"{unavailable} worksheet page(s) could not be displayed. Reload to try again.")
                    self.log_issue("worksheet_pages_unavailable", page_count=len(images), unavailable=unavailable)
                elif not images:
                    self.show_notice("This submission has no uploaded pages.")
            except Exception as exc:
                self.show_error(f"Could not display the worksheet. {type(exc).__name__}: {exc}")

        def finished():
            self.busy = False

        self.app.submit(fetch, ready, self.show_error, finished)

    def show_notice(self, message):
        self.notice.setText(message)
        self.notice.show()
        self.retry.show()

    def log_issue(self, event, **fields):
        record_evaluation_event(event, submission_id=self.submission_id, evaluation_id=self.evaluation_id, **fields)

    def show_error(self, message):
        self.status.setText("Unable to load")
        self.show_notice(safe_detail(message))
        self.log_issue("worksheet_open_failed", detail=message)

    def show_evaluation(self, detail):
        prior_question = selected(self.question_table)
        items = detail["ai_raw_json"]["items"]
        final_marks = detail.get("final_question_marks") or {}
        self.questions = {item["question_id"]: item for item in items}
        self.question_feedback = detail.get("final_question_feedback") or {}
        self.status.setText("Published" if detail["approval_status"] == "APPROVED" else "Pending teacher approval")
        self.ai_score.setText(f"{detail['ai_score']:g}/{detail['max_score']:g}")
        self.final_score.setText(f"{detail['final_score']:g}/{detail['max_score']:g}")
        flags = sum(bool(item.get("review_required")) for item in items)
        self.flags.setText(f"{flags} question(s) flagged for teacher review" if flags else "No AI review flags")
        remarks = detail.get("final_remarks") or detail.get("ai_remarks") or ""
        self.remarks.setText(remarks)
        self.remarks.setVisible(bool(remarks))
        rows(self.question_table, [
            (qid, [qid, f"{item['awarded_marks']:g}/{item['max_marks']:g}",
                   f"{final_marks[qid]:g}" if qid in final_marks else "—",
                   "Review" if item.get("review_required") else "Clear"])
            for qid, item in self.questions.items()
        ])
        if prior_question not in self.questions and items:
            self.question_table.selectRow(0)
        self.show_question()
        self.audit.setPlainText(self.audit_text(detail, items))

    def show_question(self):
        qid = selected(self.question_table)
        item = self.questions.get(qid)
        if not item:
            self.question_text.clear()
            return
        text = [f"Question {qid}", f"Student answer: {item.get('student_answer', '')}",
                f"Expected answer: {item.get('expected_answer', '')}",
                f"AI feedback: {item.get('reason', '')}", f"Evidence: {item.get('evidence', '')}"]
        if item.get("review_required"):
            text.append(f"Review flag: {item.get('review_reason', '')}")
        if self.question_feedback.get(qid):
            text.append(f"Teacher feedback: {self.question_feedback[qid]}")
        self.question_text.setPlainText("\n\n".join(text))

    def audit_text(self, detail, items):
        audit = [f"AI evaluation created: {detail['created_at']}\nAI score: {detail['ai_score']:g}/{detail['max_score']:g}"]
        guidance = detail.get("grading_guidance")
        if guidance:
            audit.append(f"Grading guidance: {len(guidance['rules'])} captured teacher rule(s)\n"
                         f"Snapshot: {guidance['snapshot_id']}\nGrader version: {guidance['grader_version']}")
        snapshots = {entry["revision"]: entry["marks"] for entry in detail.get("question_review_history", [])}
        previous_marks = {item["question_id"]: item["awarded_marks"] for item in items}
        for event in detail.get("overrides", []):
            changes = []
            snapshot = snapshots.get(event["revision"])
            if snapshot is not None:
                for qid, mark in snapshot.items():
                    previous = previous_marks.get(qid) if previous_marks is not None else None
                    if previous != mark:
                        changes.append(f"Q {qid}: {previous if previous is not None else 'unknown'} → {mark:g}")
                previous_marks = snapshot
            elif event["previous_score"] != event["new_score"]:
                previous_marks = None
            audit.append(f"{event['created_at']}  ·  {event['action']}  ·  revision {event['revision']}\n"
                         f"Score: {event['previous_score']:g} → {event['new_score']:g}\n{event['reason']}"
                         + ("\n" + "\n".join(changes) if changes else ""))
        return "\n\n".join(audit)
