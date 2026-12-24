"""Review and correct the identity on camera-uploaded worksheets."""
import httpx
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLineEdit, QVBoxLayout

from backend.submission_identity import UNKNOWN_NAME
from .widgets import ImageViewer, button, label


class SubmissionIdentityDialog(QDialog):
    def __init__(self, app, parent, submission_id):
        super().__init__(parent)
        self.app = app
        self.submission_id = submission_id
        self.detail = None
        self.setWindowTitle("Edit student details")
        self.resize(950, 650)
        layout = QVBoxLayout(self)
        layout.addWidget(label("Student details", "title"))
        self.status = label("Loading worksheet…", "muted", True)
        layout.addWidget(self.status)
        split = QHBoxLayout()
        self.viewer = ImageViewer()
        split.addWidget(self.viewer, 3)
        form = QVBoxLayout()
        form.addWidget(label("Student name"))
        self.name = QLineEdit()
        self.name.setMaxLength(150)
        self.name.setPlaceholderText("Enter the name on the worksheet")
        form.addWidget(self.name)
        form.addWidget(label("Class and section"))
        self.classroom = QComboBox()
        form.addWidget(self.classroom)
        self.detected = label("", "muted", True)
        self.detected.setTextFormat(Qt.TextFormat.PlainText)
        form.addWidget(self.detected)
        form.addStretch()
        self.save = button("Save student details", tone="success")
        self.save.clicked.connect(self.save_identity)
        form.addWidget(self.save)
        self.cancel = button("Cancel")
        self.cancel.clicked.connect(self.reject)
        form.addWidget(self.cancel)
        split.addLayout(form, 2)
        layout.addLayout(split, 1)
        self.name.setEnabled(False)
        self.classroom.setEnabled(False)
        self.save.setEnabled(False)
        self.load()

    def load(self):
        client = self.app.client

        def fetch():
            detail = client.request("GET", f"/admin/submissions/{self.submission_id}")
            classes = client.request("GET", "/classes")
            images = []
            for page in detail["pages"]:
                try:
                    response = httpx.get(page["url"], timeout=30, follow_redirects=True)
                    response.raise_for_status()
                    images.append(response.content)
                except httpx.HTTPError:
                    images.append(b"")
            return detail, classes, images

        def ready(result):
            self.detail, classes, images = result
            detail = self.detail
            self.viewer.set_images(images)
            self.name.setText("" if detail["student_name"] == UNKNOWN_NAME else detail["student_name"])
            self.classroom.addItem("Select class and section", None)
            for classroom in sorted(classes, key=lambda item: item["name"]):
                self.classroom.addItem(classroom["name"], classroom["id"])
            index = self.classroom.findData(detail.get("pending_class_id") or detail["class_id"])
            self.classroom.setCurrentIndex(max(index, 0))
            detected_name = detail.get("detected_student_name") or "Unreadable or missing"
            detected_class = " ".join(filter(None, (detail.get("detected_class_label"), detail.get("detected_section"))))
            self.detected.setText(f"Detected name: {detected_name}\nDetected class: {detected_class or 'Unreadable or missing'}")
            queued = detail["status"] == "QUEUED"
            self.status.setText("A class correction is saved now and applied when this evaluation finishes." if queued else
                                "Check the original worksheet and correct its student details.")
            self.name.setEnabled(bool(detail["guest"]))
            self.classroom.setEnabled(bool(detail["guest"]))
            self.save.setEnabled(bool(detail["guest"]))

        self.app.submit(fetch, ready, self.status.setText)

    def save_identity(self):
        name = self.name.text().strip()
        class_id = self.classroom.currentData()
        payload = {}
        if name and name != self.detail["student_name"]:
            payload["student_name"] = name
        if class_id and class_id != (self.detail.get("pending_class_id") or self.detail["class_id"]):
            payload["class_id"] = class_id
        if not payload:
            self.status.setText("Enter a new name or select a different class to save.")
            return
        self.save.setEnabled(False)
        self.cancel.setEnabled(False)
        self.name.setEnabled(False)
        self.classroom.setEnabled(False)
        self.status.setText("Saving student details…")

        def failed(message):
            self.status.setText(str(message))
            self.save.setEnabled(True)
            self.cancel.setEnabled(True)
            self.name.setEnabled(True)
            self.classroom.setEnabled(True)

        def saved(result):
            self.detail = result
            self.accept()

        self.app.submit(lambda: self.app.client.request("PUT", f"/admin/submissions/{self.submission_id}/identity",
                                                        json=payload), saved, failed)
