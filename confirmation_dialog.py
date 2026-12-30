"""Modal confirmations positioned beside the initiating desktop control."""
from PySide6.QtCore import QLine, QPoint, QRect, Qt
from PySide6.QtGui import QPainter, QPen, QTextOption
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QTextBrowser,
    QVBoxLayout, QWidget,
)


def connector_line(focus, card):
    """Connect facing edges, keeping the line out of both rectangles."""
    if focus.isEmpty() or focus.intersects(card):
        return QLine()
    if focus.right() < card.left() or card.right() < focus.left():
        start = focus.right() if focus.right() < card.left() else focus.left()
        end = card.left() if focus.right() < card.left() else card.right()
        y = focus.center().y()
        return QLine(start, y, end, max(card.top() + 10, min(y, card.bottom() - 10)))
    start = focus.bottom() if focus.bottom() < card.top() else focus.top()
    end = card.top() if focus.bottom() < card.top() else card.bottom()
    x = focus.center().x()
    return QLine(x, start, max(card.left() + 10, min(x, card.right() - 10)), end)


class ConfirmationBackdrop(QWidget):
    def __init__(self, window, focus, card, source):
        super().__init__(window)
        self.setGeometry(window.rect())
        self.focus = focus
        self.connector = connector_line(source, card)
        # Capture before showing the backdrop. Smooth down/up sampling keeps
        # the cost independent of the number of controls on the page.
        self.original = window.grab()
        self.blur = self.original.scaled(max(1, self.width() // 9), max(1, self.height() // 9),
                                         Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(self.rect(), self.blur)
        palette = self.palette()
        shade = palette.window().color().darker(180)
        shade.setAlpha(105)
        painter.fillRect(self.rect(), shade)
        if not self.focus.isEmpty():
            painter.setClipRect(self.focus)
            painter.drawPixmap(0, 0, self.original)
            painter.setClipping(False)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(palette.highlight(), 2))
            painter.drawRoundedRect(self.focus, 5, 5)
            if not self.connector.isNull():
                painter.setPen(QPen(palette.window(), 4))
                painter.drawLine(self.connector)
                painter.setPen(QPen(palette.highlight(), 2))
                painter.drawLine(self.connector)
                painter.setBrush(palette.highlightedText())
                painter.drawEllipse(self.connector.p1(), 4, 4)
        painter.end()


def card_position(area, focus, size, source):
    card = QRect(QPoint(), size)
    if focus.isEmpty():
        # The native title-bar close button lies outside the client area.
        card.moveTopRight(area.topRight())
        return card.topLeft()
    card.moveCenter(source.center())
    card.moveLeft(max(area.left(), min(card.left(), area.right() - card.width() + 1)))
    card.moveTop(max(area.top(), min(card.top(), area.bottom() - card.height() + 1)))
    for gap in (52, 24, 8):
        right = (QRect.moveLeft, focus.right() + gap)
        left = (QRect.moveRight, focus.left() - gap)
        vertical = ((QRect.moveTop, focus.bottom() + gap), (QRect.moveBottom, focus.top() - gap))
        # Route away from the tab title when the close button is near a window edge.
        if source == focus:
            positions = (right, left, *vertical)
        elif source.center().x() >= focus.center().x():
            positions = (right, *vertical, left)
        else:
            positions = (left, *vertical, right)
        for move, value in positions:
            candidate = QRect(card)
            move(candidate, value)
            if area.contains(candidate):
                return candidate.topLeft()
    return card.topLeft()


class ConfirmationCard(QDialog):
    def __init__(self, window, title, text, area, checkbox, action):
        super().__init__(window, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowTitle(title)
        self.setObjectName("confirmationCard")
        self.setStyleSheet("""
            QDialog#confirmationCard { background: palette(window); border: 1px solid palette(highlight); }
            QLabel#heading { color: palette(window-text); background: transparent; font-weight: bold; }
            QTextBrowser#description {
                color: palette(window-text); background: transparent; border: none; padding: 0;
            }
            QPushButton { padding: 6px 14px; }
            QPushButton:focus { border: 1px solid palette(highlight); }
            QPushButton#confirm {
                background: palette(highlight); color: palette(highlighted-text);
                border: 1px solid palette(highlight);
            }
            QPushButton#confirm:hover, QPushButton#confirm:focus { border-color: palette(window-text); }
            QPushButton#confirm:pressed { background: palette(midlight); color: palette(button-text); }
        """)
        self.setFixedWidth(min(400, area.width()))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        heading = QLabel(title)
        heading.setObjectName("heading")
        heading.setWordWrap(True)
        layout.addWidget(heading)
        body = QTextBrowser()
        body.setObjectName("description")
        body.setFocusPolicy(Qt.NoFocus)
        body.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        body.setPlainText(text)
        layout.addWidget(body)
        if checkbox:
            layout.addWidget(checkbox)
        row = QHBoxLayout()
        row.addStretch()
        self.cancel = QPushButton("取消")
        self.confirm = QPushButton(action)
        self.confirm.setObjectName("confirm")
        self.cancel.clicked.connect(self.reject)
        self.confirm.clicked.connect(self.accept)
        row.addWidget(self.cancel)
        row.addWidget(self.confirm)
        layout.addLayout(row)
        self.cancel.setDefault(True)
        self.cancel.setFocus()
        self.ensurePolished()
        # Measure with room for the scrollbar so wrapping cannot add a clipped line.
        measurement = body.document().clone(self)
        measurement.setTextWidth(self.width() - 40 - body.verticalScrollBar().sizeHint().width())
        body.setFixedHeight(min(max(60, area.height() - 165),
                                int(measurement.size().height()) + 6))
        self.adjustSize()


def confirm_action(parent, title, text, *, anchor=None, rect=None, connector_widget=None,
                   checkbox=None, action="確定"):
    """Keep the original modal decision boundary. Only explicit acceptance succeeds."""
    if not isinstance(parent, QWidget) or not parent.isVisible():
        return QMessageBox.question(parent, title, text, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes
    window = parent.window()
    focus = QRect()
    if anchor is not None and anchor.isVisible() and anchor.window() is window:
        local = anchor.rect() if rect is None else rect.intersected(anchor.rect())
        focus = local.translated(anchor.mapTo(window, QPoint())).intersected(window.rect())
    if not focus.isEmpty():
        focus = focus.adjusted(-2, -2, 2, 2).intersected(window.rect())
    source = focus
    if connector_widget is not None and connector_widget.isVisible():
        button = connector_widget.rect().translated(connector_widget.mapTo(window, QPoint()))
        if button.intersects(focus):
            source = button.intersected(focus)
    origin = window.mapToGlobal(QPoint())
    area = window.rect().translated(origin).intersected(window.screen().availableGeometry())
    area = area.adjusted(8, 8, -8, -8)
    if area.width() < 260 or area.height() < 200:
        area = window.screen().availableGeometry().adjusted(8, 8, -8, -8)
    card = ConfirmationCard(window, title, text, area, checkbox, action)
    card.move(card_position(area, focus.translated(origin), card.size(), source.translated(origin)))
    backdrop = ConfirmationBackdrop(window, focus, card.geometry().translated(-origin), source)
    backdrop.show()
    backdrop.raise_()
    try:
        return card.exec() == QDialog.Accepted
    finally:
        backdrop.hide()
        backdrop.deleteLater()
        card.deleteLater()
