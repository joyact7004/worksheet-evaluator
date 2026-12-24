"""ALC Admin and Teacher desktop application."""

import json
import math
from pathlib import Path
import sys
from uuid import uuid4

import httpx
from PyQt6.QtCore import QDate, QObject, QRunnable, QSize, QThreadPool, QTimer, Qt, QUrl, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
    QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QScrollArea, QSplitter,
    QStackedWidget, QTabWidget, QTextEdit, QVBoxLayout, QWidget, QDialog, QProgressBar,
)
from PyQt6.QtGui import QColor, QPixmap, QDesktopServices
from io import BytesIO
import socket

from api_batch_runner import BackendClient, run_api_batch, write_json, discover_keys, KEY_FOLDER
from app_paths import DATA_ROOT, PACKAGED
from batch_telemetry import BatchTelemetry, STEP_LABELS, TRACE_FILE
from .widgets import (
    ImageViewer, button, card, configure_style, highlight_submission_dates, icon, label, metric, rows,
    selected, submission_date_picker, table, worksheet_art,
)
from .management import ManagementPage
from .batch_steps import BatchModelDialog, BatchStepsDialog, duration, tokens, tracked_time
from .identity import SubmissionIdentityDialog
from .report import render_report
from evaluation_log import LOG_PATH as EVALUATION_LOG_PATH, record_evaluation_event


REGISTRY_FILE = DATA_ROOT / "backend-data" / "desktop-key-registry.json"
DEMO_ACCOUNTS = DATA_ROOT / "backend-data" / "test-accounts.json"
BATCH_OUTPUT = DATA_ROOT / "output" / "desktop-batches"


def read_registry():
    source = REGISTRY_FILE if REGISTRY_FILE.exists() else DATA_ROOT / "output/live-backend-demo/key-registry.json"
    if source.exists():
        data = json.loads(source.read_text(encoding="utf-8"))
        if isinstance(data.get("worksheets"), dict):
            return discover_keys(data)
    return discover_keys({"worksheets": {}, "rotations": {}})


class Signals(QObject):
    result = pyqtSignal(object)
    error = pyqtSignal(str)
    finished = pyqtSignal()


class Task(QRunnable):
    def __init__(self, function):
        super().__init__()
        self.function = function
        self.signals = Signals()

    def run(self):
        try:
            self.signals.result.emit(self.function())
        except Exception as exc:
            self.signals.error.emit(str(exc))
        finally:
            self.signals.finished.emit()


class LoginPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        outer = QHBoxLayout(self)
        outer.setContentsMargins(38, 30, 38, 30)
        outer.setSpacing(30)
        brand = QFrame()
        brand.setObjectName("loginBrand")
        left = QVBoxLayout(brand)
        left.setContentsMargins(38, 42, 38, 42)
        brand_row = QHBoxLayout()
        mark = label("A", "brandMark")
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(44, 44)
        brand_row.addWidget(mark)
        brand_row.addWidget(label("ALC Learn", "brand"))
        brand_row.addStretch()
        left.addLayout(brand_row)
        left.addStretch()
        title = label("More time\nfor learning.", wrap=True)
        title.setStyleSheet("font-size: 43px; font-weight: 750; color: white;")
        left.addWidget(title)
        sub = label("Evaluate worksheets, review learning progress and deliver feedback in one workspace.", wrap=True)
        sub.setStyleSheet("font-size: 16px; color: #E1D9FA;")
        left.addWidget(sub)
        left.addWidget(worksheet_art())
        left.addStretch()
        left.addWidget(label("Worksheet evaluation for teachers and center managers", wrap=True))
        outer.addWidget(brand, 5)
        form_wrap = QWidget()
        form_layout = QVBoxLayout(form_wrap)
        form_layout.setContentsMargins(24, 0, 24, 0)
        form_layout.addStretch()
        form, layout = card()
        layout.setContentsMargins(31, 30, 31, 30)
        layout.setSpacing(12)
        layout.addWidget(label("Welcome back", "title"))
        layout.addWidget(label("Sign in to your ALC workspace.", "muted", True))
        layout.addWidget(label("Backend URL"))
        self.url = QLineEdit("https://worksheet-evaluator-1.onrender.com" if PACKAGED else "http://127.0.0.1:8000")
        layout.addWidget(self.url)
        layout.addWidget(label("Email"))
        self.email = QLineEdit()
        self.email.setPlaceholderText("name@example.com")
        layout.addWidget(self.email)
        layout.addWidget(label("Password"))
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("Enter your password")
        layout.addWidget(self.password)
        self.signin = button("Sign in", True)
        self.signin.setMinimumHeight(45)
        self.signin.clicked.connect(self.sign_in)
        self.password.returnPressed.connect(self.sign_in)
        layout.addWidget(self.signin)
        self.error = label("", "warning", True)
        layout.addWidget(self.error)
        if DEMO_ACCOUNTS.exists():
            layout.addWidget(label("Local demo accounts", "muted"))
            demos = QHBoxLayout()
            for role in ("admin", "teacher"):
                control = button(f"Demo {role}")
                control.clicked.connect(lambda checked=False, r=role: self.demo(r))
                demos.addWidget(control)
            layout.addLayout(demos)
        form_layout.addWidget(form)
        form_layout.addStretch()
        outer.addWidget(form_wrap, 5)

    def demo(self, role):
        if not self.signin.isEnabled():
            return
        try:
            account = json.loads(DEMO_ACCOUNTS.read_text(encoding="utf-8"))[role]
            self.email.setText(account["email"])
            self.password.setText(account["password"])
            self.sign_in()
        except (OSError, KeyError, ValueError) as exc:
            self.error.setText(str(exc))

    def sign_in(self):
        if not self.email.text().strip() or not self.password.text():
            self.error.setText("Enter your email and password.")
            return
        self.signin.setEnabled(False)
        self.signin.setText("Signing in…")
        self.error.setText("Connecting to backend…")
        api, email, password = self.url.text().strip(), self.email.text().strip(), self.password.text()

        def authenticate():
            client = BackendClient(api, email, password)
            try:
                return client, client.request("GET", "/auth/me")
            except Exception:
                client.close()
                raise

        def ready(result):
            self.password.clear()
            client, user = result
            if user["role"] not in ("ADMIN", "TEACHER"):
                client.close()
                self.error.setText("This desktop app supports admin and teacher accounts.")
                return
            self.app.open_workspace(client, user)

        def finished():
            self.signin.setEnabled(True)
            self.signin.setText("Sign in")
        self.app.submit(authenticate, ready, self.error.setText, finished)


class KeyLibrary(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        layout = QVBoxLayout(self)
        layout.addWidget(label("Answer-key library", "title"))
        folder_hint = label("Organize local PDFs by class, subject, chapter and worksheet.", "muted", True)
        folder_hint.setToolTip(str(KEY_FOLDER))
        layout.addWidget(folder_hint)
        open_folder = button("Open answer-key folder", tone="info")
        open_folder.clicked.connect(self.open_folder)
        layout.addWidget(open_folder, alignment=Qt.AlignmentFlag.AlignLeft)
        pane, form = card("Add or replace a key")
        entry = QHBoxLayout()
        self.worksheet = QLineEdit()
        self.worksheet.setPlaceholderText("Worksheet ID")
        self.file = QLineEdit()
        self.file.setPlaceholderText("Choose a local answer-key PDF")
        browse = button("Browse", tone="info")
        browse.clicked.connect(self.browse)
        save = button("Save mapping", tone="success")
        save.clicked.connect(self.save)
        entry.addWidget(self.worksheet, 2)
        entry.addWidget(self.file, 4)
        entry.addWidget(browse)
        entry.addWidget(save)
        form.addLayout(entry)
        self.message = label("", "muted", True)
        form.addWidget(self.message)
        layout.addWidget(pane)
        pane2, l2 = card("Configured keys")
        self.table = table(["Worksheet ID", "PDF location", "Availability"])
        self.table.horizontalHeader().setStretchLastSection(False)
        l2.addWidget(self.table)
        remove = button("Remove selected mapping", tone="danger")
        remove.clicked.connect(self.remove)
        l2.addWidget(remove, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addWidget(pane2, 1)
        self.refresh()

    def open_folder(self):
        KEY_FOLDER.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(KEY_FOLDER)))

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select answer-key PDF", "", "PDF documents (*.pdf)")
        if path:
            self.file.setText(path)

    def save(self):
        worksheet, path = self.worksheet.text().strip(), Path(self.file.text().strip())
        if not worksheet or not path.is_file() or path.suffix.lower() != ".pdf":
            self.message.setText("Enter a worksheet ID and select an existing PDF.")
            return
        self.app.registry["worksheets"][worksheet] = str(path.resolve())
        self.app.save_registry()
        self.message.setText("Answer-key mapping saved.")
        self.refresh()

    def remove(self):
        key = selected(self.table)
        if key:
            self.app.registry["worksheets"].pop(key, None)
            self.app.save_registry()
            self.refresh()

    def refresh(self):
        self.app.registry = discover_keys(self.app.registry)
        rows(self.table, [(wid, [wid, path, "Ready" if Path(path).is_file() else "Missing"])
                          for wid, path in sorted(self.app.registry["worksheets"].items())])


class AdminPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.current_batch_id = None
        self.current_batch_date = None
        self.batch_items = {}
        self.upload_items = {}
        self.requeued_items = set()
        self.running = False
        self.polling = False
        self.retrying = False
        self.creating = False
        self.start_request = None
        self.worksheet_steps = {}
        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.poll)
        self.steps_timer = QTimer(self)
        self.steps_timer.setInterval(1000)
        self.steps_timer.timeout.connect(self.update_run_steps)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        header = QHBoxLayout()
        headings = QVBoxLayout()
        headings.setSpacing(4)
        headings.addWidget(label("Batch dashboard", "title"))
        headings.addWidget(label("Manage daily submissions and monitor evaluation progress.", "muted", True))
        header.addLayout(headings, 1)
        header.addStretch()
        qr = button("Student upload QR", glyph="qr", tone="info")
        qr.clicked.connect(self.show_upload_qr)
        view_log = button("Evaluation log", glyph="document", tone="info")
        view_log.clicked.connect(self.open_evaluation_log)
        header.addWidget(view_log, alignment=Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(qr, alignment=Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)
        banner = QFrame()
        banner.setObjectName("banner")
        bar = QHBoxLayout(banner)
        bar.setContentsMargins(18, 13, 18, 13)
        intro = QVBoxLayout()
        intro.setSpacing(3)
        intro.addWidget(label("Run evaluation", "heading"))
        intro.addWidget(label("Green calendar dates have pending submissions.", "muted", True))
        bar.addLayout(intro, 1)
        self.date = submission_date_picker()
        self.date.dateChanged.connect(self.refresh)
        date_controls = QHBoxLayout()
        date_controls.setSpacing(6)
        date_controls.addWidget(self.date)
        self.today_date = button("Today", tone="info")
        self.today_date.clicked.connect(lambda: self.date.setDate(QDate.currentDate()))
        date_controls.addWidget(self.today_date)
        date_group = QVBoxLayout()
        date_group.setSpacing(4)
        date_group.addWidget(label("Submission date", "muted"))
        date_group.addLayout(date_controls)
        bar.addLayout(date_group)
        refresh = button("Refresh", glyph="refresh", tone="info")
        refresh.clicked.connect(self.refresh)
        bar.addWidget(refresh, alignment=Qt.AlignmentFlag.AlignBottom)
        self.start = button("Start batch", True, "play")
        self.start.clicked.connect(self.start_batch)
        self.start.setEnabled(False)
        bar.addWidget(self.start, alignment=Qt.AlignmentFlag.AlignBottom)
        layout.addWidget(banner)
        metrics = QHBoxLayout()
        for title, attr, tone, glyph in (("Pending submissions", "pending", "lavender", "clock"), ("Unique worksheets", "unique", "blue", "book"),
                                         ("Keys available", "available", "mint", "check")):
            pane, value = metric(title, tone, glyph)
            setattr(self, attr, value)
            metrics.addWidget(pane)
        layout.addLayout(metrics)
        pane, top = card("Pending worksheet groups")
        self.preview = table(["Worksheet", "Pending", "Answer key"])
        self.preview.horizontalHeader().setStyleSheet("QHeaderView::section { padding: 8px 4px; }")
        self.preview.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.preview.setMinimumHeight(120)
        top.addWidget(self.preview)
        attach = button("Attach key PDF", tone="info")
        attach.clicked.connect(self.attach_key)
        self.preview_note = label("", "warning", True)
        controls = QHBoxLayout()
        controls.addWidget(self.preview_note, 1)
        controls.addWidget(attach)
        top.addLayout(controls)
        self.pending_date_button = button("View pending date", tone="warning")
        self.pending_date_button.clicked.connect(self.go_to_pending_date)
        self.pending_date_button.hide()
        top.addWidget(self.pending_date_button, alignment=Qt.AlignmentFlag.AlignRight)
        panes = QSplitter(Qt.Orientation.Horizontal)
        self.batch_tabs = QTabWidget()
        self.batch_tabs.setMinimumWidth(280)
        self.batch_tabs.addTab(pane, "Pending")
        history, h = card("Batch history")
        self.history = table(["Date", "Done", "Failed", "Status"])
        self.history.itemSelectionChanged.connect(self.history_selected)
        h.addWidget(self.history)
        self.batch_tabs.addTab(history, "History")
        uploads, upload_layout = card("Uploaded worksheets")
        upload_layout.addWidget(label("Select a worksheet to review or correct the student name and class.", "muted", True))
        self.uploads = table(["Student / Class", "Worksheet", "Status"])
        self.uploads.doubleClicked.connect(self.edit_uploaded_identity)
        upload_layout.addWidget(self.uploads, 1)
        self.edit_upload = button("Edit student details", tone="info")
        self.edit_upload.setEnabled(False)
        self.edit_upload.clicked.connect(self.edit_uploaded_identity)
        self.uploads.itemSelectionChanged.connect(self.update_upload_selection)
        upload_layout.addWidget(self.edit_upload)
        self.batch_tabs.addTab(uploads, "Uploads")
        panes.addWidget(self.batch_tabs)
        batch, bx = card("Selected batch")
        batch_controls = QHBoxLayout()
        self.batch_status = label("Select a batch", "status", True)
        batch_controls.addWidget(self.batch_status, 1)
        self.pause = button("Pause", tone="warning")
        self.pause.clicked.connect(self.pause_batch)
        self.pause.setEnabled(False)
        self.resume = button("Resume", True)
        self.resume.clicked.connect(lambda: self.run_selected())
        self.resume.setEnabled(False)
        batch_controls.addWidget(self.pause)
        batch_controls.addWidget(self.resume)
        bx.addLayout(batch_controls)
        self.batch_progress = QProgressBar()
        self.batch_progress.setRange(0, 1)
        self.batch_progress.setValue(0)
        self.batch_progress.setTextVisible(False)
        self.batch_progress.setFixedHeight(10)
        bx.addWidget(self.batch_progress)
        telemetry_bar = QHBoxLayout()
        self.batch_usage = label("", "muted", True)
        telemetry_bar.addWidget(self.batch_usage, 1)
        self.run_details = button("Run details", glyph="document", tone="info")
        self.run_details.setEnabled(False)
        self.run_details.clicked.connect(self.show_run_details)
        telemetry_bar.addWidget(self.run_details)
        bx.addLayout(telemetry_bar)
        self.items = table(["Student / Class", "Worksheet", "Progress", "Score", "Tokens"])
        self.items.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.items.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.items.doubleClicked.connect(self.open_evaluation)
        bx.addWidget(self.items)
        self.failure_detail = label("", "warning", True)
        self.failure_detail.hide()
        bx.addWidget(self.failure_detail)
        self.run_error = label("", "warning", True)
        self.run_error.hide()
        bx.addWidget(self.run_error)
        item_actions = QHBoxLayout()
        item_actions.addStretch()
        self.retry_button = button("Retry failed submission", glyph="refresh", tone="warning")
        self.retry_button.setEnabled(False)
        self.retry_button.clicked.connect(self.retry_failed_submission)
        item_actions.addWidget(self.retry_button)
        self.edit_batch_identity = button("Edit student details", tone="info")
        self.edit_batch_identity.setEnabled(False)
        self.edit_batch_identity.clicked.connect(self.edit_selected_batch_identity)
        item_actions.addWidget(self.edit_batch_identity)
        review = button("View selected evaluation", tone="info")
        review.clicked.connect(self.open_evaluation)
        item_actions.addWidget(review)
        bx.addLayout(item_actions)
        self.items.itemSelectionChanged.connect(self.update_batch_selection)
        panes.addWidget(batch)
        panes.setStretchFactor(0, 2)
        panes.setStretchFactor(1, 3)
        panes.setCollapsible(0, False)
        panes.setCollapsible(1, False)
        layout.addWidget(panes, 1)
        self.preview_data = {}
        self.refresh()

    def show_upload_qr(self):
        import qrcode
        from urllib.parse import urlsplit
        parsed = urlsplit(self.app.login.url.text().strip())
        host = parsed.hostname or "127.0.0.1"
        if host in ("localhost", "127.0.0.1", "::1"):
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
                    connection.connect(("8.8.8.8", 80))
                    host = connection.getsockname()[0]
            except OSError:
                self.app.notify("Enter a backend URL reachable from the phone.")
                return
        from urllib.parse import quote
        authority = f"[{host}]" if ":" in host else host
        if parsed.port is not None:
            authority += f":{parsed.port}"
        address = f"{parsed.scheme}://{authority}/upload?center={quote(self.app.user['center_id'], safe='')}"
        dialog = QDialog(self)
        dialog.setWindowTitle("Student upload QR")
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("Scan to upload a worksheet", "heading"))
        image = qrcode.make(address)
        data = BytesIO()
        image.save(data, format="PNG")
        pixmap = QPixmap()
        pixmap.loadFromData(data.getvalue())
        picture = QLabel()
        picture.setPixmap(pixmap.scaled(300, 300, Qt.AspectRatioMode.KeepAspectRatio))
        layout.addWidget(picture, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(label(address, "muted", True))
        layout.addWidget(label("The phone and backend must be able to reach this address.", "muted", True))
        dialog.exec()

    def selected_date(self):
        return self.date.date().toString("yyyy-MM-dd")

    def refresh(self, *_):
        self.app.registry = discover_keys(self.app.registry)
        day = self.selected_date()
        client = self.app.client

        def fetch():
            return (client.request("GET", "/admin/batch-preview", params={"date": day}),
                    client.request("GET", "/admin/batches", params={"date": day}),
                    client.request("GET", "/admin/submissions", params={"date": day}))

        def apply(result):
            if day != self.selected_date():
                return
            preview, batches, uploads = result
            self.preview_data = preview
            self.update_preview()
            self.upload_items = {item["submission_id"]: item for item in uploads}
            rows(self.uploads, [(item["submission_id"], [self.student_class_label(item),
                 item["worksheet_title"], f"{item['status'].title()} · Identity needed" if item["identity_pending"]
                 else item["status"].title()]) for item in uploads])
            self.update_upload_selection()
            self.history.blockSignals(True)
            rows(self.history, [(b["id"], [b["selected_date"], f"{b['evaluated_count']}/{b['total_count']}",
                                            b["failed_count"], b["status"]]) for b in batches])
            idx = next((i for i, b in enumerate(batches) if b["id"] == self.current_batch_id), None)
            if idx is None and batches:
                idx = 0
            if idx is not None:
                self.history.selectRow(idx)
            self.history.blockSignals(False)
            if idx is not None:
                self.fetch_batch(batches[idx]["id"])
            elif not self.running:
                self.current_batch_id = None
                self.current_batch_date = None
                self.batch_status.setText("No batches for this date")
                self.batch_progress.setRange(0, 1)
                self.batch_progress.setValue(0)
                rows(self.items, [])
                self.resume.setEnabled(False)
                self.update_batch_selection()

        self.app.submit(fetch, apply)

    def update_preview(self):
        data = self.preview_data
        worksheets = data.get("worksheets", [])
        keys = self.app.registry["worksheets"]
        ready = {w["worksheet_id"] for w in worksheets
                 if w["worksheet_id"] in keys and Path(keys[w["worksheet_id"]]).is_file()}
        self.pending.setText(str(data.get("pending_count", 0)))
        self.unique.setText(str(data.get("unique_worksheets", 0)))
        self.available.setText(f"{len(ready)}/{data['unique_worksheets']}" if data.get("unique_worksheets") else "—")
        rows(self.preview, [(w["worksheet_id"], [w["worksheet_title"], w["pending_count"],
                                                Path(keys[w["worksheet_id"]]).name if w["worksheet_id"] in ready else
                                                "Identify at run" if w["worksheet_id"] == "UNIDENTIFIED" else "Missing PDF"])
                            for w in worksheets])
        missing = sum(w["worksheet_id"] not in ready and w["worksheet_id"] != "UNIDENTIFIED" for w in worksheets)
        unidentified = any(w["worksheet_id"] == "UNIDENTIFIED" for w in worksheets)
        notes = []
        if missing:
            notes.append(f"{missing} key(s) missing. Affected copies will be skipped.")
        elif unidentified:
            notes.append("Worksheet headings will be identified when the batch starts.")
        pending_dates = data.get("pending_dates", [])
        highlight_submission_dates(self.date, [QDate.fromString(entry["submission_date"], "yyyy-MM-dd") for entry in pending_dates])
        other_dates = [entry for entry in pending_dates if entry["submission_date"] != self.selected_date()]
        self.pending_date_button.setVisible(bool(other_dates))
        if other_dates:
            self.next_pending_date = other_dates[0]["submission_date"]
            total = sum(entry["pending_count"] for entry in other_dates)
            notes.append(f"{total} pending on other submission dates.")
            date_text = QDate.fromString(self.next_pending_date, "yyyy-MM-dd").toString("dd MMM")
            self.pending_date_button.setText(f"View pending for {date_text}")
        self.preview_note.setText("\n".join(notes))
        self.start.setEnabled(not self.running and not self.retrying and not self.creating
                              and data.get("pending_count", 0) > 0)

    def go_to_pending_date(self):
        if not self.running and getattr(self, "next_pending_date", None):
            self.date.setDate(QDate.fromString(self.next_pending_date, "yyyy-MM-dd"))

    def open_evaluation_log(self):
        if EVALUATION_LOG_PATH.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(EVALUATION_LOG_PATH)))
        else:
            self.app.notify("No evaluation log has been recorded yet.")

    def show_run_error(self, event, message):
        record_evaluation_event(event, batch_id=self.current_batch_id, detail=message,
                                selected_date=self.selected_date())
        self.run_error.setText(str(message)[:220] + ("…" if len(str(message)) > 220 else ""))
        self.run_error.setToolTip(str(message))
        self.run_error.show()
        self.app.notify(str(message))

    def attach_key(self):
        wid = selected(self.preview)
        if wid:
            path, _ = QFileDialog.getOpenFileName(self, f"Answer key for {wid}", "", "PDF documents (*.pdf)")
            if path:
                self.app.registry["worksheets"][wid] = path
                self.app.save_registry()
                self.update_preview()

    def history_selected(self):
        bid = selected(self.history)
        if bid and not self.running:
            self.fetch_batch(bid)

    def fetch_batch(self, bid):
        self.current_batch_id = bid
        self.app.submit(lambda: self.app.client.request("GET", f"/admin/batches/{bid}"),
                        lambda result: self.set_batch(result) if self.current_batch_id == bid else None)

    def set_batch(self, result):
        batch, items = result["batch"], result["items"]
        self.current_batch_id = batch["id"]
        self.current_batch_date = batch.get("selected_date", self.selected_date())
        self.batch_items = {item["submission_id"]: item for item in items}
        evaluated = sum(i["state"] == "EVALUATED" for i in items)
        failed = sum(i["state"] == "FAILED" for i in items)
        self.batch_status.setText(f"{evaluated}/{len(items)} evaluated · {failed} failed · {batch['status'].title()}")
        self.batch_progress.setRange(0, max(1, len(items)))
        self.batch_progress.setValue(evaluated + failed)
        self.worksheet_steps = {}
        rows(self.items, [(i["submission_id"], [self.student_class_label(i), i["worksheet_title"],
                                               self.batch_item_progress(i),
                                               f"{i['ai_score']:g}/{i['max_score']:g}" if i.get("ai_score") is not None else "—",
                                               "—"])
                          for i in items])
        self.resume.setEnabled(not self.running and batch["status"] == "RUNNING")
        self.run_details.setEnabled(True)
        self.update_run_steps()
        self.update_batch_selection()

    def update_run_steps(self):
        if not self.current_batch_id:
            return
        job_dir = BATCH_OUTPUT / self.current_batch_id
        model, trace_rows = BatchTelemetry(job_dir / TRACE_FILE).snapshot()
        self.worksheet_steps = {}
        for step in trace_rows:
            if step["submission_id"]:
                self.worksheet_steps.setdefault(step["submission_id"], []).append(step)
        if trace_rows:
            runs = [row for row in trace_rows if row["stage"] == "run"
                    and (self.running or row["state"] != "running")]
            shared = [row for row in trace_rows if row["stage"] == "key"]
            self.batch_usage.setText(f"{model or 'Codex default'} · {tokens(trace_rows, '0 recorded')} tokens · "
                                     f"{duration(tracked_time(runs))} elapsed")
            active_keys = any(row["state"] == "running" for row in shared) and self.running
            if active_keys:
                self.batch_usage.setText(self.batch_usage.text() + " · Preparing answer keys")
        else:
            self.batch_usage.setText("Preparing local runner…" if self.running else "Run details are stored on the manager PC.")
        for row in range(self.items.rowCount()):
            sid = self.items.item(row, 0).data(Qt.ItemDataRole.UserRole)
            item = self.batch_items[sid]
            progress = self.batch_item_progress(item)
            progress_cell, token_cell = self.items.item(row, 2), self.items.item(row, 4)
            if progress_cell.text() != progress:
                progress_cell.setText(progress)
                progress_cell.setToolTip(progress)
            steps = self.worksheet_steps.get(sid, [])
            if item["state"] == "QUEUED" and self.running and steps and steps[-1]["state"] == "running":
                progress_cell.setForeground(QColor("#24467C"))
            elif item["state"] == "QUEUED":
                progress_cell.setForeground(QColor("#955012"))
            token_count = tokens(steps)
            if token_cell.text() != token_count:
                token_cell.setText(token_count)
                token_cell.setToolTip(f"{token_count} recorded worksheet tokens. Open Run details for each call.")

    def show_run_details(self):
        bid, sid = self.current_batch_id, selected(self.items)
        if bid:
            dialog = BatchStepsDialog(self, BATCH_OUTPUT / bid,
                                      lambda: self.batch_items.get(sid),
                                      lambda: self.running and self.current_batch_id == bid)
            dialog.exec()
            dialog.deleteLater()

    def batch_item_progress(self, item):
        if item["state"] == "FAILED":
            current = item.get("submission_status")
            if current == "PENDING" or (current in (None, "FAILED") and
                                        (self.current_batch_id, item["submission_id"]) in self.requeued_items):
                return "Requeued"
            if current == "QUEUED":
                return "Retry queued"
            if current == "EVALUATED":
                return "Evaluated on retry"
        if item["state"] == "QUEUED":
            steps = self.worksheet_steps.get(item["submission_id"], [])
            if self.running and steps:
                last = steps[-1]
                if last["state"] == "running":
                    return STEP_LABELS[last["stage"]]
                if last["stage"] == "sync" and last["state"] == "done":
                    return "Saved"
                if last["state"] == "failed":
                    return "Step failed · waiting"
            if item["attempts"]:
                return "Claimed / grading"
        return item["state"].title()

    def update_batch_selection(self):
        item = self.batch_items.get(selected(self.items))
        self.edit_batch_identity.setEnabled(bool(item and item.get("guest")))
        failed = bool(item and item["state"] == "FAILED")
        progress = self.batch_item_progress(item) if item else ""
        self.retry_button.setEnabled(progress == "Failed" and not self.running and not self.retrying)
        self.failure_detail.setVisible(failed)
        if failed:
            if progress == "Requeued":
                reason = f"Requeued for {self.current_batch_date}. Start a new batch for this date."
            elif progress == "Retry queued":
                reason = "This submission is already queued in a retry batch."
            elif progress == "Evaluated on retry":
                reason = "The retry successfully evaluated this submission. Open its evaluation to review it."
            else:
                reason = item.get("error") or item.get("failure_code") or "Unknown failure"
            self.failure_detail.setText(reason[:220] + ("…" if len(reason) > 220 else ""))
            self.failure_detail.setToolTip(reason)

    def update_upload_selection(self):
        item = self.upload_items.get(selected(self.uploads))
        self.edit_upload.setEnabled(bool(item and item.get("guest")))

    def student_class_label(self, item):
        class_name = item["class_name"]
        if item.get("pending_class_name"):
            class_name = f"{item['pending_class_name']} (correction queued)"
        return f"{item['student_name']} / {class_name}"

    def edit_uploaded_identity(self, *_):
        self.open_identity_editor(self.upload_items.get(selected(self.uploads)))

    def edit_selected_batch_identity(self):
        self.open_identity_editor(self.batch_items.get(selected(self.items)))

    def open_identity_editor(self, item):
        if not item or not item.get("guest"):
            return
        dialog = SubmissionIdentityDialog(self.app, self, item["submission_id"])
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.app.notify("Student details saved. Class correction will apply after evaluation." if
                            dialog.detail.get("pending_class_id") else "Student details saved.")
            self.refresh()

    def retry_failed_submission(self):
        item = self.batch_items.get(selected(self.items))
        if self.running or self.retrying or not item or self.batch_item_progress(item) != "Failed":
            return
        sid = item["submission_id"]
        original_batch = self.current_batch_id
        original_date = self.current_batch_date or self.selected_date()
        self.retrying = True
        self.start.setEnabled(False)
        self.update_batch_selection()

        def done(_):
            self.requeued_items.add((original_batch, sid))
            record_evaluation_event("submission_requeued", batch_id=original_batch, submission_id=sid,
                                    submission_date=original_date)
            self.app.notify(f"Submission returned to pending for {original_date}. Click Start batch.")
            self.batch_tabs.setCurrentIndex(0)
            if self.selected_date() != original_date:
                self.date.setDate(QDate.fromString(original_date, "yyyy-MM-dd"))
            else:
                self.refresh()

        def finished():
            self.retrying = False
            self.update_batch_selection()
            self.update_preview()

        self.app.submit(lambda: self.app.client.request("POST", f"/admin/submissions/{sid}/retry"),
                        done, lambda message: self.show_run_error("retry_failed", message), finished)

    def start_batch(self):
        if self.running or self.retrying or self.creating:
            return
        date_value = self.selected_date()
        dialog = BatchModelDialog(self, date_value)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        model = dialog.model
        dialog.deleteLater()
        if not accepted:
            return
        if self.start_request is None or self.start_request[0] != date_value:
            self.start_request = (date_value, uuid4().hex)
        key = self.start_request[1]
        self.run_error.hide()
        self.creating = True
        self.start.setEnabled(False)
        self.batch_status.setText("Creating batch…")

        def created(result):
            self.creating = False
            self.start_request = None
            self.set_batch(result)
            self.batch_tabs.setCurrentIndex(1)
            if result["batch"]["status"] == "RUNNING":
                self.run_selected(model=model)
                self.refresh()
            else:
                self.refresh()

        def failed(message):
            self.creating = False
            self.show_run_error("batch_creation_failed", message)
            self.update_preview()

        self.app.submit(lambda: self.app.client.request("POST", "/admin/batches",
                                                        json={"date": date_value, "idempotency_key": key}),
                        created, failed)

    def run_selected(self, *, model=None):
        bid = self.current_batch_id
        if self.running or self.retrying or not bid:
            return
        self.running = True
        self.run_error.hide()
        self.update_batch_selection()
        self.job_dir = BATCH_OUTPUT / bid
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self.resume.setEnabled(False)
        self.pause.setEnabled(True)
        self.start.setEnabled(False)
        self.date.setEnabled(False)
        self.today_date.setEnabled(False)
        self.history.setEnabled(False)
        self.batch_status.setText("Preparing local worker pool…")
        self.timer.start()
        self.steps_timer.start()
        self.update_run_steps()
        client, registry = self.app.client, json.loads(json.dumps(self.app.registry))

        def done(result):
            self.set_batch(result)
            self.app.notify("Batch run ended. Review any flagged or failed copies.")

        def finished():
            self.running = False
            self.timer.stop()
            self.steps_timer.stop()
            self.pause.setEnabled(False)
            self.date.setEnabled(True)
            self.today_date.setEnabled(True)
            self.history.setEnabled(True)
            self.update_run_steps()
            self.update_preview()
            self.refresh()

        self.app.submit(lambda: run_api_batch(client, bid, registry, self.job_dir, workers=2, model=model),
                        done, lambda message: self.show_run_error("desktop_batch_failed", message), finished)

    def pause_batch(self):
        if self.running:
            (self.job_dir / "pause.request").touch()
            self.pause.setEnabled(False)
            self.batch_status.setText("Pausing after active copies finish…")

    def poll(self):
        if self.polling or not self.running or not self.current_batch_id:
            return
        self.polling = True
        bid = self.current_batch_id
        self.app.submit(lambda: self.app.client.request("GET", f"/admin/batches/{bid}"),
                        self.set_batch, self.app.notify, lambda: setattr(self, "polling", False))

    def open_evaluation(self):
        item = self.batch_items.get(selected(self.items))
        if item and item.get("evaluation_id"):
            self.app.open_review(item["evaluation_id"], item, admin=True)
        else:
            self.app.notify("Select an evaluated submission.")


class TeacherPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.evaluations = []
        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        header = QHBoxLayout()
        heading = QVBoxLayout()
        heading.setSpacing(5)
        heading.addWidget(label("Review queue", "title"))
        heading.addWidget(label("Review student work and approve feedback for your classes.", "muted", True))
        header.addLayout(heading, 1)
        header.addStretch()
        refresh = button("Refresh", glyph="refresh", tone="info")
        refresh.clicked.connect(self.refresh)
        header.addWidget(refresh, alignment=Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)
        metrics = QHBoxLayout()
        for name, attr, tone, glyph in (("Awaiting approval", "pending", "lavender", "clock"),
                                        ("AI review flags", "flagged", "amber", "flag"),
                                        ("Approved", "approved", "mint", "check")):
            pane, value = metric(name, tone, glyph)
            setattr(self, attr, value)
            metrics.addWidget(pane)
        layout.addLayout(metrics)
        pane, box = card("Class evaluations")
        filters = QHBoxLayout()
        filters.addWidget(label("Class", "muted"))
        self.classes = QComboBox()
        self.classes.addItem("All assigned classes", None)
        self.classes.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.classes)
        filters.addWidget(label("Status", "muted"))
        self.filter = QComboBox()
        for name, value in (("All results", None), ("Awaiting approval", "PENDING_REVIEW"), ("Approved", "APPROVED")):
            self.filter.addItem(name, value)
        self.filter.currentIndexChanged.connect(self.show_rows)
        filters.addWidget(self.filter)
        filters.addStretch()
        box.addLayout(filters)
        self.table = table(["Student", "Worksheet", "Subject", "AI score", "Final score", "Review", "Publication"])
        for column in (2, 3, 4, 5, 6):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.doubleClicked.connect(self.open_selected)
        box.addWidget(self.table)
        self.empty_state = label("", "muted", True)
        box.addWidget(self.empty_state)
        review = button("Open selected evaluation", tone="info")
        review.clicked.connect(self.open_selected)
        box.addWidget(review, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addWidget(pane, 1)
        self.refresh()

    def set_classes(self, classes):
        current = self.classes.currentData()
        self.classes.blockSignals(True)
        self.classes.clear()
        self.classes.addItem("All assigned classes", None)
        for item in classes:
            self.classes.addItem(item["name"], item["id"])
        index = self.classes.findData(current)
        self.classes.setCurrentIndex(max(0, index))
        self.classes.blockSignals(False)

    def refresh(self, *_):
        classroom = self.classes.currentData()
        client = self.app.client
        def fetch():
            return (client.request("GET", "/classes"),
                    client.request("GET", "/teacher/evaluations", params={"class_id": classroom} if classroom else {}))
        def apply(result):
            if classroom != self.classes.currentData():
                return
            self.set_classes(result[0])
            if classroom != self.classes.currentData():
                self.refresh()
            else:
                self.set_evaluations(result[1])
        self.app.submit(fetch, apply)

    def set_evaluations(self, evaluations):
        self.evaluations = evaluations
        self.show_rows()

    def show_rows(self, *_):
        self.pending.setText(str(sum(e["approval_status"] == "PENDING_REVIEW" for e in self.evaluations)))
        self.flagged.setText(str(sum(bool(e["ai_needs_review"]) for e in self.evaluations)))
        self.approved.setText(str(sum(e["approval_status"] == "APPROVED" for e in self.evaluations)))
        status = self.filter.currentData()
        visible = [e for e in self.evaluations if status is None or e["approval_status"] == status]
        rows(self.table, [(e["id"], [e["student_name"], e["worksheet_title"], e["subject"],
                                    f"{e['ai_score']:g}/{e['max_score']:g}", f"{e['final_score']:g}/{e['max_score']:g}",
                                    "Flagged" if e["ai_needs_review"] else "Clear",
                                    "Approved" if e["approval_status"] == "APPROVED" else "Pending review"])
                          for e in visible])
        self.empty_state.setText("No evaluations match this filter." if not visible else f"{len(visible)} evaluation(s) · Select a row to review.")

    def open_selected(self):
        eid = selected(self.table)
        item = next((e for e in self.evaluations if e["id"] == eid), None)
        if item:
            self.app.open_review(eid, item, admin=False)


class ReviewPage(QWidget):
    def __init__(self, app, eid, metadata, admin=False):
        super().__init__()
        self.app, self.eid, self.metadata, self.admin = app, eid, metadata, admin
        self.detail = None
        self.busy = True
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        back = button("‹ Back")
        back.clicked.connect(app.close_review)
        top.addWidget(back)
        self.title = label(metadata.get("worksheet_title", "Worksheet review"), "title", True)
        top.addWidget(self.title, 1)
        self.status = label("Loading…", "badge")
        top.addWidget(self.status)
        layout.addLayout(top)
        self.subtitle = label(f"{metadata.get('student_name', 'Student')} · {metadata.get('subject', '')}", "muted")
        layout.addWidget(self.subtitle)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        original, ob = card("Original worksheet")
        self.viewer = ImageViewer()
        ob.addWidget(self.viewer, 1)
        splitter.addWidget(original)
        right, rb = card("Evaluation")
        metrics = QHBoxLayout()
        first, self.ai_score = metric("AI score", "blue", "document")
        second, self.final_score = metric("Final score", "mint", "check")
        metrics.addWidget(first)
        metrics.addWidget(second)
        rb.addLayout(metrics)
        self.flags = label("", "warning", True)
        rb.addWidget(self.flags)
        self.tabs = QTabWidget()
        assessment = QWidget()
        assess = QVBoxLayout(assessment)
        self.ai_remarks = label("", "muted", True)
        assess.addWidget(self.ai_remarks)
        self.question_table = table(["Question", "AI mark", "Final mark", "Review"])
        self.question_table.itemSelectionChanged.connect(self.show_question)
        self.mark_inputs = {}
        self.draft_marks = {}
        assess.addWidget(self.question_table, 3)
        self.question_text = QTextEdit()
        self.question_text.setReadOnly(True)
        assess.addWidget(self.question_text, 2)
        self.tabs.addTab(assessment, "Question marks" if not admin else "Assessment")
        review = QWidget()
        review.setObjectName("tabContent")
        review_layout = QVBoxLayout(review)
        review_layout.setSpacing(8)
        self.mark_summary = label("The final score is calculated from the question marks.", "muted", True)
        review_layout.addWidget(self.mark_summary)
        review_layout.addWidget(label("Final remarks"))
        self.remarks = QTextEdit()
        self.remarks.setMinimumHeight(94)
        self.remarks.setPlaceholderText("Feedback to the student")
        review_layout.addWidget(self.remarks, 1)
        review_layout.addWidget(label("Reason for changes"))
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("Required when marks or remarks are changed")
        review_layout.addWidget(self.reason)
        self.confirmed = QCheckBox("I have reviewed the flagged answers")
        review_layout.addWidget(self.confirmed)
        feedback = QWidget()
        feedback.setObjectName("tabContent")
        feedback_layout = QVBoxLayout(feedback)
        feedback_layout.setContentsMargins(10, 10, 10, 10)
        feedback_layout.setSpacing(7)
        feedback_layout.addWidget(label("Save reusable grading guidance for the same class and key. It becomes available after teacher approval.", "muted", True))
        self.feedback_scope = QComboBox()
        feedback_layout.addWidget(self.feedback_scope)
        self.feedback_text = QTextEdit()
        self.feedback_text.setMinimumHeight(78)
        self.feedback_text.setMaximumHeight(122)
        self.feedback_text.setPlaceholderText("Example: Accept H as an abbreviation for hydrogen in this question.")
        feedback_layout.addWidget(self.feedback_text, 2)
        self.save_feedback = button("Save improvement", tone="success")
        self.save_feedback.clicked.connect(self.save_improvement)
        feedback_layout.addWidget(self.save_feedback, alignment=Qt.AlignmentFlag.AlignRight)
        feedback_layout.addWidget(label("Recorded improvements", "heading"))
        self.feedback_history = QTextEdit()
        self.feedback_history.setMinimumHeight(55)
        self.feedback_history.setReadOnly(True)
        feedback_layout.addWidget(self.feedback_history, 2)
        control = QHBoxLayout()
        self.save = button("Save changes", tone="success")
        self.approve = button("Approve && publish", tone="success")
        self.report = button("Open approved report", tone="info")
        self.report.clicked.connect(self.open_report)
        self.save.clicked.connect(lambda: self.save_review(False))
        self.approve.clicked.connect(lambda: self.save_review(True))
        control.addWidget(self.save)
        control.addWidget(self.approve)
        control.addWidget(self.report)
        if not admin:
            for content, title in ((review, "Teacher review"), (feedback, "Improve AI evaluation")):
                surface = QScrollArea()
                surface.setWidgetResizable(True)
                surface.setWidget(content)
                self.tabs.addTab(surface, title)
        audit = QTextEdit()
        audit.setReadOnly(True)
        self.audit = audit
        self.tabs.addTab(audit, "Audit history")
        rb.addWidget(self.tabs, 1)
        if not admin:
            rb.addLayout(control)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)
        self.save.setEnabled(False)
        self.approve.setEnabled(False)
        self.report.setEnabled(False)
        self.save_feedback.setEnabled(False)
        self.load()

    def load(self):
        client, eid = self.app.client, self.eid
        route = "admin" if self.admin else "teacher"

        def fetch():
            detail = client.request("GET", f"/{route}/evaluations/{eid}")
            images = []
            for page in detail["pages"]:
                try:
                    response = httpx.get(page["url"], timeout=30, follow_redirects=True)
                    response.raise_for_status()
                    images.append(response.content)
                except httpx.HTTPError:
                    images.append(b"")
            return detail, images

        def ready(value):
            detail, images = value
            self.detail = detail
            self.viewer.set_images(images)
            self.set_detail(detail)

        self.loading = True
        self.set_review_busy(True)

        def finished():
            self.loading = False
            self.set_review_busy(False)

        self.app.submit(fetch, ready, self.app.notify, finished)

    def set_detail(self, detail):
        prior_question = selected(self.question_table)
        had_scope = self.feedback_scope.count() > 0
        prior_scope = self.feedback_scope.currentData()
        self.detail = detail
        self.metadata["student_name"] = detail.get("student_name", self.metadata.get("student_name", "Student"))
        self.subtitle.setText(f"{self.metadata['student_name']} · {detail.get('subject', '')}")
        self.title.setText(detail["worksheet_title"])
        self.status.setText("Published" if detail["approval_status"] == "APPROVED" else "Pending teacher approval")
        self.status.setProperty("state", "approved" if detail["approval_status"] == "APPROVED" else "pending")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.ai_score.setText(f"{detail['ai_score']:g}/{detail['max_score']:g}")
        items = detail["ai_raw_json"]["items"]
        stored_marks = detail.get("final_question_marks")
        self.draft_marks = dict(stored_marks if stored_marks is not None else
                                {i["question_id"]: i["awarded_marks"] for i in items})
        self.mark_inputs = {}
        self.ai_remarks.setText(detail["ai_remarks"])
        flags = sum(i["review_required"] for i in items)
        self.flags.setText(f"{flags} item(s) flagged for teacher review" if flags else "No AI review flags")
        self.question_table.setRowCount(0)
        rows(self.question_table, [(i["question_id"], [i["question_id"], f"{i['awarded_marks']:g}/{i['max_marks']:g}",
                                                       f"{self.draft_marks[i['question_id']]:g}" if stored_marks is not None else "—",
                                                       "Review" if i["review_required"] else "Clear"]) for i in items])
        if not self.admin:
            for index, item in enumerate(items):
                qid = item["question_id"]
                spin = QDoubleSpinBox()
                is_binary = detail.get("question_types", {}).get(qid) == "true_false"
                spin.setDecimals(0 if is_binary else 6)
                spin.setStyleSheet("padding: 2px 5px;")
                spin.setSingleStep(1 if is_binary else 0.5)
                spin.setRange(0, item["max_marks"])
                spin.setValue(self.draft_marks[qid])
                spin.setSuffix(f" / {item['max_marks']:g}")
                spin.setKeyboardTracking(False)
                spin.valueChanged.connect(lambda value, question=qid: self.change_mark(question, value))
                self.question_table.setCellWidget(index, 2, spin)
                self.mark_inputs[qid] = spin
        self.feedback_scope.clear()
        self.feedback_scope.addItem("Entire worksheet", None)
        for item in items:
            self.feedback_scope.addItem(f"Question {item['question_id']}", item["question_id"])
        self.show_feedback(detail.get("improvement_feedback", []))
        if items:
            index = next((n for n, item in enumerate(items) if item["question_id"] == prior_question), 0)
            self.question_table.selectRow(index)
            self.show_question()
        if had_scope:
            index = self.feedback_scope.findData(prior_scope)
            if index >= 0:
                self.feedback_scope.setCurrentIndex(index)
        self.update_total()
        self.remarks.setPlainText(detail["final_remarks"])
        self.reason.clear()
        self.confirmed.setChecked(False)
        self.confirmed.setVisible(bool(detail["ai_needs_review"]))
        self.save.setEnabled(not self.admin)
        self.approve.setEnabled(not self.admin)
        self.report.setEnabled(detail["approval_status"] == "APPROVED")
        self.save_feedback.setEnabled(not self.admin)
        audit = [f"AI evaluation created: {detail['created_at']}\nAI score: {detail['ai_score']:g}/{detail['max_score']:g}"]
        guidance = detail.get("grading_guidance")
        if guidance:
            audit.append(f"Grading guidance: {len(guidance['rules'])} captured teacher rule(s)\n"
                         f"Snapshot: {guidance['snapshot_id']}\nGrader version: {guidance['grader_version']}")
        snapshots = {entry["revision"]: entry["marks"] for entry in detail.get("question_review_history", [])}
        previous_marks = {i["question_id"]: i["awarded_marks"] for i in items}
        for event in detail.get("overrides", []):
            changes = []
            if event["revision"] in snapshots:
                snapshot = snapshots[event["revision"]]
                for qid, mark in snapshot.items():
                    previous = previous_marks.get(qid) if previous_marks is not None else None
                    if previous != mark:
                        changes.append(f"Q {qid}: {previous if previous is not None else 'unknown'} → {mark:g}")
                previous_marks = snapshot
            elif event["previous_score"] != event["new_score"]:
                previous_marks = None
            audit.append(f"{event['created_at']}  ·  {event['action']}  ·  revision {event['revision']}\n"
                         f"Score: {event['previous_score']:g} → {event['new_score']:g}\n{event['reason']}" +
                         ("\n" + "\n".join(changes) if changes else ""))
        self.audit.setPlainText("\n\n".join(audit))

    def change_mark(self, qid, value):
        self.draft_marks[qid] = value
        self.update_total()

    def update_total(self):
        detail = self.detail
        if not detail:
            return
        total = math.fsum(self.draft_marks.values())
        if self.admin:
            total = detail["final_score"]
        self.final_score.setText(f"{total:g}/{detail['max_score']:g}")
        if detail.get("final_question_marks") is None:
            self.mark_summary.setText(f"Earlier total-only review: {detail['final_score']:g}. Check each question, then save the new breakdown.")
        else:
            self.mark_summary.setText(f"Question marks total: {total:g}/{detail['max_score']:g}")

    def show_feedback(self, notes):
        self.feedback_history.setPlainText("\n\n".join(
            f"{note['teacher_name']} · {'Question ' + note['question_id'] if note['question_id'] else 'Entire worksheet'}\n"
            f"{note['guidance']}\nSaved revision {note['source_revision']} · {note['created_at']}" for note in notes
        ) or "No improvement guidance recorded yet.")

    def show_question(self):
        qid = selected(self.question_table)
        if self.detail and qid:
            item = next((i for i in self.detail["ai_raw_json"]["items"] if i["question_id"] == qid), None)
            if item:
                if hasattr(self, "feedback_scope") and not self.feedback_text.toPlainText().strip():
                    index = self.feedback_scope.findData(qid)
                    if index >= 0:
                        self.feedback_scope.setCurrentIndex(index)
                self.question_text.setPlainText(
                    f"Question {qid}\nStudent answer: {item['student_answer']}\n\n"
                    f"Expected answer: {item['expected_answer']}\n\n"
                    f"AI feedback: {item['reason']}\nEvidence: {item['evidence']}" +
                    (f"\n\nReview flag: {item['review_reason']}" if item["review_required"] else "")
                )

    def save_improvement(self):
        detail = self.detail
        if not detail or self.admin or self.busy:
            return
        guidance = self.feedback_text.toPlainText().strip()
        if not guidance:
            self.app.notify("Enter improvement guidance first.")
            return
        if self.draft_marks != detail.get("final_question_marks"):
            self.app.notify("Save the question marks before recording guidance.")
            self.tabs.setCurrentIndex(1)
            return
        payload = {"revision": detail["revision"], "question_id": self.feedback_scope.currentData(),
                   "guidance": guidance}
        client, eid = self.app.client, self.eid
        self.set_review_busy(True)

        def save():
            client.request("POST", f"/teacher/evaluations/{eid}/improvement-feedback", json=payload)
            return client.request("GET", f"/teacher/evaluations/{eid}")

        def saved(result):
            self.feedback_text.clear()
            self.detail["improvement_feedback"] = result["improvement_feedback"]
            self.show_feedback(result["improvement_feedback"])
            self.app.notify("Improvement saved. Approved reviews can guide future batches.")

        self.app.submit(save, saved, self.app.notify, lambda: self.set_review_busy(False))

    def set_review_busy(self, busy):
        self.busy = busy
        for widget in (self.save, self.approve, self.save_feedback, self.remarks, self.reason,
                       self.confirmed, self.feedback_text, self.feedback_scope, *self.mark_inputs.values()):
            widget.setEnabled(not busy and not self.admin and self.detail is not None)
        self.report.setEnabled(not busy and bool(self.detail) and self.detail["approval_status"] == "APPROVED")

    def write_report(self):
        directory = DATA_ROOT / "backend-data" / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"evaluation-{self.eid}-revision-{self.detail['revision']}.html"
        path.write_text(render_report(self.detail, self.metadata), encoding="utf-8")
        return path

    def open_report(self):
        try:
            path = self.write_report()
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                self.app.notify(f"Report saved to {path}")
        except (OSError, ValueError) as exc:
            self.app.notify(f"Could not create report: {exc}")

    def save_review(self, approve):
        detail = self.detail
        if not detail or self.admin or self.busy:
            return
        marks, remarks, reason = dict(self.draft_marks), self.remarks.toPlainText(), self.reason.text().strip()
        changed = marks != detail.get("final_question_marks") or remarks != detail["final_remarks"]
        if changed and not reason:
            self.app.notify("Enter a reason for the changed marks or remarks.")
            self.tabs.setCurrentIndex(1)
            return
        if approve and detail["ai_needs_review"] and not self.confirmed.isChecked():
            self.app.notify("Acknowledge the flagged answers before approving.")
            self.tabs.setCurrentIndex(1)
            return
        if not changed and not approve:
            self.app.notify("No changes to save.")
            return
        self.set_review_busy(True)
        client, eid, confirmed = self.app.client, self.eid, self.confirmed.isChecked()

        def save():
            revision = detail["revision"]
            if changed:
                response = client.request("PUT", f"/teacher/evaluations/{eid}/question-review",
                                          json={"revision": revision, "marks": [{"question_id": qid, "final_marks": mark}
                                                                              for qid, mark in marks.items()],
                                                "final_remarks": remarks, "reason": reason})
                revision = response["revision"]
            if approve:
                client.request("POST", f"/teacher/evaluations/{eid}/approve",
                               json={"revision": revision, "review_confirmed": confirmed})
            return client.request("GET", f"/teacher/evaluations/{eid}")

        def saved(result):
            self.set_detail(result)
            if approve:
                try:
                    path = self.write_report()
                    self.app.notify(f"Approved. HTML report saved to {path}")
                except (OSError, ValueError) as exc:
                    self.app.notify(f"Approved, but report creation failed: {exc}")
            else:
                self.app.notify("Changes saved. Approval required.")

        # Refresh on failure because saving marks may have succeeded before approval failed.
        def failed(message):
            self.app.notify(message)
            self.load()

        self.app.submit(save, saved, failed, lambda: self.set_review_busy(False) if not self.loading else None)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ALC Worksheet Evaluator")
        self.resize(1360, 850)
        self.setMinimumSize(1050, 720)
        self.pool = QThreadPool.globalInstance()
        self.tasks = set()
        self.client = None
        self.user = None
        self.registry = read_registry()
        self.review = None
        self.root = QStackedWidget()
        self.root.setObjectName("root")
        self.setCentralWidget(self.root)
        self.login = LoginPage(self)
        self.root.addWidget(self.login)
        self.root.setCurrentWidget(self.login)
        self.statusBar().showMessage("Ready")
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedWidth(150)
        self.progress.setFixedHeight(10)
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.loading_label = label("Working…", "muted")
        self.loading_label.hide()
        self.statusBar().addPermanentWidget(self.loading_label)
        self.statusBar().addPermanentWidget(self.progress)

    def submit(self, function, success, error=None, finished=None):
        task = Task(function)
        self.tasks.add(task)
        self.progress.show()
        self.loading_label.show()
        task.signals.result.connect(success)
        task.signals.error.connect(error or self.notify)

        def complete():
            self.tasks.discard(task)
            if not self.tasks:
                self.progress.hide()
                self.loading_label.hide()
            if finished:
                finished()

        task.signals.finished.connect(complete)
        self.pool.start(task)

    def notify(self, message):
        self.statusBar().showMessage(str(message), 10000)

    def save_registry(self):
        REGISTRY_FILE.parent.mkdir(parents=True, exist_ok=True)
        write_json(REGISTRY_FILE, self.registry)
        if getattr(self, "admin", None):
            self.admin.update_preview()

    def open_workspace(self, client, user):
        self.client, self.user = client, user
        self.workspace = QWidget()
        self.workspace.setObjectName("workspace")
        outer = QHBoxLayout(self.workspace)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        sidebar = QFrame()
        self.sidebar = sidebar
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(224)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(16, 21, 16, 16)
        side.setSpacing(8)
        brand_row = QHBoxLayout()
        mark = label("A", "brandMark")
        mark.setFixedSize(41, 41)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand_row.addWidget(mark)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(1)
        brand_text.addWidget(label("ALC Learn", "brand"))
        brand_text.addWidget(label("Worksheet evaluation", "muted"))
        brand_row.addLayout(brand_text, 1)
        side.addLayout(brand_row)
        side.addSpacing(26)
        side.addWidget(label("WORKSPACE", "navLabel"))
        self.nav = {}
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(12, 16, 12, 12)
        body.setSpacing(8)
        self.workspace_header = QWidget()
        top = QHBoxLayout(self.workspace_header)
        top.setContentsMargins(10, 0, 10, 0)
        top.addWidget(label(user["role"].title() + " workspace", "muted"))
        top.addStretch()
        top.addWidget(label("Signed in", "status"))
        body.addWidget(self.workspace_header)
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        self.admin = None
        self.teacher = None
        if user["role"] == "ADMIN":
            self.admin = AdminPage(self)
            self.library = KeyLibrary(self)
            self.management = ManagementPage(self)
            entries = [("Batch dashboard", self.admin, "dashboard"), ("Answer keys", self.library, "book"),
                       ("Classes && teachers", self.management, "users")]
        else:
            self.teacher = TeacherPage(self)
            entries = [("Review queue", self.teacher, "check")]
        for text, page, glyph in entries:
            self.pages.addWidget(page)
            control = button(text)
            control.setObjectName("nav")
            control.setIcon(icon(glyph, "#EBE5FA"))
            control.setIconSize(QSize(19, 19))
            control.setCheckable(True)
            control.clicked.connect(lambda checked=False, p=page: self.show_page(p))
            self.nav[page] = control
            side.addWidget(control)
        side.addStretch()
        profile = QFrame()
        profile.setObjectName("profile")
        profile_box = QVBoxLayout(profile)
        profile_box.setContentsMargins(12, 11, 12, 11)
        profile_box.setSpacing(4)
        profile_box.addWidget(label(user["name"], wrap=True))
        profile_box.addWidget(label(user["role"].title(), "muted"))
        side.addWidget(profile)
        logout = button("Sign out", glyph="logout")
        logout.setObjectName("nav")
        logout.setIcon(icon("logout", "#EBE5FA"))
        logout.clicked.connect(self.logout)
        side.addWidget(logout)
        outer.addWidget(sidebar)
        outer.addWidget(content, 1)
        self.root.addWidget(self.workspace)
        self.root.setCurrentWidget(self.workspace)
        self.show_page(entries[0][1])
        self.notify(f"Signed in as {user['name']}.")

    def show_page(self, page):
        if self.review is not None and page is not self.review:
            if self.review.busy:
                self.notify("Wait for the review request to finish.")
                return
            self.pages.removeWidget(self.review)
            self.review.deleteLater()
            self.review = None
        self.pages.setCurrentWidget(page)
        self.sidebar.show()
        self.workspace_header.show()
        for item, control in self.nav.items():
            control.setChecked(item is page)
        if getattr(self, "library", None) is page:
            self.library.refresh()
        if getattr(self, "management", None) is page:
            self.management.refresh()

    def open_review(self, eid, metadata, admin):
        self.review = ReviewPage(self, eid, metadata, admin)
        self.pages.addWidget(self.review)
        self.pages.setCurrentWidget(self.review)
        self.sidebar.hide()
        self.workspace_header.hide()

    def close_review(self):
        if self.review is not None and self.review.busy:
            self.notify("Wait for the review request to finish.")
            return
        page = self.admin if self.user["role"] == "ADMIN" else self.teacher
        self.show_page(page)
        page.refresh()

    def logout(self):
        if self.admin and self.admin.running:
            self.notify("Pause the active batch before signing out.")
            return
        if self.tasks:
            self.notify("Wait for the current request to finish before signing out.")
            return
        client = self.client
        self.client = None
        self.user = None
        self.review = None
        self.root.setCurrentWidget(self.login)
        self.root.removeWidget(self.workspace)
        self.workspace.deleteLater()
        self.login.error.setText("")

        def close_session():
            try:
                client.request("POST", "/auth/logout")
            finally:
                client.close()

        self.submit(close_session, lambda _: self.notify("Signed out"))

    def closeEvent(self, event):
        if getattr(self, "admin", None) and self.admin.running:
            self.admin.pause_batch()
            self.notify("Pausing safely. Close after active copies have finished.")
            event.ignore()
        elif self.tasks:
            self.notify("Wait for requests to finish before closing.")
            event.ignore()
        else:
            event.accept()


def main():
    if sys.stdout is None or sys.stderr is None:
        log_path = DATA_ROOT / "backend-data" / "desktop.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log = log_path.open("a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log
    qt = QApplication(sys.argv)
    configure_style(qt)
    window = MainWindow()
    window.show()
    sys.exit(qt.exec())


if __name__ == "__main__":
    main()
