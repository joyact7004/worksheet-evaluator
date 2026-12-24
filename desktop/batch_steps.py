"""Model selection and live step details for the admin dashboard."""

import json
import os
from pathlib import Path
import re
import time

from PyQt6.QtCore import QSize, QTimer
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QHeaderView, QLineEdit, QTabWidget,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from batch_telemetry import BatchTelemetry, STEP_LABELS, TRACE_FILE
from .widgets import button, icon, label


MODEL_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,159}")
STAGES = ("download", "heading", "key", "transcript", "grade", "sync")
STATES = {
    "done": ("Done", "#21684E", "#E8F6EE"),
    "reused": ("Reused", "#21684E", "#E8F6EE"),
    "running": ("Running", "#24467C", "#EAF1FF"),
    "failed": ("Failed", "#A22239", "#FDECEF"),
    "interrupted": ("Interrupted", "#955012", "#FFF1D7"),
    "waiting": ("Waiting", "#666379", "#FFFFFF"),
    "skipped": ("Skipped", "#666379", "#FFFFFF"),
}


def model_choices():
    cache = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "models_cache.json"
    try:
        models = json.loads(cache.read_text(encoding="utf-8")).get("models", [])
    except (OSError, ValueError, AttributeError):
        return []
    if not isinstance(models, list):
        return []
    return list(dict.fromkeys(model["slug"] for model in models
                              if isinstance(model, dict) and model.get("visibility") == "list"
                              and isinstance(model.get("slug"), str) and MODEL_ID.fullmatch(model["slug"])))


class BatchModelDialog(QDialog):
    def __init__(self, parent, submission_date):
        super().__init__(parent)
        self.setWindowTitle("Choose Codex model")
        self.setMinimumWidth(425)
        self.model = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.addWidget(label("Choose Codex model", "heading"))
        layout.addWidget(label(f"Evaluate submissions for {submission_date}. The selection applies to all model calls started by this batch.", "muted", True))
        self.choices = QComboBox()
        self.choices.addItem("Codex default", "")
        for model in model_choices():
            self.choices.addItem(model, model)
        self.choices.addItem("Enter a model ID…", None)
        layout.addWidget(self.choices)
        self.custom = QLineEdit()
        self.custom.setPlaceholderText("Model ID available to your Codex account")
        self.custom.hide()
        layout.addWidget(self.custom)
        self.warning = label("", "warning", True)
        self.warning.hide()
        layout.addWidget(self.warning)
        controls = QHBoxLayout()
        controls.addStretch()
        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        start = button("Run batch", True, "play")
        start.setDefault(True)
        start.clicked.connect(self.confirm)
        controls.addWidget(cancel)
        controls.addWidget(start)
        layout.addLayout(controls)
        self.choices.currentIndexChanged.connect(self.choice_changed)

    def choice_changed(self):
        self.warning.hide()
        custom = self.choices.currentData() is None
        self.custom.setVisible(custom)
        if custom:
            self.custom.setFocus()

    def confirm(self):
        model = self.choices.currentData()
        if model is None:
            model = self.custom.text().strip()
            if not MODEL_ID.fullmatch(model):
                self.warning.setText("Enter a valid Codex model ID.")
                self.warning.show()
                return
        self.model = model or None
        self.accept()


def elapsed(step):
    if step["state"] == "running":
        return max(0, time.time() - step["started"])
    return step["elapsed"]


def duration(seconds):
    if seconds is None:
        return "—"
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m {seconds:02d}s" if hours else f"{minutes}m {seconds:02d}s"


def tokens(steps, empty="—"):
    counted = [row for row in steps if row["input_tokens"] is not None]
    if not counted:
        return empty
    total = sum(row["input_tokens"] + row["output_tokens"] for row in counted)
    partial = any((row["model_called"] and row["input_tokens"] is None) or row["state"] == "interrupted"
                  for row in steps)
    return f"{'≥ ' if partial else ''}{total:,}"


def tracked_time(steps):
    times = [seconds for step in steps if (seconds := elapsed(step)) is not None]
    return sum(times) if times else None


def wall_time(steps, active):
    if not steps:
        return None
    start = min(row["started"] for row in steps)
    finish = time.time() if active else max(row["started"] + (elapsed(row) or 0) for row in steps)
    return max(0, finish - start)


class BatchStepsDialog(QDialog):
    def __init__(self, parent, job_dir, get_item, is_running):
        super().__init__(parent)
        self.setWindowTitle("Batch run details")
        self.resize(750, 535)
        self.trace = BatchTelemetry(job_dir / TRACE_FILE)
        self.get_item = get_item
        self.is_running = is_running
        self.rows = {}
        self.status_icons = {state: icon(glyph, STATES[state][1]) for state, glyph in
                             (("done", "check"), ("reused", "check"), ("running", "clock"),
                              ("failed", "flag"))}
        self.empty_icon = QIcon()
        layout = QVBoxLayout(self)
        self.heading = label("Worksheet steps", "heading", True)
        self.summary = label("", "muted", True)
        layout.addWidget(self.heading)
        layout.addWidget(self.summary)
        tabs = QTabWidget()
        self.worksheet = self.make_tree()
        self.shared = self.make_tree()
        tabs.addTab(self.worksheet, "Worksheet steps")
        tabs.addTab(self.shared, "Shared answer keys")
        layout.addWidget(tabs, 1)
        self.note = label("", "muted", True)
        layout.addWidget(self.note)
        close = button("Close")
        close.clicked.connect(self.accept)
        layout.addWidget(close)
        self.groups = {stage: QTreeWidgetItem(self.worksheet) for stage in STAGES}
        if self.get_item() is None:
            tabs.setCurrentWidget(self.shared)
        self.refresh()
        timer = QTimer(self)
        timer.setInterval(1000)
        timer.timeout.connect(self.refresh)
        timer.start()

    def make_tree(self):
        view = QTreeWidget()
        view.setHeaderLabels(["Step", "Status", "Elapsed", "Tokens"])
        view.setUniformRowHeights(True)
        view.setIconSize(QSize(16, 16))
        view.setStyleSheet("QTreeWidget { background: white; border: 1px solid #E8E5EF; }"
                           "QTreeWidget::item { padding: 5px 3px; }")
        view.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 4):
            view.header().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        return view

    def paint_row(self, node, title, state, elapsed_text, token_text):
        status, ink, background = STATES[state]
        for column, text in enumerate((title, status, elapsed_text, token_text)):
            node.setText(column, text)
            node.setForeground(column, QColor(ink))
            node.setBackground(column, QColor(background))
        node.setIcon(1, self.status_icons.get(state, self.empty_icon))

    def paint_step(self, parent, scope, row):
        key = (scope, row["id"])
        title = row["detail"] or STEP_LABELS[row["stage"]]
        empty = {"reused": "0", "interrupted": "Unavailable"}.get(row["state"], "—")
        token_text = tokens([row], "Unavailable" if row["model_called"] else empty)
        if key not in self.rows:
            self.rows[key] = QTreeWidgetItem(parent)
        node = self.rows[key]
        state = row["state"] if self.is_running() or row["state"] != "running" else "interrupted"
        elapsed_text = duration(elapsed(row)) if state != "interrupted" else "—"
        self.paint_row(node, title, state, elapsed_text, token_text)
        if row["input_tokens"] is not None:
            node.setToolTip(3, f"Input {row['input_tokens']:,} · Cached input {row['cached_input_tokens']:,} "
                               f"(included in input) · Output {row['output_tokens']:,}")

    def refresh(self):
        model, rows = self.trace.snapshot()
        item = self.get_item()
        if not self.is_running():
            rows = [{**row, "state": "interrupted"} if row["state"] == "running" else row for row in rows]
        own = [row for row in rows if item and row["submission_id"] == item["submission_id"]]
        shared = [row for row in rows if row["stage"] == "key"]
        key_rows = [row for row in shared if item and row["worksheet_id"] == item["worksheet_id"]]
        self.heading.setText(item["worksheet_title"] if item else "Batch run details")
        model_label = model or "Codex default"
        if item:
            active = self.is_running() and item["state"] == "QUEUED"
            self.summary.setText(f"{model_label}  ·  Worksheet tokens {tokens(own)}\n"
                                 f"{duration(wall_time(own, active))} elapsed  ·  "
                                 f"{duration(tracked_time(own))} in worksheet steps")
        else:
            self.summary.setText(f"{model_label}  ·  Batch tokens {tokens(rows)}  ·  "
                                 f"Batch elapsed {duration(tracked_time(row for row in rows if row['stage'] == 'run'))}")
        for stage, parent in self.groups.items():
            phase = key_rows if stage == "key" else [row for row in own if row["stage"] == stage]
            tail = phase[-1] if phase else None
            state = tail["state"] if tail else "waiting"
            if not phase and own and item["state"] == "EVALUATED":
                state = "skipped"
            token_count = tokens(phase, "0" if state == "reused" else "—")
            if stage == "key" and token_count != "—":
                token_count += " shared"
            self.paint_row(parent, STEP_LABELS[stage], state, duration(tracked_time(phase)), token_count)
            for row in phase:
                self.paint_step(parent, "worksheet", row)
        for row in shared:
            self.paint_step(self.shared, "shared", row)
        if rows:
            self.note.setText(f"Shared answer-key tokens for the whole batch: {tokens(shared, '0 recorded')}. "
                              "Worksheet totals include recorded retries. Hover over a step’s token count for the breakdown.")
        else:
            self.note.setText("Step timing and usage will appear as work starts on this PC." if self.is_running() else
                              "Detailed tracking is available for new runs on this PC.")
