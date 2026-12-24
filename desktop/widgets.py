from PyQt6.QtCore import Qt, QDate, QSize, QRectF, QPointF
from pathlib import Path
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QIcon, QImage, QPainter, QPen, QPixmap, QTextCharFormat, QTransform
from PyQt6.QtWidgets import (
    QAbstractItemView, QCalendarWidget, QDateEdit, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)


STYLE = """
QWidget { font-family: 'Segoe UI'; font-size: 13px; color: #25263D; }
QMainWindow, QStackedWidget#root, QWidget#workspace { background: #F5F5FA; }
QWidget#tabContent { background: #FFFFFF; }
QFrame#sidebar { background: #211D35; border: none; }
QFrame#sidebar QLabel { color: #F1EEFA; }
QFrame#sidebar QLabel#muted { color: #BAB5D1; }
QLabel#brand { font-size: 23px; font-weight: 700; color: #FFFFFF; }
QLabel#brandMark { background: #7965E4; color: #FFFFFF; border-radius: 11px; font-size: 22px; font-weight: 800; }
QLabel#title { font-size: 29px; font-weight: 700; color: #211D35; }
QLabel#heading { font-size: 16px; font-weight: 650; color: #29253E; }
QLabel#muted { color: #666379; }
QLabel#navLabel { color: #B5AFCB; font-size: 11px; font-weight: 650; }
QLabel#metric { font-size: 30px; font-weight: 750; color: #2E2852; }
QLabel#metricLabel { color: #514C69; font-weight: 600; }
QLabel#status { color: #23664E; font-weight: 650; }
QLabel#warning { color: #955012; font-weight: 600; }
QLabel#badge { background: #EAE5FC; color: #4734A0; border-radius: 9px; padding: 6px 10px; font-weight: 650; }
QLabel#badge[state="approved"] { background: #E1F3EB; color: #23664E; }
QLabel#badge[state="pending"] { background: #FFF0D7; color: #955012; }
QFrame#card { background: #FFFFFF; border: 1px solid #E4E1EE; border-radius: 15px; }
QFrame#metricCard { background: #F0ECFF; border: 1px solid #DFD6FB; border-radius: 14px; }
QFrame#metricCard[tone="mint"] { background: #E7F5EF; border: 1px solid #D2E8DF; }
QFrame#metricCard[tone="amber"] { background: #FFF3DD; border: 1px solid #F0E1C5; }
QFrame#metricCard[tone="blue"] { background: #EAF0FC; border: 1px solid #D8E3F8; }
QFrame#metricCard[tone="mint"] QLabel#metric { color: #23664E; }
QFrame#metricCard[tone="amber"] QLabel#metric { color: #8A4B10; }
QFrame#metricCard[tone="blue"] QLabel#metric { color: #304F89; }
QFrame#loginBrand { background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #292047,stop:1 #5D46B8); border-radius: 24px; }
QFrame#loginBrand QLabel { color: #FFFFFF; }
QFrame#banner { background: #262138; border: 1px solid #352C4E; border-radius: 15px; }
QFrame#banner QLabel { color: #F8F6FF; }
QFrame#banner QLabel#muted { color: #CFC6E6; }
QFrame#profile { background: #332D48; border-radius: 12px; }
QFrame#line { background: #39334B; border: 0; }
QPushButton { padding: 9px 14px; background: #FFFFFF; border: 1px solid #DAD6E8; border-radius: 9px; font-weight: 600; }
QPushButton:hover { background: #F0ECFF; border-color: #B8AAED; }
QPushButton:pressed { background: #E5DEFA; }
QPushButton:focus { border: 2px solid #725DCF; }
QPushButton:disabled { color: #9692A5; background: #EFEDF4; border: 1px solid #E5E2EC; }
QPushButton#primary { background: #5D46C6; color: #FFFFFF; border: 1px solid #5D46C6; }
QPushButton#primary:hover { background: #4C36AE; border-color: #4C36AE; }
QPushButton#primary:pressed { background: #412B99; }
QPushButton#primary:disabled { background: #D9D3EC; color: #777087; border: 1px solid #D9D3EC; }
QPushButton[tone="success"] { background: #21684E; color: #FFFFFF; border: 1px solid #21684E; }
QPushButton[tone="success"]:hover, QPushButton[tone="success"]:pressed { background: #174D39; }
QPushButton[tone="info"] { background: #EAF1FF; color: #24467C; border: 1px solid #C9D9F5; }
QPushButton[tone="info"]:hover, QPushButton[tone="info"]:pressed { background: #DDE9FC; }
QPushButton[tone="warning"] { background: #FFF1D7; color: #7E4C00; border: 1px solid #ECD5A8; }
QPushButton[tone="warning"]:hover, QPushButton[tone="warning"]:pressed { background: #F8E4BD; }
QPushButton[tone="danger"] { background: #FDECEF; color: #A22239; border: 1px solid #F0C8D0; }
QPushButton[tone="danger"]:hover, QPushButton[tone="danger"]:pressed { background: #F8DCE2; }
QPushButton[tone="success"]:focus, QPushButton[tone="info"]:focus,
QPushButton[tone="warning"]:focus, QPushButton[tone="danger"]:focus { border: 2px solid #725DCF; }
QPushButton[tone="success"]:disabled, QPushButton[tone="info"]:disabled,
QPushButton[tone="warning"]:disabled, QPushButton[tone="danger"]:disabled { color: #777387; background: #EFEDF4; border: 1px solid #E5E2EC; }
QPushButton#nav { background: transparent; color: #E5E0F2; border: 1px solid transparent; border-radius: 9px; text-align: left; padding: 12px 11px; }
QPushButton#nav:hover { background: #373047; }
QPushButton#nav:checked { background: #4F3D88; border: 1px solid #6B59AC; color: white; font-weight: 700; }
QPushButton#nav:focus { border-color: #9683EF; }
QLineEdit, QTextEdit, QComboBox, QDateEdit, QSpinBox, QDoubleSpinBox, QListWidget {
  background: #FFFFFF; border: 1px solid #DAD6E8; border-radius: 9px; padding: 8px; selection-background-color: #6752CA; selection-color: white;
}
QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QTextEdit:focus, QListWidget:focus, QDoubleSpinBox:focus { border: 2px solid #725DCF; }
QComboBox::drop-down, QDateEdit::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 24px; border: none; border-top-right-radius: 8px; border-bottom-right-radius: 8px; }
QComboBox::down-arrow, QDateEdit::down-arrow, QDoubleSpinBox::down-arrow { image: url("@ASSETS@/chevron-down.png"); width: 10px; height: 7px; }
QDateEdit#submissionDate { padding: 8px 36px 8px 11px; font-weight: 650; }
QDateEdit#submissionDate::drop-down { width: 33px; background: #EBE5FA; border-left: 1px solid #DFD6F3; }
QDateEdit#submissionDate::drop-down:hover { background: #DDD2F5; }
QCalendarWidget#submissionCalendar { background: #FFFFFF; }
QCalendarWidget#submissionCalendar QWidget#qt_calendar_navigationbar { background: #EEE8FA; }
QCalendarWidget#submissionCalendar QToolButton { color: #4734A0; background: transparent; border: 1px solid transparent; border-radius: 7px; padding: 5px 8px; margin: 4px 2px; font-weight: 700; }
QCalendarWidget#submissionCalendar QToolButton:hover { background: #E0D5F7; }
QCalendarWidget#submissionCalendar QToolButton:focus { border-color: #725DCF; }
QCalendarWidget#submissionCalendar QSpinBox { padding: 4px 8px; margin: 3px; }
QCalendarWidget#submissionCalendar QAbstractItemView { background: #FFFFFF; color: #25263D; border: none; selection-background-color: #5D46C6; selection-color: #FFFFFF; }
QDoubleSpinBox::up-arrow { image: url("@ASSETS@/chevron-up.png"); width: 10px; height: 7px; }
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 19px; background: #F3F0FA; border: none; }
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover { background: #E3DDF7; }
QComboBox QAbstractItemView { background: #FFFFFF; border: 1px solid #DAD6E8; selection-background-color: #E8E1FD; selection-color: #302457; }
QTableWidget { background: #FFFFFF; alternate-background-color: #FAF9FD; border: 1px solid #E8E5EF; border-radius: 9px; gridline-color: #EDEAF3; selection-background-color: #E9E4FC; selection-color: #302457; }
QTableWidget::item { padding: 6px; border-bottom: 1px solid #F0EDF5; }
QTableWidget::item:selected { background: #E9E4FC; color: #302457; }
QHeaderView::section { background: #F4F2F8; color: #5E5875; padding: 10px 8px; border: 0; border-bottom: 1px solid #E7E3F0; font-weight: 650; }
QTabBar::tab { background: #F6F4FA; padding: 10px 13px; margin-right: 3px; border: 1px solid #E8E5F0; border-radius: 8px; color: #5F5976; }
QTabBar::tab:hover { background: #F0ECFF; }
QTabBar::tab:selected { color: #4F38B0; font-weight: 700; border: 1px solid #CFC3F5; background: #EDE8FF; }
QTabWidget::pane { border: 1px solid #E6E2F0; border-radius: 10px; background: #FFFFFF; top: 3px; }
QScrollArea { background: transparent; border: 0; }
QScrollBar:vertical { background: #F5F3F8; width: 11px; border: none; margin: 2px; }
QScrollBar::handle:vertical { background: #C9C3DB; border-radius: 4px; min-height: 28px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QSplitter::handle { background: #E8E4F1; width: 6px; border-radius: 3px; }
QProgressBar { border: 0; background: #E8E3F5; border-radius: 5px; text-align: center; min-height: 10px; color: #342D50; }
QProgressBar::chunk { background: #6D56D5; border-radius: 5px; }
QStatusBar { background: #FFFFFF; border-top: 1px solid #E5E1ED; color: #59536F; }
QStatusBar::item { border: none; }
QCheckBox { spacing: 8px; }
QListWidget::item { padding: 9px; }
QToolTip { background: #29243D; color: #FFFFFF; border: 0; padding: 6px; }
"""


def configure_style(app):
    # Windows offscreen rendering may not discover system fonts automatically.
    for filename in ("segoeui.ttf", "segoeuib.ttf", "segoeuisl.ttf"):
        font = Path("C:/Windows/Fonts") / filename
        if font.is_file():
            QFontDatabase.addApplicationFont(str(font))
    app.setFont(QFont("Segoe UI", 10))
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE.replace("@ASSETS@", (Path(__file__).parent / "assets").as_posix()))


def label(text, name=None, wrap=False):
    result = QLabel(text)
    if name:
        result.setObjectName(name)
    result.setWordWrap(wrap)
    result.setTextFormat(Qt.TextFormat.PlainText)
    return result


def icon(name, color="#6652C0"):
    """Small, consistent line icons rendered natively at high resolution."""
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(2, 2)
    painter.setPen(QPen(QColor(color), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    def line(x1, y1, x2, y2):
        painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    def rect(x, y, w, h, radius=2):
        painter.drawRoundedRect(QRectF(x, y, w, h), radius, radius)
    if name == "dashboard":
        for x in (3, 13):
            for y in (3, 13):
                rect(x, y, 8, 8)
    elif name == "book":
        rect(4, 3, 16, 18); line(8, 3, 8, 21); line(11, 8, 17, 8); line(11, 12, 17, 12)
    elif name == "users":
        painter.drawEllipse(QRectF(9, 3, 6, 6)); painter.drawArc(QRectF(5, 11, 14, 12), 0, 180 * 16)
        painter.drawArc(QRectF(1, 4, 5, 6), 65 * 16, 220 * 16); painter.drawArc(QRectF(0, 12, 8, 10), 65 * 16, 115 * 16)
    elif name == "check":
        painter.drawEllipse(QRectF(3, 3, 18, 18)); line(7, 12, 10, 15); line(10, 15, 17, 8)
    elif name == "refresh":
        painter.drawArc(QRectF(4, 4, 16, 16), 45 * 16, 290 * 16); line(18, 4, 21, 9); line(21, 9, 15, 9)
    elif name == "play":
        line(8, 4, 19, 12); line(19, 12, 8, 20); line(8, 20, 8, 4)
    elif name == "qr":
        for x, y in ((3, 3), (15, 3), (3, 15)):
            rect(x, y, 6, 6, 0.7)
        line(14, 14, 21, 14); line(14, 14, 14, 21); line(18, 18, 21, 18); line(21, 18, 21, 21)
    elif name == "logout":
        rect(3, 4, 11, 16); line(10, 12, 21, 12); line(21, 12, 17, 8); line(21, 12, 17, 16)
    elif name == "clock":
        painter.drawEllipse(QRectF(3, 3, 18, 18)); line(12, 7, 12, 12); line(12, 12, 16, 14)
    elif name == "flag":
        line(5, 21, 5, 3); line(5, 3, 19, 3); line(19, 3, 16, 8); line(16, 8, 19, 13); line(19, 13, 5, 13)
    else:
        rect(5, 3, 14, 18); line(8, 9, 16, 9); line(8, 13, 16, 13); line(8, 17, 13, 17)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


def worksheet_art():
    """Compact illustration for the welcome panel, matching the application palette."""
    visual = QLabel()
    canvas = QPixmap(420, 232)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 255, 255, 22))
    painter.drawEllipse(QRectF(78, 6, 265, 214))
    painter.setBrush(QColor(211, 194, 255, 180))
    painter.save()
    painter.translate(198, 111)
    painter.rotate(-12)
    painter.drawRoundedRect(QRectF(-70, -88, 145, 177), 13, 13)
    painter.restore()
    painter.save()
    painter.translate(211, 111)
    painter.rotate(8)
    painter.setBrush(QColor("#FDFBFF"))
    painter.drawRoundedRect(QRectF(-68, -87, 145, 180), 13, 13)
    painter.setBrush(QColor("#7059D4"))
    painter.drawRoundedRect(QRectF(-49, -66, 76, 9), 4, 4)
    painter.setBrush(QColor("#DCD5F4"))
    for y in (-44, -19, 6, 31):
        painter.drawRoundedRect(QRectF(-34, y, 82, 6), 3, 3)
        painter.setBrush(QColor("#B6A8E6"))
        painter.drawRoundedRect(QRectF(-51, y - 3, 11, 11), 3, 3)
        painter.setBrush(QColor("#DCD5F4"))
    painter.restore()
    painter.setBrush(QColor("#D7F5E7"))
    painter.drawEllipse(QRectF(272, 116, 68, 68))
    painter.setPen(QPen(QColor("#23664E"), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(QPointF(291, 150), QPointF(302, 161))
    painter.drawLine(QPointF(302, 161), QPointF(321, 139))
    painter.end()
    visual.setPixmap(canvas.scaled(315, 174, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
    visual.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return visual


def button(text, primary=False, glyph=None, *, tone=None):
    result = QPushButton(text)
    result.setCursor(Qt.CursorShape.PointingHandCursor)
    if tone:
        result.setProperty("tone", tone)
    elif primary:
        result.setObjectName("primary")
    if glyph:
        color = {"success": "#FFFFFF", "info": "#24467C", "warning": "#7E4C00", "danger": "#A22239"}
        result.setIcon(icon(glyph, color.get(tone, "#FFFFFF" if primary else "#6652C0")))
        result.setIconSize(QSize(18, 18))
    return result


def submission_date_picker():
    picker = QDateEdit(QDate.currentDate())
    picker.setObjectName("submissionDate")
    picker.setAccessibleName("Submission date")
    picker.setCalendarPopup(True)
    picker.setKeyboardTracking(False)
    picker.setDisplayFormat("ddd, dd MMM yyyy")
    picker.setMinimumWidth(188)
    calendar = picker.calendarWidget()
    calendar.setObjectName("submissionCalendar")
    calendar.setMinimumSize(342, 260)
    calendar.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
    header = QTextCharFormat()
    header.setBackground(QColor("#F6F3FC"))
    header.setForeground(QColor("#59536F"))
    header.setFontWeight(QFont.Weight.DemiBold.value)
    calendar.setHeaderTextFormat(header)
    weekend = QTextCharFormat()
    weekend.setForeground(QColor("#66528A"))
    calendar.setWeekdayTextFormat(Qt.DayOfWeek.Saturday, weekend)
    calendar.setWeekdayTextFormat(Qt.DayOfWeek.Sunday, weekend)
    highlight_submission_dates(picker, [])
    return picker


def highlight_submission_dates(picker, pending_dates):
    calendar = picker.calendarWidget()
    calendar.setDateTextFormat(QDate(), QTextCharFormat())
    today = QDate.currentDate()
    today_format = QTextCharFormat()
    today_format.setFontWeight(QFont.Weight.Bold.value)
    today_format.setFontUnderline(True)
    today_format.setForeground(QColor("#5D46C6"))
    calendar.setDateTextFormat(today, today_format)
    pending_format = QTextCharFormat()
    pending_format.setBackground(QColor("#E1F3EB"))
    pending_format.setForeground(QColor("#235C47"))
    pending_format.setFontWeight(QFont.Weight.DemiBold.value)
    for date in pending_dates:
        if date.isValid():
            pending_format.setFontUnderline(date == today)
            calendar.setDateTextFormat(date, pending_format)


def card(title=None):
    result = QFrame()
    result.setObjectName("card")
    layout = QVBoxLayout(result)
    layout.setContentsMargins(17, 15, 17, 15)
    layout.setSpacing(10)
    if title:
        layout.addWidget(label(title, "heading"))
    return result, layout


def metric(title, tone="lavender", glyph="document"):
    result, layout = card()
    result.setObjectName("metricCard")
    result.setProperty("tone", tone)
    head = QHBoxLayout()
    head.addWidget(label(title, "metricLabel", True), 1)
    badge = QLabel()
    badge.setPixmap(icon(glyph, {"mint": "#23664E", "amber": "#955012", "blue": "#304F89"}.get(tone, "#6652C0")).pixmap(24, 24))
    head.addWidget(badge)
    layout.addLayout(head)
    value = label("—", "metric")
    layout.addWidget(value)
    return result, value


def table(headers):
    result = QTableWidget(0, len(headers))
    result.setHorizontalHeaderLabels(headers)
    result.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    result.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    result.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    result.setAlternatingRowColors(True)
    result.verticalHeader().setVisible(False)
    result.verticalHeader().setDefaultSectionSize(42)
    result.setShowGrid(False)
    result.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return result


def rows(widget, values):
    previous = selected(widget)
    was_blocked = widget.blockSignals(True)
    widget.setRowCount(len(values))
    for index, (key, cells) in enumerate(values):
        for column, value in enumerate(cells):
            item = QTableWidgetItem(str(value) if value is not None else "—")
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip(item.text())
            status = item.text().strip().lower()
            if status in ("approved", "evaluated", "evaluated on retry", "ready", "clear", "completed", "published"):
                item.setForeground(QColor("#23664E"))
            elif status in ("pending review", "pending", "flagged", "review", "queued", "requeued", "retry queued", "running", "claimed / grading"):
                item.setForeground(QColor("#955012"))
            elif status in ("failed", "missing", "missing pdf"):
                item.setForeground(QColor("#A03838"))
            widget.setItem(index, column, item)
        if key == previous:
            widget.selectRow(index)
    widget.blockSignals(was_blocked)


def selected(widget):
    row = widget.currentRow()
    item = widget.item(row, 0) if row >= 0 else None
    return item.data(Qt.ItemDataRole.UserRole) if item else None


class ImageViewer(QWidget):
    def __init__(self):
        super().__init__()
        self.images = []
        self.index = 0
        self.rotation = 0
        self.zoom = 1.0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        controls = QHBoxLayout()
        self.previous = button("‹")
        self.next = button("›")
        self.rotate = button("Rotate")
        self.minus = button("−")
        self.plus = button("+")
        self.page = label("No pages", "muted")
        for widget in (self.previous, self.page, self.next, self.rotate, self.minus, self.plus):
            controls.addWidget(widget)
        controls.addStretch()
        layout.addLayout(controls)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.image = QLabel("Select an evaluation to load the original worksheet")
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setStyleSheet("background: #F0EDF6; color: #666379; border: 1px solid #E2DEEB; border-radius: 10px;")
        self.scroll.setWidget(self.image)
        layout.addWidget(self.scroll, 1)
        self.previous.clicked.connect(lambda: self.go(-1))
        self.next.clicked.connect(lambda: self.go(1))
        self.rotate.clicked.connect(self.rotate_image)
        self.minus.clicked.connect(lambda: self.adjust_zoom(0.8))
        self.plus.clicked.connect(lambda: self.adjust_zoom(1.25))
        self.render()

    def set_images(self, images):
        self.images = [QImage.fromData(image) for image in images]
        self.index, self.rotation, self.zoom = 0, 0, 1.0
        self.render()

    def go(self, delta):
        self.index = max(0, min(len(self.images) - 1, self.index + delta))
        self.rotation, self.zoom = 0, 1.0
        self.render()

    def rotate_image(self):
        self.rotation = (self.rotation + 90) % 360
        self.render()

    def adjust_zoom(self, factor):
        self.zoom = max(0.5, min(3, self.zoom * factor))
        self.render()

    def render(self):
        present = bool(self.images)
        self.previous.setEnabled(present and self.index > 0)
        self.next.setEnabled(present and self.index + 1 < len(self.images))
        for item in (self.rotate, self.minus, self.plus):
            item.setEnabled(present)
        self.page.setText(f"Page {self.index + 1} of {len(self.images)}" if present else "No pages")
        if not present:
            self.image.clear()
            self.image.setText("Original worksheet pages will appear here.")
            self.image.setMinimumSize(0, 0)
            return
        pix = QPixmap.fromImage(self.images[self.index])
        if pix.isNull():
            self.image.setText("Unable to display this page")
            return
        pix = pix.transformed(QTransform().rotate(self.rotation))
        width = max(180, self.scroll.viewport().width() - 16)
        scaled = pix.scaledToWidth(int(width * self.zoom), Qt.TransformationMode.SmoothTransformation)
        self.image.setPixmap(scaled)
        self.image.setMinimumSize(scaled.width(), scaled.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.images:
            self.render()
