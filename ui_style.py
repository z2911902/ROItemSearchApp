"""Shared Qt appearance for the main application, tools, and updater."""

import json
import os
import re
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette


COMMON_WIDGET_STYLE = """
QPushButton, QToolButton {
    background: palette(button);
    color: palette(button-text);
    border: 1px solid palette(mid);
    border-radius: 5px;
    padding: 3px 7px;
}
QPushButton:hover:!disabled, QToolButton:hover:!disabled {
    background: palette(alternate-base);
    border-color: palette(highlight);
}
QPushButton:pressed:!disabled, QToolButton:pressed:!disabled {
    background: palette(midlight);
    border-color: palette(highlight);
}
QPushButton:checked, QToolButton:checked {
    background: palette(highlight);
    color: palette(highlighted-text);
    border-color: palette(highlight);
}
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: palette(base);
    color: palette(text);
    border: 1px solid palette(mid);
    border-radius: 5px;
    padding: 2px 4px;
    selection-background-color: palette(highlight);
    selection-color: palette(highlighted-text);
}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border-color: palette(highlight);
}
QAbstractItemView {
    background: palette(base);
    color: palette(text);
    alternate-background-color: palette(alternate-base);
    selection-background-color: palette(highlight);
    selection-color: palette(highlighted-text);
    border: 1px solid palette(mid);
    outline: none;
}
QHeaderView::section {
    background: palette(alternate-base);
    color: palette(window-text);
    border: none;
    border-right: 1px solid palette(mid);
    border-bottom: 1px solid palette(mid);
    padding: 5px 7px;
    font-weight: 600;
}
QTabWidget::pane {
    background: palette(alternate-base);
    border: 1px solid palette(mid);
    border-radius: 5px;
}
QTabBar::tab {
    background: palette(window);
    color: palette(window-text);
    border: 1px solid transparent;
    border-bottom: 2px solid transparent;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    padding: 5px 8px;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background: palette(base);
    border-color: palette(mid);
    border-bottom-color: palette(highlight);
    font-weight: 600;
}
QTabBar::tab:hover:!selected {
    background: palette(alternate-base);
    border-bottom-color: palette(mid);
}
QGroupBox {
    border: 1px solid palette(mid);
    border-radius: 7px;
    margin-top: 11px;
    padding-top: 9px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 9px;
    padding: 0 5px;
}
QScrollBar:vertical { width: 10px; background: transparent; margin: 0; }
QScrollBar::handle:vertical {
    background: palette(mid); border-radius: 5px; min-height: 28px; margin: 2px;
}
QScrollBar:horizontal { height: 10px; background: transparent; margin: 0; }
QScrollBar::handle:horizontal {
    background: palette(mid); border-radius: 5px; min-width: 28px; margin: 2px;
}
QScrollBar::handle:hover { background: palette(highlight); }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QSplitter::handle { background: palette(mid); }
QSplitter::handle:hover { background: palette(highlight); }
QToolTip {
    color: palette(tooltip-text);
    background: palette(tooltip-base);
    border: 1px solid palette(mid);
    padding: 5px;
}
"""


def apply_common_widget_styles(app):
    """Apply geometry-neutral component styling to every window in an app."""
    if app is not None and app.styleSheet() != COMMON_WIDGET_STYLE:
        app.setStyleSheet(COMMON_WIDGET_STYLE)


def _base_dir():
    return (
        os.path.dirname(sys.executable)
        if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__))
    )


def _load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as stream:
            value = json.load(stream)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {}


def _skin_palette(colors):
    palette = QPalette()
    role_map = {
        QPalette.ColorRole.Window: "window",
        QPalette.ColorRole.WindowText: "text",
        QPalette.ColorRole.Base: "base",
        QPalette.ColorRole.AlternateBase: "alternate",
        QPalette.ColorRole.Button: "button",
        QPalette.ColorRole.ButtonText: "text",
        QPalette.ColorRole.Text: "text",
        QPalette.ColorRole.Highlight: "highlight",
        QPalette.ColorRole.HighlightedText: "highlighted",
        QPalette.ColorRole.Link: "highlight",
        QPalette.ColorRole.Mid: "border",
        QPalette.ColorRole.Midlight: "light",
        QPalette.ColorRole.Light: "light",
        QPalette.ColorRole.Dark: "shadow",
        QPalette.ColorRole.Shadow: "shadow",
        QPalette.ColorRole.ToolTipBase: "tooltip",
        QPalette.ColorRole.ToolTipText: "text",
    }
    for role, key in role_map.items():
        palette.setColor(role, QColor(colors[key]))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                 QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colors["muted"]))
    if hasattr(QPalette.ColorRole, "PlaceholderText"):
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(colors["muted"]))
    return palette


def apply_standalone_appearance(app):
    """Load the saved font/theme/skin for tools running outside the main app."""
    if app is None:
        return
    base = _base_dir()
    config = _load_json(os.path.join(base, "data", "config.json"))
    try:
        point_size = float(config.get("ui_font_point_size", 11.0))
    except (TypeError, ValueError):
        point_size = 11.0
    font = app.font()
    font.setPointSizeF(min(12.0, max(9.0, point_size)))
    app.setFont(font)

    skin_name = str(config.get("ui_skin", "fluent") or "fluent").strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,49}", skin_name):
        skin_name = "fluent"
    skin = _load_json(os.path.join(base, "skins", f"{skin_name}.json"))
    if not skin:
        skin = _load_json(os.path.join(base, "skins", "fluent.json"))
    theme = str(config.get("ui_theme", "auto") or "auto").lower()
    if theme == "dark":
        mode = "dark"
    elif theme == "light":
        mode = "light"
    else:
        hints = app.styleHints()
        scheme = hints.colorScheme() if hasattr(hints, "colorScheme") else Qt.ColorScheme.Light
        mode = "dark" if scheme == Qt.ColorScheme.Dark else "light"
    colors = skin.get(mode)
    if isinstance(colors, dict):
        app.setStyle("Fusion")
        app.setPalette(_skin_palette(colors))
    apply_common_widget_styles(app)
