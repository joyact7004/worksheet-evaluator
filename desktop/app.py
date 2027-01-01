"""ALC admin desktop application."""

import json
from pathlib import Path
import sys
from uuid import uuid4

from PyQt6.QtCore import QDate, QObject, QRunnable, QSize, QThreadPool, QTimer, Qt, QUrl, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMainWindow, QSplitter, QStackedWidget, QTabWidget, QVBoxLayout, QWidget, QDialog, QProgressBar,
)
from PyQt6.QtGui import QColor, QPixmap, QDesktopServices
from io import BytesIO
from urllib.parse import urlencode

from api_batch_runner import ApiError, BackendClient, run_api_batch, write_json, discover_keys, KEY_FOLDER
from app_paths import DATA_ROOT
from batch_telemetry import BatchTelemetry, STEP_LABELS, TRACE_FILE
from .widgets import (
    button, card, configure_style, highlight_submission_dates, icon, label, metric, rows,
    selected, submission_date_picker, table, worksheet_art,
)
from .management import ManagementPage
from .batch_steps import BatchModelDialog, BatchStepsDialog, duration, tokens, tracked_time
from .identity import SubmissionIdentityDialog
from .worksheet import WorksheetPage
from evaluation_log import LOG_PATH as EVALUATION_LOG_PATH, record_evaluation_event


REGISTRY_FILE = DATA_ROOT / "backend-data" / "desktop-key-registry.json"
BACKEND_URL = "https://worksheet-evaluator-1.onrender.com/"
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
        sub = label("Run worksheet batches and manage your center.", wrap=True)
        sub.setStyleSheet("font-size: 16px; color: #E1D9FA;")
        left.addWidget(sub)
        left.addWidget(worksheet_art())
        left.addStretch()
        outer.addWidget(brand, 5)
        form_wrap = QWidget()
        form_layout = QVBoxLayout(form_wrap)
        form_layout.setContentsMargins(24, 0, 24, 0)
        form_layout.addStretch()
        form, layout = card()
        layout.setContentsMargins(31, 30, 31, 30)
        layout.setSpacing(12)
        layout.addWidget(label("Welcome back", "title"))
        layout.addWidget(label("Sign in with your admin account.", "muted", True))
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
        form_layout.addWidget(form)
        form_layout.addStretch()
        outer.addWidget(form_wrap, 5)

    def sign_in(self):
        if not self.signin.isEnabled():
            return
        if not self.email.text().strip() or not self.password.text():
            self.error.setText("Enter your email and password.")
            return
        self.signin.setEnabled(False)
        self.signin.setText("Signing in…")
        self.error.setText("Connecting to backend…")
        email, password = self.email.text().strip(), self.password.text()

        def authenticate():
            client = BackendClient(BACKEND_URL, email, password)
            try:
                user = client.request("GET", "/auth/me")
                if user["role"] != "ADMIN":
                    try:
                        client.request("POST", "/auth/logout")
                    except ApiError:
                        pass
                    raise PermissionError("Use an admin account to sign in to the desktop app.")
                return client, user
            except Exception:
                client.close()
                raise

        def ready(result):
            self.password.clear()
            client, user = result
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
        self.uploads.doubleClicked.connect(self.open_uploaded_worksheet)
        upload_layout.addWidget(self.uploads, 1)
        upload_actions = QHBoxLayout()
        self.edit_upload = button("Edit student details", tone="info")
        self.edit_upload.setEnabled(False)
        self.edit_upload.clicked.connect(self.edit_uploaded_identity)
        upload_actions.addWidget(self.edit_upload)
        self.open_upload = button("Open worksheet", glyph="document", tone="info")
        self.open_upload.setEnabled(False)
        self.open_upload.clicked.connect(self.open_uploaded_worksheet)
        upload_actions.addWidget(self.open_upload)
        self.uploads.itemSelectionChanged.connect(self.update_upload_selection)
        upload_layout.addLayout(upload_actions)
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
        self.benchmark_report = button("Benchmark report", glyph="document", tone="info")
        self.benchmark_report.setEnabled(False)
        self.benchmark_report.clicked.connect(self.open_benchmark_report)
        telemetry_bar.addWidget(self.benchmark_report)
        self.web_benchmark = button("Web Lab benchmark", glyph="document", tone="info")
        self.web_benchmark.setEnabled(False)
        self.web_benchmark.clicked.connect(self.open_web_benchmark)
        telemetry_bar.addWidget(self.web_benchmark)
        bx.addLayout(telemetry_bar)
        self.items = table(["Student / Class", "Worksheet", "Progress", "Score", "Tokens"])
        self.items.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.items.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.items.doubleClicked.connect(self.open_batch_worksheet)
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
        self.open_batch_item = button("Open selected worksheet", tone="info")
        self.open_batch_item.setEnabled(False)
        self.open_batch_item.clicked.connect(self.open_batch_worksheet)
        item_actions.addWidget(self.open_batch_item)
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
        center_id = (self.app.user or {}).get("center_id")
        if not center_id:
            self.app.notify("Your session is missing a center. Sign in again to get the upload link.")
            return
        address = f"{BACKEND_URL.rstrip('/')}/upload?{urlencode({'center': center_id})}"
        dialog = QDialog(self)
        dialog.setWindowTitle("Student upload QR")
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("Scan to upload a worksheet", "heading"))
        try:
            import qrcode

            with BytesIO() as data:
                qrcode.make(address).save(data, format="PNG")
                pixmap = QPixmap()
                if not pixmap.loadFromData(data.getvalue()):
                    raise ValueError("Could not decode the QR image.")
            picture = QLabel()
            picture.setPixmap(pixmap.scaled(300, 300, Qt.AspectRatioMode.KeepAspectRatio))
            layout.addWidget(picture, alignment=Qt.AlignmentFlag.AlignCenter)
        except Exception as error:
            record_evaluation_event("upload_qr_failed", detail=error)
            layout.addWidget(label("The QR image could not be displayed. Copy the upload link below.", "warning", True))
        link = label(address, "muted", True)
        link.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(link)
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
                 if w["worksheet_id"].startswith("school-") or
                 (w["worksheet_id"] in keys and Path(keys[w["worksheet_id"]]).is_file())}
        self.pending.setText(str(data.get("pending_count", 0)))
        self.unique.setText(str(data.get("unique_worksheets", 0)))
        self.available.setText(f"{len(ready)}/{data['unique_worksheets']}" if data.get("unique_worksheets") else "—")
        rows(self.preview, [(w["worksheet_id"], [w["worksheet_title"], w["pending_count"],
                                                "Published test key" if w["worksheet_id"].startswith("school-") else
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
        self.benchmark_report.setEnabled((job_dir / "report.html").is_file())
        self.web_benchmark.setEnabled(not self.running and (job_dir / "batch.sqlite3").is_file())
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

    def open_web_benchmark(self):
        from .lab_benchmark import benchmark_actions
        if self.current_batch_id:
            benchmark_actions(self, BATCH_OUTPUT / self.current_batch_id)

    def open_benchmark_report(self):
        if self.current_batch_id:
            path = BATCH_OUTPUT / self.current_batch_id / "report.html"
            if path.is_file():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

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
        self.open_batch_item.setEnabled(bool(item))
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
        self.open_upload.setEnabled(bool(item))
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

    def open_batch_worksheet(self):
        item = self.batch_items.get(selected(self.items))
        if item:
            self.app.open_worksheet(item)

    def open_uploaded_worksheet(self):
        item = self.upload_items.get(selected(self.uploads))
        if item:
            self.app.open_worksheet(item)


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
        self.admin = None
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
        top.addWidget(label("Admin workspace", "muted"))
        top.addStretch()
        top.addWidget(label("Signed in", "status"))
        body.addWidget(self.workspace_header)
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        self.admin = AdminPage(self)
        self.library = KeyLibrary(self)
        self.management = ManagementPage(self)
        entries = [("Batch dashboard", self.admin, "dashboard"), ("Answer keys", self.library, "book"),
                   ("Classes && teachers", self.management, "users")]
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
        profile_box.addWidget(label("Admin", "muted"))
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

    def open_worksheet(self, item):
        if self.review is not None:
            return
        self.review = WorksheetPage(self, item)
        self.pages.addWidget(self.review)
        self.pages.setCurrentWidget(self.review)
        self.sidebar.hide()
        self.workspace_header.hide()
        self.review.load()

    def close_review(self):
        if self.review is not None and self.review.busy:
            self.notify("Wait for the review request to finish.")
            return
        self.show_page(self.admin)
        self.admin.refresh()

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
        self.admin = None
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
