"""Desktop actions for the cross-model web report."""

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QInputDialog

from desktop_benchmark import completed_copies, export_completed, fresh_rubrics
from .batch_steps import model_choices


def benchmark_actions(page, directory):
    try:
        copies = completed_copies(directory.resolve())
    except Exception as exc:
        page.app.notify(str(exc))
        return
    options = ["Export saved transcription and grading", "Benchmark fresh rubrics"]
    action, ok = QInputDialog.getItem(page, "Web Lab benchmark", "Choose an operation", options, 0, False)
    if not ok:
        return
    if action == options[0]:
        work = lambda: export_completed(directory)
    else:
        count = len({r["key_hash"] for r in copies})
        choices = list(dict.fromkeys(["gpt-6.2-astra", *model_choices()]))
        model, ok = QInputDialog.getItem(page, "Generate fresh rubrics",
            f"Run Codex on {count} distinct answer keys. Choose a model", choices, 0, True)
        if not ok or not model.strip():
            return
        work = lambda: fresh_rubrics(directory, model.strip(), 300)
    def ready(path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
        page.app.notify("Benchmark saved. In the matching web Lab batch, choose Import desktop benchmark and select lab-benchmark.json.")
    page.app.submit(work, ready)
