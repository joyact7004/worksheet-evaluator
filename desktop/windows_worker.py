"""Entry point for the packaged grading process and its Qt PDF renderer."""

import math
import os
from pathlib import Path
import sys

from grade_worksheet import main as grade


def render_pdf(pdf, output):
    from PyQt6.QtCore import QSize, Qt
    from PyQt6.QtGui import QGuiApplication, QImage, QPainter
    from PyQt6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QGuiApplication([])
    document = QPdfDocument(None)
    error = document.load(str(pdf))
    if error != QPdfDocument.Error.None_ or document.pageCount() < 1:
        raise RuntimeError(f"Could not open answer-key PDF: {error.name}")
    output.mkdir(parents=True, exist_ok=True)
    options = QPdfDocumentRenderOptions()
    options.setRenderFlags(QPdfDocumentRenderOptions.RenderFlag.Annotations)
    for page in range(document.pageCount()):
        points = document.pagePointSize(page)
        size = QSize(math.ceil(points.width() * 150 / 72), math.ceil(points.height() * 150 / 72))
        rendered = document.render(page, size, options)
        if rendered.isNull():
            raise RuntimeError(f"Could not render answer-key page {page + 1}.")
        image = QImage(rendered.size(), QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        painter.drawImage(0, 0, rendered)
        painter.end()
        if not image.save(str(output / f"key-{page + 1}.png")):
            raise RuntimeError(f"Could not save answer-key page {page + 1}.")
    document.close()
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--render-pdf"]:
        if len(sys.argv) != 4:
            sys.exit("Usage: ALC Grade Worker.exe --render-pdf INPUT.pdf OUTPUT_DIRECTORY")
        try:
            sys.exit(render_pdf(Path(sys.argv[2]), Path(sys.argv[3])))
        except (RuntimeError, OSError) as error:
            sys.exit(str(error))
    grade()
