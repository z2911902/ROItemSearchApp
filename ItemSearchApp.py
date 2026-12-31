#部分資料取自ROCalculator,搜尋 ROCalculator 可以知道哪些有使用
# 修改桌面主程式時，遞增版本並同步 README 與 CHANGELOG。
Version = "v0.12.1-261231"
UPDATE_NOTES_HTML_URL = "https://z2911902.github.io/ROItemSearchApp/changelog.html"
Server_area = "TwRO"

import csv
import copy
import hashlib
import importlib.util
import json
import project_image
import math
import multiprocessing as mp
import os
import re
import subprocess
import sys
import shutil
import tempfile
import time
from urllib.parse import quote, urlsplit
from uuid import uuid4
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite
from pathlib import Path
from typing import Any, List, Mapping, Sequence

# Startup diagnostics must not abort initialization on legacy Windows consoles.
if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(errors="backslashreplace")

# Windows / Qt WebEngine GPU compatibility: set BEFORE importing PySide6 or
# creating QApplication. Chromium shared-image/context-loss errors may otherwise
# interrupt the optional release-notes dialog.
# Preserve custom flags supplied by the user/launcher.
_WEBENGINE_SAFE_FLAGS = (
    "--disable-gpu",
    "--disable-gpu-compositing",
    "--disable-gpu-rasterization",
    "--disable-accelerated-2d-canvas",
)
_existing_webengine_flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
for _webengine_flag in _WEBENGINE_SAFE_FLAGS:
    if _webengine_flag not in _existing_webengine_flags.split():
        _existing_webengine_flags = (_existing_webengine_flags + " " + _webengine_flag).strip()
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = _existing_webengine_flags

from PySide6 import QtGui
from PySide6.QtCore import (
    QByteArray,
    QEasingCurve,
    QElapsedTimer,
    QEvent,
    QMetaObject,
    QMimeData,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRectF,
    QSize,
    QThread,
    QTimer,
    QUrl,
    QVariantAnimation,
    Qt,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QDrag,
    QFont,
    QFontMetrics,
    QFontMetricsF,
    QIcon,
    QIntValidator,
    QKeySequence,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QShortcut,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QCompleter,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMenuBar,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QTabBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ui_style import apply_common_widget_styles
from confirmation_dialog import confirm_action


class SelectAllOnFocusLineEdit(QLineEdit):
    """Numeric input that replaces its current value when first selected.

    Stat/refine fields start at ``0``.  Selecting the field should make typing
    ``14`` replace that value instead of producing ``014``; subsequent clicks
    while the field is already focused keep the normal cursor behaviour.
    """

    def focusInEvent(self, event):
        super().focusInEvent(event)
        # Let Qt finish its focus/mouse dispatch before selecting, otherwise a
        # mouse press can immediately collapse the selection again.
        QTimer.singleShot(0, self.selectAll)

    def mousePressEvent(self, event):
        was_focused = self.hasFocus()
        super().mousePressEvent(event)
        if not was_focused:
            self.selectAll()


def _set_windows_app_id():
    if sys.platform == "win32":
        import ctypes

        set_app_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        set_app_id.argtypes = [ctypes.c_wchar_p]
        set_app_id.restype = ctypes.c_long
        set_app_id("z2911902.ROItemSearchApp.Desktop")


def _apply_application_icon(app):
    # __file__ resolves beside bundled resources in PyInstaller builds, too.
    icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "ico", "ROItemSearchApp.ico")
    icon = QIcon(icon_path)
    if not icon.isNull():
        app.setWindowIcon(icon)


def _startup_action_row(dialog):
    """Keep the user's launch choice across module imports and update retries."""
    if not hasattr(dialog, "replay_button"):
        row = QHBoxLayout()
        button = QPushButton("進入重播檔傷害表", dialog)
        button.setCheckable(True)
        button.setAutoDefault(False)
        button.setToolTip("本次更新完成後只開啟重播檔傷害表。再按一次取消。")
        button.toggled.connect(lambda checked: button.setText(
            "已選擇：更新後只開傷害表" if checked else "進入重播檔傷害表"))
        row.addWidget(button)
        dialog.layout().insertLayout(1, row)
        dialog.replay_button = button
        dialog.startup_actions = row
    return dialog.startup_actions


# Early launch acknowledgement: display a small Qt window BEFORE importing the
# heavier application modules, so users can see that the process has started.
# Keep this block light and avoid touching application data or project files.
_EARLY_STARTUP_APP = None
_EARLY_STARTUP_WINDOW = None
if __name__ == "__main__" and (len(sys.argv) <= 1 or sys.argv[1] != "rrf"):
    # Required before GUI startup in a frozen multiprocessing entry point.
    mp.freeze_support()
    try:
        _early_cfg_path = os.path.join(
            os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.abspath(__file__)),
            "data", "config.json",
        )
        _early_cfg = {}
        if os.path.isfile(_early_cfg_path):
            with open(_early_cfg_path, "r", encoding="utf-8") as _cfg_file:
                _early_cfg = json.load(_cfg_file)
            if not isinstance(_early_cfg, dict):
                _early_cfg = {}
        _early_scale = _early_cfg.get("ui_scale_factor", 1.0)
        for _arg in sys.argv[1:]:
            if isinstance(_arg, str) and _arg.lower().startswith("x"):
                try:
                    _early_scale = float(_arg[1:])
                    break
                except ValueError:
                    pass
        _early_scale = float(_early_scale)
        if 0.5 <= _early_scale <= 3.0:
            os.environ["QT_SCALE_FACTOR"] = f"{_early_scale:g}"
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass  # Broken config must not prevent the startup indicator.

    _set_windows_app_id()
    _EARLY_STARTUP_APP = QApplication.instance() or QApplication(sys.argv)
    _apply_application_icon(_EARLY_STARTUP_APP)

    # Make the earliest window identical in structure to LoadingDialog.
    # Reuse this instance later so the user sees one continuous progress window.
    class _EarlyLoadingDialog(QDialog):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("載入中")
            self.resize(500, 200)
            self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
            layout = QVBoxLayout(self)
            self.label = QLabel("正在載入程式模組...")
            self.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.label.setMinimumWidth(0)
            self.text = QPlainTextEdit()
            self.text.setReadOnly(True)
            self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
            layout.addWidget(self.label)
            layout.addWidget(self.text)
            _startup_action_row(self)
            self.append_text("正在載入程式模組，請稍候...")

        def append_text(self, msg: str):
            self.text.appendPlainText(msg)
            bar = self.text.verticalScrollBar()
            bar.setValue(bar.maximum())

        def update_progress(self, msg: str):
            self.label.setText(msg)

    _EARLY_STARTUP_WINDOW = _EarlyLoadingDialog()
    _EARLY_STARTUP_WINDOW.show()
    _EARLY_STARTUP_WINDOW.raise_()
    _EARLY_STARTUP_APP.processEvents()

# Load the remaining dependencies after displaying the startup window.
import pandas as pd
import requests
from dotenv import load_dotenv
from sympy import Symbol, symbols, sympify

import enchant #載入附魔工具
import lapine_upgrade #載入 LapineUpgradeBox 附魔工具
import skill_tree #載入技能樹
import reform_viewer #載入改造工具
from monster_lookup_dialog import MonsterLookupDialog#查詢怪物
#from ro_damage_visualizer import DamageVisualizer  # 中間分頁：本機 GRF 木樁 + RO 傷害數字 (試做品)
from desktop_startup import (
    DATA_FILES, KRO_FILES, DOWNLOAD_SOURCES, NAVIGATION_FILES, RUNE_FILES, DesktopDataLoader, DownloadSourceSelection,
    StartupCancelled, build_item_search_index,
    read_registry_sources, read_skill_table,
)
from recompile_service import RecompileService, find_outdated_data_files
from git_data_updates import USER_FILENAMES, fetch_github_blobs, queue_online_updates
import update as program_updater
from types import SimpleNamespace
from build_v3 import CATALOG_FILE, needs_format_confirmation
from ro_core import (
    # === STAGE 17 DESKTOP CORE DAMAGE PRIMITIVES ===
    stage17_calculate_target_defense_factors as _core_stage17_calculate_target_defense_factors,
    stage17_calc_weapon_refine_atk as _core_stage17_calc_weapon_refine_atk,
    stage17_calc_weapon_refine_matk as _core_stage17_calc_weapon_refine_matk,
    stage17_get_damage_multiplier as _core_stage17_get_damage_multiplier,
    stage17_get_size_penalty as _core_stage17_get_size_penalty,
    stage17_replace_custom_calls as _core_stage17_replace_custom_calls,
    stage17_replace_gusklv_calls as _core_stage17_replace_gusklv_calls,
    stage17_normalize_formula_variables as _normalize_skill_formula,
    # === STAGE 21.24 DESKTOP/WEB SHARED SKILL TIMING CORE ===
    stage24_calculate_skill_timing_from_effects as _core_stage24_calculate_skill_timing_from_effects,
    stage25_calculate_no_cast_from_effects as _core_stage25_calculate_no_cast_from_effects,
    # === STAGE 20 DESKTOP SHARED STATUS CORE ===
    stage20_calc_aspd as _core_stage20_calc_aspd,
    stage20_calculate_hpsp_values as _core_stage20_calculate_hpsp_values,
    CalculationContext,
    ROItemCore,
    calculate_stat_points,
    raising_stats,
    parse_lub_file as core_parse_lub_file,
    resolve_name_conflicts,
    iteminfo_slot_error,
    iteminfo_search_slot_error,
    iteminfo_restriction,
    iteminfo_name_slot_error,
    iteminfo_card_target_part,
    parse_equipment_blocks as core_parse_equipment_blocks,
    CoreDependencies,
    CORE_LUA_DEPENDENCY_NAMES,
    parse_lua_effects_with_variables as core_parse_lua_effects_with_variables,
    EquipmentSlotInput,
    EquipmentEffectRequest,
    filter_effects as core_filter_effects,
    normalize_effect_key as core_normalize_effect_key,
    try_extract_effect as core_try_extract_effect,
    extract_combi_ids as core_extract_combi_ids,
    extract_combo_items as core_extract_combo_items,
    format_effect_dict as core_format_effect_dict,
    EquipmentCalculationData,
    calculate_equipment_effects as core_calculate_equipment_effects,
    precompute_base_equipment_stats as core_precompute_base_equipment_stats,
    calculate_armor_refine_bonus as core_calculate_armor_refine_bonus,
    get_total_tstat_points as core_get_total_tstat_points,
    calculate_tstat_total_used as core_calculate_tstat_total_used,
    calculate_stat_breakdown as core_calculate_stat_breakdown,
    STAGE21_BLOCK_LEFT_WEAPON_TYPES,
    Stage17DamageRequest as CoreStage17DamageRequest,
    calculate_stage17_damage_request as core_calculate_stage17_damage_request,
    build_damage_effect_profile as core_build_damage_effect_profile,
    calculate_character_defense_profile as core_calculate_character_defense_profile,
    stage17_compare_damage_parity as core_stage17_compare_damage_parity,
    # === CORE DEDUP PHASE 8: CHARACTER BUILD ADAPTER ===
    CharacterBuild as CoreCharacterBuild, BuildStorage, BUILD_SLOT_IDS, read_build_preset, PET_GRADES,
    # === CORE DEDUP PHASE 12+13+14: BUILD CALCULATOR DESKTOP ADAPTER ===
    ArmorRefineSlotInput as CoreArmorRefineSlotInput,
    CoreRuntimeBundle,
    calculate_armor_set_refine_bonus as core_calculate_armor_set_refine_bonus,
    stage17_equipment_attack_elements,
    stage17_resolve_attack_element,
)

#介面縮放倍率設定 0.5~3倍
DEFAULT_UI_SCALE_FACTOR = 1.0
UI_SCALE_FACTOR_MIN = 0.5
UI_SCALE_FACTOR_MAX = 3.0


# 固定應用程式字體：忽略 Windows「文字大小」的額外放大，
# 但仍保留 Windows 顯示縮放（DPI）與程式自身 QT_SCALE_FACTOR 的整體縮放。
# 字體大小由程式自己的 UI 設定控制；預設 11 pt。
DEFAULT_APP_FONT_POINT_SIZE = 11.0
APP_FONT_POINT_SIZE_MIN = 9.0
APP_FONT_POINT_SIZE_MAX = 12.0

def normalize_app_font_point_size(value, default=DEFAULT_APP_FONT_POINT_SIZE) -> float:
    """將字體大小轉為安全的 point size。"""
    try:
        size = float(value)
    except (TypeError, ValueError):
        return float(default)
    if not APP_FONT_POINT_SIZE_MIN <= size <= APP_FONT_POINT_SIZE_MAX:
        return float(default)
    return size

def apply_fixed_app_font(app, point_size=DEFAULT_APP_FONT_POINT_SIZE) -> None:
    """固定應用程式基準字體，避免 Windows 協助工具文字大小破壞既有版面。"""
    if app is None:
        return
    font = app.font()
    font.setPointSizeF(normalize_app_font_point_size(point_size))
    app.setFont(font)

# 介面主題：auto = 跟隨系統；light / dark = 手動指定。
UI_THEME_AUTO = "auto"
UI_THEME_LIGHT = "light"
UI_THEME_DARK = "dark"
UI_THEME_VALUES = {UI_THEME_AUTO, UI_THEME_LIGHT, UI_THEME_DARK}

def normalize_ui_theme(value, default=UI_THEME_AUTO) -> str:
    theme = str(value or "").strip().lower()
    return theme if theme in UI_THEME_VALUES else default

# Next UI v61: Skin 定義由 skins/*.json 載入，程式不再寫死每套配色。
UI_SKIN_FLUENT = "fluent"
UI_SKIN_CLASSIC = "classic"  # 舊設定的相容別名
SKINS_DIR_NAME = "skins"


def _skins_directory():
    # 一般執行與 PyInstaller onedir/onefile：優先使用 exe/py 同目錄，
    # 方便使用者直接編輯、新增 JSON Skin，不需重新打包。
    return os.path.join(get_app_base_dir(), SKINS_DIR_NAME)


def available_ui_skins() -> dict:
    """掃描外部 Skin；跳過格式不正確檔案，不執行檔案內任何程式碼。"""
    found = {}
    folder = _skins_directory()
    if not os.path.isdir(folder):
        return found
    for filename in sorted(os.listdir(folder)):
        if not filename.lower().endswith(".json"):
            continue
        path = os.path.join(folder, filename)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8-sig") as stream:
                config = json.load(stream)
            if not isinstance(config, dict):
                continue
            ident = str(config.get("id", "")).strip().lower()
            if not re.fullmatch(r"[a-z][a-z0-9_-]{0,49}", ident):
                continue
            for mode in ("light", "dark"):
                values = config.get(mode)
                if not isinstance(values, dict):
                    raise ValueError("missing palette: " + mode)
                for key in ("window", "base", "alternate", "button", "text", "muted", "border", "highlight", "highlighted", "tooltip", "light", "shadow"):
                    value = values.get(key)
                    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
                        raise ValueError("invalid color: " + mode + "." + key)
            found[ident] = config
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            print(f"[Skin] 略過無效檔案 {filename}: {exc}")
    return found


def normalize_ui_skin(value, default=UI_SKIN_FLUENT) -> str:
    skins = available_ui_skins()
    name = str(value or "").strip().lower()
    # 舊版 Classic 設定轉向可用的外部 Skin，避免啟動後顯示錯誤。
    if name in skins:
        return name
    if default in skins:
        return default
    return next(iter(skins), default)


def _external_skin_palette(colors: dict) -> QPalette:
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
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText, QPalette.ColorRole.Text):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colors["muted"]))
    if hasattr(QPalette.ColorRole, "PlaceholderText"):
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(colors["muted"]))
    return palette


def apply_ui_appearance(app, theme: str, skin: str, *, refresh: bool = False) -> None:
    """從外部 JSON 套用 Skin；保留 Widget 原有佈局及功能。"""
    if app is None:
        return
    theme = normalize_ui_theme(theme)
    skins = available_ui_skins()
    skin = normalize_ui_skin(skin)
    spec = skins.get(skin)
    hints = app.styleHints()
    if theme == UI_THEME_AUTO:
        scheme = hints.colorScheme() if hasattr(hints, "colorScheme") else Qt.ColorScheme.Light
        dark = scheme == Qt.ColorScheme.Dark
        if hasattr(hints, "unsetColorScheme"):
            hints.unsetColorScheme()
    else:
        dark = theme == UI_THEME_DARK
        if hasattr(hints, "setColorScheme"):
            hints.setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
    if spec:
        # 統一風格由通用 Fusion 控制項＋JSON QPalette 構成。
        app.setStyle("Fusion")
        app.setPalette(_external_skin_palette(spec["dark" if dark else "light"]))
    else:
        # skins/ 不存在時，以原生 Qt 外觀安全啟動，不使整個程式失效。
        print("[Skin] 未找到有效 skins/*.json，使用 Qt 原生介面。")
        apply_ui_theme(app, theme, refresh=False)
    apply_common_widget_styles(app)
    if refresh:
        QTimer.singleShot(0, lambda: refresh_ui_theme(app))


def refresh_ui_theme(app) -> None:
    """主題切換後強制既有 Widget 重新 polish / repaint 一次。

    不重建視窗、不修改各 Widget 原有 stylesheet；只讓已存在的 UI
    重新依目前 QApplication palette / ColorScheme 計算並繪製。
    """
    if app is None:
        return

    for widget in app.allWidgets():
        try:
            style = widget.style()
            if style is not None:
                style.unpolish(widget)
                style.polish(widget)
            widget.updateGeometry()

            # 不直接呼叫 widget.update()：QListView / QAbstractItemView 等
            # 可能覆寫 update(QModelIndex)，PySide 會因此拒絕零參數呼叫。
            # 直接指定 QWidget 的基底實作，可安全要求所有 Widget 重繪。
            QWidget.update(widget)

            # QAbstractScrollArea 類控制項真正繪圖區在 viewport。
            viewport_getter = getattr(widget, "viewport", None)
            if callable(viewport_getter):
                viewport = viewport_getter()
                if viewport is not None:
                    QWidget.update(viewport)
        except RuntimeError:
            # Widget 若剛好在切換期間被 Qt 刪除，直接略過。
            continue

    # Refresh custom SVG colors when the application's palette changes.
    for widget in app.topLevelWidgets():
        icon_refresh = getattr(widget, "_refresh_next_ui_icons", None)
        if callable(icon_refresh):
            icon_refresh()
    app.processEvents()


# Win10 專用主題相容層。
# Windows 11 保持原本 Qt ColorScheme 行為，不強制改成 Fusion / QPalette。
_UI_THEME_ORIGINAL_PALETTE = None
_UI_THEME_ORIGINAL_STYLE_NAME = None

def is_windows_10() -> bool:
    """Windows 10 與 Windows 11 的 major/minor 都可能顯示 10.0；
    Windows 11 正式版 build 從 22000 起，因此用 build number 區分。
    """
    if sys.platform != "win32":
        return False

    try:
        winver = sys.getwindowsversion()
        return (
            int(winver.major) == 10
            and int(winver.minor) == 0
            and int(winver.build) < 22000
        )
    except Exception:
        return False


def _build_ui_palette(theme: str) -> QPalette:
    """建立僅供 Windows 10 fallback 使用的明/暗色 QPalette。"""
    palette = QPalette()

    if theme == UI_THEME_DARK:
        window = QColor(45, 45, 48)
        base = QColor(30, 30, 30)
        alternate = QColor(55, 55, 58)
        button = QColor(55, 55, 58)
        text = QColor(240, 240, 240)
        disabled_text = QColor(145, 145, 145)
        highlight = QColor(42, 130, 218)
        highlighted_text = QColor(255, 255, 255)
        tooltip_base = QColor(55, 55, 58)
        tooltip_text = QColor(240, 240, 240)
    else:
        window = QColor(240, 240, 240)
        base = QColor(255, 255, 255)
        alternate = QColor(245, 245, 245)
        button = QColor(240, 240, 240)
        text = QColor(0, 0, 0)
        disabled_text = QColor(120, 120, 120)
        highlight = QColor(0, 120, 215)
        highlighted_text = QColor(255, 255, 255)
        tooltip_base = QColor(255, 255, 220)
        tooltip_text = QColor(0, 0, 0)

    palette.setColor(QPalette.ColorRole.Window, window)
    palette.setColor(QPalette.ColorRole.WindowText, text)
    palette.setColor(QPalette.ColorRole.Base, base)
    palette.setColor(QPalette.ColorRole.AlternateBase, alternate)
    palette.setColor(QPalette.ColorRole.ToolTipBase, tooltip_base)
    palette.setColor(QPalette.ColorRole.ToolTipText, tooltip_text)
    palette.setColor(QPalette.ColorRole.Text, text)
    palette.setColor(QPalette.ColorRole.Button, button)
    palette.setColor(QPalette.ColorRole.ButtonText, text)
    palette.setColor(QPalette.ColorRole.BrightText, QColor(255, 80, 80))
    palette.setColor(QPalette.ColorRole.Link, highlight)
    palette.setColor(QPalette.ColorRole.Highlight, highlight)
    palette.setColor(QPalette.ColorRole.HighlightedText, highlighted_text)

    disabled = QPalette.ColorGroup.Disabled
    palette.setColor(disabled, QPalette.ColorRole.WindowText, disabled_text)
    palette.setColor(disabled, QPalette.ColorRole.Text, disabled_text)
    palette.setColor(disabled, QPalette.ColorRole.ButtonText, disabled_text)
    palette.setColor(disabled, QPalette.ColorRole.HighlightedText, disabled_text)

    if hasattr(QPalette.ColorRole, "PlaceholderText"):
        palette.setColor(QPalette.ColorRole.PlaceholderText, disabled_text)
        palette.setColor(disabled, QPalette.ColorRole.PlaceholderText, disabled_text)

    return palette


def apply_ui_theme(app, theme: str, *, refresh: bool = False) -> None:
    """套用 UI 主題。

    Windows 10:
        light / dark 使用 Fusion + QPalette fallback。

    Windows 11 / 其他平台:
        維持原本 Qt ColorScheme 路徑，不強制更換 style 或 palette。
    """
    global _UI_THEME_ORIGINAL_PALETTE, _UI_THEME_ORIGINAL_STYLE_NAME

    if app is None:
        return

    theme = normalize_ui_theme(theme)
    hints = app.styleHints()

    if is_windows_10():
        if _UI_THEME_ORIGINAL_PALETTE is None:
            _UI_THEME_ORIGINAL_PALETTE = QPalette(app.palette())

        if _UI_THEME_ORIGINAL_STYLE_NAME is None:
            style = app.style()
            _UI_THEME_ORIGINAL_STYLE_NAME = (
                style.objectName() if style is not None else ""
            )

        if theme == UI_THEME_AUTO:
            if hasattr(hints, "unsetColorScheme"):
                hints.unsetColorScheme()
            elif hasattr(hints, "setColorScheme") and hasattr(Qt, "ColorScheme"):
                hints.setColorScheme(Qt.ColorScheme.Unknown)

            if _UI_THEME_ORIGINAL_STYLE_NAME:
                app.setStyle(_UI_THEME_ORIGINAL_STYLE_NAME)

            if _UI_THEME_ORIGINAL_PALETTE is not None:
                app.setPalette(QPalette(_UI_THEME_ORIGINAL_PALETTE))

        else:
            app.setStyle("Fusion")
            app.setPalette(_build_ui_palette(theme))

            if hasattr(hints, "setColorScheme") and hasattr(Qt, "ColorScheme"):
                scheme = (
                    Qt.ColorScheme.Dark
                    if theme == UI_THEME_DARK
                    else Qt.ColorScheme.Light
                )
                hints.setColorScheme(scheme)

    else:
        # Windows 11 不套用 Win10 fallback。
        if theme == UI_THEME_AUTO:
            if hasattr(hints, "unsetColorScheme"):
                hints.unsetColorScheme()
            elif hasattr(hints, "setColorScheme") and hasattr(Qt, "ColorScheme"):
                hints.setColorScheme(Qt.ColorScheme.Unknown)

        elif hasattr(hints, "setColorScheme") and hasattr(Qt, "ColorScheme"):
            scheme = (
                Qt.ColorScheme.Dark
                if theme == UI_THEME_DARK
                else Qt.ColorScheme.Light
            )
            hints.setColorScheme(scheme)

    if refresh:
        QTimer.singleShot(0, lambda: refresh_ui_theme(app))


def get_app_base_dir():
    """取得程式根目錄；打包後使用 exe 所在目錄。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _launch_after_data_update():
    """Start a fresh desktop process without replacing the running Qt process."""
    base = get_app_base_dir()
    args = [sys.executable]
    env = os.environ.copy()
    if getattr(sys, "frozen", False):
        # A PyInstaller restart must not depend on the old process's runtime.
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    else:
        args.append(os.path.abspath(__file__))
    args.extend(sys.argv[1:])
    return subprocess.Popen(args, cwd=base, env=env)


def get_config_path():
    """回傳共用設定檔路徑。"""
    data_dir = os.path.join(get_app_base_dir(), "data")
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "config.json")


def normalize_ui_scale_factor(value, default=DEFAULT_UI_SCALE_FACTOR) -> float:
    """將設定值轉為可用的 Qt 縮放倍率，避免無效值造成啟動異常。"""
    try:
        scale = float(value)
    except (TypeError, ValueError):
        return float(default)

    if not UI_SCALE_FACTOR_MIN <= scale <= UI_SCALE_FACTOR_MAX:
        return float(default)
    return scale


def load_config_data() -> dict:
    """讀取 config.json；檔案不存在或格式錯誤時回傳空設定。"""
    try:
        with open(get_config_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def get_startup_ui_scale_factor(argv=None) -> float:
    """取得啟動縮放倍率；命令列 x倍率 優先於 config.json。"""
    argv = argv or sys.argv

    # 保留舊用法，並支援 x1.25、x1.5、x2 等倍率。
    for arg in argv[1:]:
        if not isinstance(arg, str) or not arg.lower().startswith("x"):
            continue
        try:
            return normalize_ui_scale_factor(float(arg[1:]))
        except (TypeError, ValueError):
            continue

    cfg = load_config_data()
    return normalize_ui_scale_factor(
        cfg.get("ui_scale_factor", DEFAULT_UI_SCALE_FACTOR)
    )


def format_ui_scale_factor(scale: float) -> str:
    """輸出適合 QT_SCALE_FACTOR 與 JSON 使用的精簡數字字串。"""
    return f"{normalize_ui_scale_factor(scale):g}"


class LangManager:
    """Simple JSON language-pack loader for user-facing UI text."""
    current_lang = "zh_TW"
    fallback_lang = "zh_TW"
    translations = {}
    fallback_translations = {}

    @classmethod
    def _base_dir(cls):
        if getattr(sys, "frozen", False):
            return os.path.dirname(sys.executable)
        return os.path.dirname(os.path.abspath(__file__))

    @classmethod
    def _read_lang_file(cls, lang_code):
        path = os.path.join(cls._base_dir(), "lang", f"{lang_code}.json")
        if not os.path.exists(path):
            return {}
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception as e:
            print(f"語言包載入失敗：{path}，{e}")
            return {}

    @classmethod
    def load(cls, lang_code="zh_TW"):
        cls.current_lang = lang_code or cls.fallback_lang
        cls.fallback_translations = cls._read_lang_file(cls.fallback_lang)
        cls.translations = cls._read_lang_file(cls.current_lang)

    @classmethod
    def tr(cls, key, default=None, **kwargs):
        text = cls.translations.get(
            key,
            cls.fallback_translations.get(key, default if default is not None else key)
        )
        try:
            return text.format(**kwargs)
        except Exception:
            return text


def tr(key, default=None, **kwargs):
    return LangManager.tr(key, default, **kwargs)


LangManager.load("zh_TW")


def get_program_update_downloads(version):
    """Pin download URLs and SHA-256 to the same release asset."""
    response = requests.get(
        f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/tags/{quote(version, safe='')}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "ROItemSearchApp-Updater"},
        timeout=(4, 15),
    )
    response.raise_for_status()
    release = response.json()
    if release.get("tag_name") != version:
        raise ValueError("GitHub 回傳的版本與指定版本不符。")
    for name in ("ROItemSearchApp.zip", "ItemSearchApp.zip"):
        asset = next((entry for entry in release.get("assets", []) if entry.get("name") == name), None)
        if asset is not None:
            break
    else:
        raise ValueError("此版本缺少程式安裝 ZIP。")
    digest = asset.get("digest") or ""
    if not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
        raise ValueError("此版本尚未提供 SHA-256，無法安全驗證更新包。請重新上傳 Release 安裝包。")
    official = asset.get("browser_download_url", "")
    if not official.startswith(f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/download/"):
        raise ValueError("GitHub 安裝包下載網址無效。")
    return {"version": version, "sha256": digest.split(":", 1)[1],
            "urls": [official, "https://download.githubcdn.com/?url=" + official]}


class EquipmentCalculationWorker(QThread):
    """Evaluate a Qt-free snapshot without sharing mutable Desktop state."""

    def __init__(self, request, data, context, dependencies, revision, parent=None):
        super().__init__(parent)
        self.request = request
        self.data = data
        self.context = context
        self.dependencies = dependencies
        self.revision = revision
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = core_calculate_equipment_effects(
                self.request, self.data, context=self.context,
                dependencies=self.dependencies,
            )
        except Exception as exc:
            self.error = str(exc).strip() or type(exc).__name__


class ProgramUpdateMetadataWorker(QThread):
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, version):
        super().__init__(QApplication.instance())
        self.version = version

    def run(self):
        try:
            result = get_program_update_downloads(self.version)
            if not self.isInterruptionRequested():
                self.ready.emit(result)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc))


class ProgramArchiveWorker(program_updater.UpdateWorker):
    prepared = Signal(object)

    def __init__(self, options):
        super().__init__(options)
        self.prepared_package = None

    def run(self):
        while not self.isInterruptionRequested():
            with self.condition:
                revision, selection = self.revision, self.selection
            runtime = None
            try:
                runtime = Path(tempfile.mkdtemp(prefix="ROItemSearchApp-updater-"))
                archive = runtime / "update.zip"
                self.download(archive, revision, selection)
                self.check(revision)
                with self.condition:
                    self.check(revision)
                    self.in_install = True
                self.installing.emit(True)
                self.stage.emit("正在驗證更新包並替換新版更新器...")
                force_blobs = None
                if getattr(self.options, "force_all", False):
                    self.stage.emit("正在準備全部資料強制更新...")
                    force_blobs = fetch_github_blobs()
                    required = DATA_FILES + KRO_FILES + NAVIGATION_FILES
                    paths = {path.casefold() for path in force_blobs}
                    missing = [name for name in required if f"data/{name}".casefold() not in paths]
                    if missing:
                        raise ValueError("GitHub 缺少強制更新資料：" + "、".join(missing))
                executable = program_updater.prepare_updater(
                    archive, self.options.sha256, self.options.install_dir, runtime,
                    self.options.target, lambda: self.check(revision))
                self.check(revision)
                if force_blobs is not None:
                    data_dir = Path(self.options.install_dir) / "data"
                    data_dir.mkdir(parents=True, exist_ok=True)
                    queue_online_updates(data_dir,
                                         DATA_FILES + KRO_FILES + NAVIGATION_FILES, force_blobs)
                self.prepared_package = {"archive": str(archive), "updater": str(executable),
                                         "runtime_dir": str(runtime)}
                self.prepared.emit(self.prepared_package)
                return
            except program_updater.SourceChanged:
                continue
            except program_updater.Cancelled:
                return
            except Exception as exc:
                self.failed.emit(str(exc))
            finally:
                with self.condition:
                    self.in_install = False
                self.installing.emit(False)
                if runtime is not None and self.prepared_package is None:
                    shutil.rmtree(runtime, ignore_errors=True)
            with self.condition:
                while revision == self.revision and not self.isInterruptionRequested():
                    self.condition.wait(timeout=0.2)


class InitWorker(QThread):
    log_signal = Signal(str)
    progress_signal = Signal(str)
    done_signal = Signal(object)
    error_signal = Signal(str)
    downloading_signal = Signal(bool)
    file_progress_signal = Signal(str, object, object, str)

    def __init__(self, config=None):
        super().__init__()
        self.config = dict(config or {})
        if "--complete-data-update" in sys.argv:
            self.config["update_mode"] = "online_only"
        self.download_source = DownloadSourceSelection()

    def run(self):
        def log(*args, **kwargs):
            msg = " ".join(str(a) for a in args)
            if kwargs.get("end", "\n") == "\r":
                self.progress_signal.emit(msg)
            else:
                self.log_signal.emit(msg)
                self.progress_signal.emit(msg)
            print(*args, **kwargs, flush=True)

        try:
            data = DesktopDataLoader(
                get_app_base_dir(), self.config, DataRegistry.sources,
                log=log, cancelled=self.isInterruptionRequested,
                download_source=self.download_source,
                downloading=self.downloading_signal.emit,
                file_progress=self.file_progress_signal.emit,
            ).load()
            if not self.isInterruptionRequested():
                self.done_signal.emit(data)
        except StartupCancelled:
            pass
        except Exception as exc:
            log(f"初始化發生錯誤：{exc}")
            self.error_signal.emit(str(exc))


class GoogleTranslateWorker(QThread):
    """背景呼叫 Google Translate 免金鑰網頁端點，避免翻譯時卡住 Qt UI。"""

    translated_signal = Signal(int, str, str)  # item_id, cache_key, translated_ro_text
    error_signal = Signal(int, str)            # item_id, error_message
    status_signal = Signal(int, str)            # item_id, status key
    progress_signal = Signal(int, int, int)      # item_id, current, total
    _RO_COLOR_RE = re.compile(r"\^[0-9A-Fa-f]{6}")

    def __init__(self, item_id: int, description_lines: list[str], cache_key: str, parent=None):
        super().__init__(parent)
        self.item_id = int(item_id)
        self.description_lines = [str(line) for line in (description_lines or [])]
        self.cache_key = str(cache_key)

    @staticmethod
    def _translate_chunk(text: str) -> str:
        response = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={
                "client": "gtx",
                "sl": "ko",
                "tl": "zh-TW",
                "dt": "t",
                "q": text,
            },
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 Chrome/140 Safari/537.36"
                )
            },
            timeout=(5, 15),
        )
        response.raise_for_status()
        payload = response.json()

        if not isinstance(payload, list) or not payload or not isinstance(payload[0], list):
            raise RuntimeError("Google 翻譯回傳格式異常")

        translated_parts = []
        for segment in payload[0]:
            if isinstance(segment, list) and segment and segment[0] is not None:
                translated_parts.append(str(segment[0]))

        translated = "".join(translated_parts).strip()
        if not translated:
            raise RuntimeError("Google 翻譯沒有回傳文字")
        return translated

    @classmethod
    def _translate_ro_line(cls, line: str) -> str:
        """翻譯單行，但完整保留 RO 的 ^RRGGBB 色碼位置。"""
        if line == "":
            return ""

        parts = cls._RO_COLOR_RE.split(line)
        color_codes = cls._RO_COLOR_RE.findall(line)
        translated_parts: list[str] = []

        # 色碼本身完全不送 Google；只翻譯色碼之間的可見文字。
        # 因此 ^RRGGBB 的數值與相對位置不會被翻譯服務改掉。
        for part in parts:
            if not part or not part.strip():
                translated_parts.append(part)
                continue

            # Google 回傳常會 trim 頭尾空白；自行拆出並補回，盡量維持原始排版。
            leading = part[:len(part) - len(part.lstrip())]
            trailing = part[len(part.rstrip()):]
            core_start = len(leading)
            core_end = len(part) - len(trailing) if trailing else len(part)
            core = part[core_start:core_end]

            if re.search(r"[\u1100-\u11FF\u3130-\u318F\uAC00-\uD7A3]", core):
                translated_core = cls._translate_chunk(core)
                translated_parts.append(leading + translated_core + trailing)
            else:
                translated_parts.append(part)

        out = translated_parts[0] if translated_parts else ""
        for index, color_code in enumerate(color_codes):
            following = translated_parts[index + 1] if index + 1 < len(translated_parts) else ""
            out += color_code + following
        return out

    def run(self):
        try:
            # 只把真正含韓文的行計入進度；空白行與純符號/英文行仍原封不動保留。
            korean_re = re.compile(r"[\u1100-\u11FF\u3130-\u318F\uAC00-\uD7A3]")
            translatable_indexes = [
                index
                for index, line in enumerate(self.description_lines)
                if korean_re.search(self._RO_COLOR_RE.sub("", line))
            ]
            total = len(translatable_indexes)
            if total <= 0:
                raise RuntimeError("沒有可翻譯的韓文文字")

            self.status_signal.emit(self.item_id, "connecting")
            translated_lines: list[str] = []
            current = 0

            # 逐行處理，空白行也原封不動保留；避免 Google 自行合併/重排換行。
            for line in self.description_lines:
                is_translatable = bool(korean_re.search(self._RO_COLOR_RE.sub("", line)))
                translated_lines.append(self._translate_ro_line(line))
                if is_translatable:
                    current += 1
                    self.progress_signal.emit(self.item_id, current, total)

            translated = "\n".join(translated_lines)
            if not translated.strip():
                raise RuntimeError("沒有可翻譯的文字")
            self.status_signal.emit(self.item_id, "saving")
            self.translated_signal.emit(self.item_id, self.cache_key, translated)
        except Exception as exc:
            self.error_signal.emit(self.item_id, str(exc))


class DownloadFileItem(QTableWidgetItem):
    def __init__(self, filename, order):
        super().__init__(filename)
        self.order = order
        self.sort_key = (1, order)

    def __lt__(self, other):
        return self.sort_key < other.sort_key


def add_download_source_selector(dialog):
    # The early launch window is reused by the controller after imports finish.
    if hasattr(dialog, "download_source_combo"):
        return
    row = _startup_action_row(dialog)
    label = QLabel("下載來源")
    combo = QComboBox()
    combo.addItem("自動（Page → raw → NAS）", None)
    for name, base in DOWNLOAD_SOURCES:
        combo.addItem(name, base)
    combo.setToolTip(
        "下載中可隨時切換來源，立即從所選來源重新下載目前檔案；"
        "後續檔案也使用同一來源。自動模式會依序嘗試 Page、GitHub raw、NAS。"
    )
    combo.setEnabled(False)
    label.setBuddy(combo)
    row.insertWidget(0, label)
    row.insertWidget(1, combo, 1)
    dialog.download_source_label = label
    dialog.download_source_combo = combo


class LoadingDialog(QDialog):
    def __init__(self):
        super().__init__()

        self.setWindowTitle(tr("window.loading"))
        self.resize(500, 200)

        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowStaysOnTopHint
        )

        layout = QVBoxLayout(self)

        self.label = QLabel(tr("label.loading"))
        # Long paths/status messages may clip, but must not resize the window.
        self.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.label.setMinimumWidth(0)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)

        layout.addWidget(self.label)
        layout.addWidget(self.text)
        add_download_source_selector(self)

    def append_text(self, msg: str):
        self.text.appendPlainText(msg)

        # 每新增一行，自動捲到最底
        scrollbar = self.text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def update_progress(self, msg: str):
        self.label.setText(msg)


def compile_ui_files(ui_dir="UI"):
    """
    將 ui_dir 資料夾下的所有 .ui 檔案轉換成 .py
    """
    for file in os.listdir(ui_dir):
        if file.endswith(".ui"):
            ui_path = os.path.join(ui_dir, file)
            py_path = os.path.splitext(ui_path)[0] + ".py"

            # 呼叫 pyside6-uic
            cmd = ["pyside6-uic", ui_path, "-o", py_path]
            print(f"[UI] 轉換 {ui_path} → {py_path}")
            try:
                subprocess.run(cmd, check=True, shell=True)
            except Exception as e:
                print(f"[UI] 轉換失敗: {e}")

# === 主程式執行前，先自動轉換 UI ===
#compile_ui_files() #應該是不會再用這個了 先註解掉


# Next UI v3: self-contained scalable vector icons (no external asset folder).
try:
    from PySide6.QtSvg import QSvgRenderer
except ImportError:
    QSvgRenderer = None

_NEXT_ICON_PATHS = {
    "character": '<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/>',
    "equipment": '<path d="M12 2 20 5v6c0 5-3.4 8.5-8 11-4.6-2.5-8-6-8-11V5Z"/><path d="m9 12 2 2 4-4"/>',
    "buff": '<path d="m12 2 1.7 6.3L20 10l-6.3 1.7L12 18l-1.7-6.3L4 10l6.3-1.7Z"/><path d="m19 17 .7 2.3L22 20l-2.3.7L19 23l-.7-2.3L16 20l2.3-.7Z"/>',
    "search": '<circle cx="10.8" cy="10.8" r="7.2"/><path d="m16 16 5 5"/>',
    "function": '<path d="M5 5h6M8 5c-1 4-1 10-4 14M5 13h7M15 6l6 6-6 6M20 6l-6 6 6 6"/>',
    "effect": '<path d="m12 3 2.8 6.2L21 12l-6.2 2.8L12 21l-2.8-6.2L3 12l6.2-2.8Z"/>',
    "combo": '<rect x="3" y="4" width="8" height="8" rx="2"/><rect x="13" y="12" width="8" height="8" rx="2"/><path d="m11 8 3 3"/>',
    "total": '<path d="M5 4h14v16H5zM8 9h8M8 13h8M8 17h5"/>',
    "damage": '<path d="m4 20 16-16M14 4l6 6M3 14l7 7M5 12l7 7"/>',
    "defense": '<path d="M12 2 20 5v6c0 5-3.4 8.5-8 11-4.6-2.5-8-6-8-11V5Z"/><path d="M8 12h8"/>',
    "compare": '<rect x="3" y="4" width="7" height="16" rx="1"/><rect x="14" y="4" width="7" height="16" rx="1"/><path d="M6 9h2m9 4h2"/>',
}

def _next_vector_icon(key, color="#718096", size=22):
    """Render outline SVG to a Qt icon; safely degrade when QtSvg is absent."""
    if QSvgRenderer is None or key not in _NEXT_ICON_PATHS:
        return QIcon()
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
           f'viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
           f'{_NEXT_ICON_PATHS[key]}</svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    if not renderer.isValid():
        return QIcon()
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    return QIcon(pixmap)


# ========= Embedded multi-skill extension: standalone window, one Python file =========
# This block replaces ro_skill_catalog.py, ro_skill_rotation.py and ro_skill_rotation_ui.py.
# No additional Python files are required for the *new feature*; original project imports remain.
"""Search and job-filter skill catalogs for the multi-skill RO UI.

Uses the same job selectskill / skill Code prefix rule as the original
ItemSearchApp skill selector. No Qt, pandas, or network dependencies.
"""



def _text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, float) and not math.isfinite(value):
        return ''
    result = str(value).strip()
    return '' if result.lower() in ('nan', 'none', '<na>') else result


def _skill_level(value: Any) -> int | None:
    value = _text(value)
    if not value:
        return None
    try:
        level = int(float(value))
    except (ValueError, OverflowError):
        return None
    return level if level > 0 else None


def build_rotation_catalog(
    skills: Mapping,
    jobs: Mapping,
    job_id: Any,
    *,
    job_only: bool = False,
) -> list[tuple[int, str, int]]:
    """Return skill ID/name/max-level, optionally limited to selected job.

    Default dropdown: match original single-skill selector's Code prefix and
    require a valid Slv. Global search: include ALL loaded, named skill IDs,
    including skills without a damage formula or an Slv (fallback level 1).
    Search visibility does not imply a damage formula is supported.
    """
    job = jobs.get(job_id, {}) if isinstance(jobs, Mapping) else {}
    prefixes = {
        part.strip().upper()
        for part in _text(job.get('selectskill', '')).split('/') if part.strip()
    }
    result = []
    for raw_id, info in skills.items():
        if not isinstance(info, dict):
            continue
        name = _text(info.get('Name'))
        if not name:
            continue
        try:
            sid = int(raw_id)
        except (TypeError, ValueError):
            continue
        level = _skill_level(info.get('Slv'))
        if job_only:
            code = _text(info.get('Code')).upper()
            if level is None or '_' not in code or code.split('_', 1)[0] not in prefixes:
                continue
        result.append((sid, name, level or 1))
    return sorted(result, key=lambda entry: (entry[1].casefold(), entry[0]))


def search_rotation_catalog(
    catalog: list[tuple[int, str, int]],
    skills: Mapping,
    query: str,
) -> list[tuple[int, str, int]]:
    """Search ALL skill names, internal Codes and numeric IDs by substring."""
    term = _text(query).casefold()
    if not term:
        return list(catalog)
    matches = []
    for sid, name, level in catalog:
        info = skills.get(sid, {})
        code = _text(info.get('Code')) if isinstance(info, dict) else ''
        if term in f'{name} {code} {sid}'.casefold():
            matches.append((sid, name, level))
    return matches

"""RO multiple-skill rotation scheduling (pure Python; no Qt dependencies).

All time values are integer milliseconds, including cooldown readiness.
Manual actions are sequential; A can trigger B so their individual cast,
global delay, cooldown and ASPD restrictions advance in parallel.
The next manual action observes the latest of their shared gates.

This is a deterministic simulator, not an optimizer or a claim about server ticks,
damage travel times, cast interruptions, or skill-specific hidden restrictions.
"""


MAX_EVENTS = 20000


@dataclass(frozen=True)
class RotationSkill:
    skill_id: int
    name: str
    level: int
    cast_ms: int
    gcd_ms: int
    cooldown_ms: int
    damage: float
    min_damage: float = 0.0
    enabled: bool = True
    uses_aspd: bool = True
    entry_id: int = 0
    auto_cast_target: int | None = None  # target card entry_id, not skill ID
    auto_only: bool = False             # True = never cast manually; False = manual cast observes cooldown
    motion_ms: int | None = None        # Per-skill animation reference; not a scheduling gate


@dataclass(frozen=True)
class CastEvent:
    skill_id: int
    name: str
    level: int
    start_ms: int
    cast_end_ms: int
    gcd_end_ms: int
    cooldown_end_ms: int
    aspd_end_ms: int
    damage: float
    min_damage: float
    triggered_by: int | None = None  # triggering skill ID, or None for manual cast
    motion_ms: int | None = None


@dataclass(frozen=True)
class SkillSummary:
    skill_id: int
    name: str
    level: int
    count: int
    damage_per_cast: float
    min_damage_per_cast: float
    total_damage: float
    min_total_damage: float
    share_percent: float
    manual_count: int = 0
    auto_count: int = 0


@dataclass(frozen=True)
class RotationResult:
    duration_ms: int
    mode: str
    events: List[CastEvent]
    by_skill: List[SkillSummary]
    total_damage: float
    min_total_damage: float
    dps: float
    optimality_proven: bool = False  # bounded search is not an exact global proof


def _rotation_result(skills, duration_ms, mode, events):
    total = sum(e.damage for e in events)
    min_total = sum(e.min_damage for e in events)
    summary = []
    seen = set()
    for spec in skills:
        key = (spec.skill_id, spec.level)
        if key in seen:
            continue
        seen.add(key)
        matched = [e for e in events if (e.skill_id, e.level) == key]
        count = len(matched)
        part_total = sum(e.damage for e in matched)
        min_part = sum(e.min_damage for e in matched)
        summary.append(SkillSummary(
            skill_id=spec.skill_id, name=spec.name, level=spec.level,
            count=count,
            damage_per_cast=part_total / count if count else spec.damage,
            min_damage_per_cast=min_part / count if count else spec.min_damage,
            total_damage=part_total, min_total_damage=min_part,
            share_percent=(part_total / total * 100) if total > 0 else 0.0,
            manual_count=sum(e.triggered_by is None for e in matched),
            auto_count=sum(e.triggered_by is not None for e in matched),
        ))
    return RotationResult(
        duration_ms=duration_ms, mode=mode, events=list(events), by_skill=summary,
        total_damage=total, min_total_damage=min_total,
        dps=total * 1000 / duration_ms,
    )


def _rotation_manual_ready(spec, now, ready):
    """Manual B must wait for cooldown started by either manual or auto casts.

    Automatic casts still bypass the readiness check, but update the shared
    skill cooldown tracker so subsequent *manual* casts cannot go early.
    """
    return not spec.auto_only and now >= ready.get(spec.skill_id, 0)


def _rotation_fire(primary, start, ready, by_entry, aspd_ms, duration_ms):
    """施放主動 A；若設定自詠 B，B 在 A 詠唱完成時直接觸發。

    A 須遵守自身詠唱、共延、冷卻與 ASPD；自詠 B 立即造成傷害，
    不檢查 B 是否正在冷卻，也不佔用詠唱、共延或 ASPD。
    然而自詠 B 也會啟動／延長 B 的獨立冷卻；主動施放 B 必須等待該冷卻。
    B 不會再觸發 C（單層觸發）。
    """
    if not _rotation_manual_ready(primary, start, ready):
        return None
    if start >= duration_ms:
        return None
    next_ready = dict(ready)
    cast_end = start + primary.cast_ms
    gcd_end = cast_end + primary.gcd_ms
    aspd_end = cast_end + (aspd_ms if primary.uses_aspd else 0)
    cooldown_end = cast_end + primary.cooldown_ms
    next_gate = max(cast_end, gcd_end, aspd_end)
    next_ready[primary.skill_id] = cooldown_end
    events = []
    # A 完成詠唱才計入傷害並觸發 B；超出模擬範圍則兩者都不生效。
    if cast_end <= duration_ms:
        events.append(CastEvent(
        skill_id=primary.skill_id, name=primary.name, level=primary.level,
        start_ms=start, cast_end_ms=cast_end, gcd_end_ms=gcd_end,
        cooldown_end_ms=cooldown_end, aspd_end_ms=aspd_end,
        damage=primary.damage, min_damage=primary.min_damage,
        triggered_by=None,
        motion_ms=primary.motion_ms,
        ))
    candidate = by_entry.get(primary.auto_cast_target)
    if (cast_end <= duration_ms and candidate is not None
            and candidate.skill_id != primary.skill_id):
        # 自詠瞬間生效、不佔共延／ASPD；但獨立冷卻會阻止 B 主動施放。
        # 若 B 原本仍在冷卻，較早的冷卻結束時間不能被自詠縮短。
        auto_cooldown_end = max(next_ready.get(candidate.skill_id, 0),
                                cast_end + candidate.cooldown_ms)
        next_ready[candidate.skill_id] = auto_cooldown_end
        events.append(CastEvent(
            skill_id=candidate.skill_id, name=candidate.name, level=candidate.level,
            start_ms=cast_end, cast_end_ms=cast_end, gcd_end_ms=cast_end,
            cooldown_end_ms=auto_cooldown_end, aspd_end_ms=cast_end,
            damage=candidate.damage, min_damage=candidate.min_damage,
            triggered_by=primary.skill_id,
            motion_ms=candidate.motion_ms,
        ))
    return next_gate, next_ready, tuple(events)


def _rotation_policy(manual, by_entry, ready_init, duration_ms, aspd_ms,
                     max_events, *, order=None, fixed=False):
    order = list(manual if order is None else order)
    now = 0
    ready = dict(ready_init)
    events = []
    next_fixed = 0
    while now < duration_ms:
        if fixed:
            spec = order[next_fixed % len(order)]
            next_fixed += 1
            now = max(now, ready.get(spec.skill_id, 0))
        else:
            spec = next((s for s in order if _rotation_manual_ready(s, now, ready)), None)
            if spec is None:
                now = min(ready.get(s.skill_id, 0) for s in order)
                if now >= duration_ms:
                    break
                spec = next(s for s in order if _rotation_manual_ready(s, now, ready))
        if now >= duration_ms:
            break
        outcome = _rotation_fire(spec, now, ready, by_entry, aspd_ms, duration_ms)
        if outcome is None:
            break
        now, ready, new_events = outcome
        events.extend(new_events)
        if len(events) >= max_events:
            raise ValueError(f'事件數超過 {max_events:,} 次，請縮短模擬時間。')
    return tuple(events)


def _rotation_optimize(manual, by_entry, ready_init, duration_ms, aspd_ms,
                       max_events, baseline):
    """Bounded beam search + deterministic heuristic candidates.

    This improves practical DPS and includes a possible deliberate WAIT for a
    high-value cooldown. It is NOT a mathematical guarantee of global optimum.
    The result is never worse than fixed/priority candidates tested here.
    """
    def value(events):
        return sum(e.damage for e in events)

    best = tuple(baseline)
    peak = max((s.damage + (by_entry.get(s.auto_cast_target).damage
              if s.auto_cast_target in by_entry and
              by_entry[s.auto_cast_target].skill_id != s.skill_id else 0.0)) /
              max(1, s.cast_ms + max(s.gcd_ms, aspd_ms if s.uses_aspd else 0))
              for s in manual)
    # Other plausible schedules provide good lower bounds even for long runs.
    variants = [
        sorted(manual, key=lambda s: -(s.damage + (
            by_entry[s.auto_cast_target].damage if s.auto_cast_target in by_entry else 0))),
        sorted(manual, key=lambda s: -(s.damage + (
            by_entry[s.auto_cast_target].damage if s.auto_cast_target in by_entry else 0)) /
            max(1, s.cast_ms + max(s.gcd_ms, aspd_ms if s.uses_aspd else 0))),
        sorted(manual, key=lambda s: -(s.damage + (
            by_entry[s.auto_cast_target].damage if s.auto_cast_target in by_entry else 0)) /
            max(1, s.cast_ms + max(s.gcd_ms, s.cooldown_ms, aspd_ms if s.uses_aspd else 0))),
    ]
    for ordered in variants:
        candidate = _rotation_policy(manual, by_entry, ready_init, duration_ms,
                                     aspd_ms, max_events, order=ordered)
        if value(candidate) > value(best):
            best = candidate
    # Beam on the full time window for smaller encounters. Longer simulations
    # use multiple full-horizon heuristics rather than freezing Qt for minutes.
    if duration_ms > 20_000 or len(manual) > 9:
        return best
    sorted_ids = tuple(sorted({s.skill_id for s in by_entry.values()}))
    # state: (next_start, cooldown_tuple, accumulated, event_tuple)
    initial = (0, tuple(ready_init.get(i, 0) for i in sorted_ids), 0.0, ())
    beam = [initial]
    width = 44
    best_total = value(best)
    for depth in range(min(160, max_events)):
        candidates = []
        changed = False
        for now, cd_values, total, history in beam:
            if total > best_total:
                best, best_total = history, total
            if now >= duration_ms:
                candidates.append((now, cd_values, total, history))
                continue
            ready = dict(zip(sorted_ids, cd_values))
            options = [s for s in manual if _rotation_manual_ready(s, now, ready)
                       and now + s.cast_ms <= duration_ms]
            # Consider waiting for an unready skill even if something else is
            # castable. Greedy priority often misses such cooldown alignments.
            future = sorted(set(ready.get(s.skill_id, 0) for s in manual
                                if now < ready.get(s.skill_id, 0) < duration_ms))
            for spec in options:
                outcome = _rotation_fire(spec, now, ready, by_entry, aspd_ms, duration_ms)
                if outcome is None:
                    continue
                next_time, next_ready, new_events = outcome
                if len(history) + len(new_events) >= max_events:
                    continue
                next_total = total + value(new_events)
                candidates.append((next_time,
                                   tuple(next_ready.get(i, 0) for i in sorted_ids),
                                   next_total, history + new_events))
                changed = True
            for moment in future[:3]:
                candidates.append((moment, cd_values, total, history))
                changed = True
            if not options and not future:
                candidates.append((duration_ms, cd_values, total, history))
        if not changed or not candidates:
            break
        # Deduplicate timelines by upcoming time & cooldown state; keep the
        # path yielding the most accumulated damage.
        unique = {}
        for state in candidates:
            key = state[:2]
            if key not in unique or state[2] > unique[key][2]:
                unique[key] = state
        beam = sorted(unique.values(), key=lambda state: (
            state[2] + (duration_ms - state[0]) * peak,
            state[2], -state[0]), reverse=True)[:width]
    # Finish unfinished candidate paths with a feasible greedy policy; do not
    # incorrectly score them as if the fight ended at the beam-depth boundary.
    for now, cd_values, total, history in beam:
        ready = dict(zip(sorted_ids, cd_values))
        tail = []
        # At most width short completions; bound CPU for longer high-ASPD cases.
        while now < duration_ms:
            available = [s for s in variants[1] if _rotation_manual_ready(s, now, ready)]
            if not available:
                now = min(ready.get(s.skill_id, 0) for s in manual)
                if now >= duration_ms:
                    break
                available = [s for s in variants[1] if _rotation_manual_ready(s, now, ready)]
            action = _rotation_fire(available[0], now, ready, by_entry, aspd_ms, duration_ms)
            if action is None:
                break
            now, ready, new_events = action
            tail.extend(new_events)
            if len(history) + len(tail) >= max_events:
                break
        candidate = history + tuple(tail)
        if value(candidate) > best_total:
            best, best_total = candidate, value(candidate)
    return best


def simulate_rotation(skills: Sequence[RotationSkill], *, duration_ms: int,
                      mode: str = 'priority', aspd_ms: int = 0,
                      max_events: int = MAX_EVENTS) -> RotationResult:
    """Fixed, priority, and bounded DPS-search scheduling with one-level auto-cast.

    A follows its own cast time, shared delay, ASPD and independent cooldown.
    Auto-cast B fires when A completes casting, bypassing B's cast time,
    shared delay, existing cooldown and ASPD; it starts/extends B's independent
    cooldown. Manual B cannot be cast until that timer ends. Automatic B can
    still trigger while B is cooling. There are no recursive chains (A->B->C).
    """
    if mode not in ('fixed', 'priority', 'optimal'):
        raise ValueError('施放模式必須為 fixed、priority 或 optimal。')
    if not isinstance(duration_ms, int) or not 1 <= duration_ms <= 3_600_000:
        raise ValueError('模擬時長必須介於 1 毫秒與 3600 秒。')
    if not isinstance(aspd_ms, int) or aspd_ms < 0 or max_events < 1:
        raise ValueError('ASPD / 事件數限制無效。')
    active = [s for s in skills if s.enabled]
    if not active:
        raise ValueError('請先加入至少一個技能。')
    by_entry = {}
    for index, spec in enumerate(active, 1):
        if spec.level < 1 or any(not isinstance(v, int) or v < 0
                                  for v in (spec.cast_ms, spec.gcd_ms, spec.cooldown_ms)):
            raise ValueError(f'{spec.name} 的技能等級或施放時間無效。')
        if not all(isfinite(v) and v >= 0 for v in (spec.damage, spec.min_damage)):
            raise ValueError(f'{spec.name} 的傷害必須是非負且有限的數值。')
        if spec.motion_ms is not None and (not isinstance(spec.motion_ms, int) or spec.motion_ms < 0):
            raise ValueError(f'{spec.name} 的動作間隔無效。')
        key = spec.entry_id or -index
        if key in by_entry:
            raise ValueError('技能卡片 ID 重複，無法建立自詠關係。')
        by_entry[key] = spec
    manual = [s for s in active if not s.auto_only]
    if not manual:
        raise ValueError('請至少保留一張可主動施放的技能卡片。')
    for spec in manual:
        aspd = aspd_ms if spec.uses_aspd else 0
        if spec.cast_ms + max(spec.gcd_ms, spec.cooldown_ms, aspd) == 0:
            raise ValueError(f'{spec.name} 沒有任何施放間隔，無法模擬無限次瞬發。')
    ready_init = {s.skill_id: 0 for s in active}
    # If a trigger target was removed, it silently becomes no trigger; UI also
    # clears stale target selectors on card deletion.
    if mode == 'fixed':
        events = _rotation_policy(manual, by_entry, ready_init, duration_ms,
                                  aspd_ms, max_events, fixed=True)
    else:
        events = _rotation_policy(manual, by_entry, ready_init, duration_ms,
                                  aspd_ms, max_events)
        if mode == 'optimal':
            fixed = _rotation_policy(manual, by_entry, ready_init, duration_ms,
                                     aspd_ms, max_events, fixed=True)
            if sum(e.damage for e in fixed) > sum(e.damage for e in events):
                events = fixed
            events = _rotation_optimize(manual, by_entry, ready_init, duration_ms,
                                        aspd_ms, max_events, events)
    return _rotation_result(active, duration_ms, mode, events)


"""Single-file Qt rotation interface: draggable cards, instant auto-casts, bounded DPS search.

The character's equipment, effects, ASPD and target configuration are read from
ItemSearchApp. Cards only expose a per-skill ELEMENT override; they do not
recreate manual cast/cooldown/ASPD configuration.
"""


COLORS = [
    QColor('#3385D6'), QColor('#0FAE91'), QColor('#C28C30'),
    QColor('#A767CC'), QColor('#C85A5A'), QColor('#3DA5B5'),
    QColor('#739947'), QColor('#D7794E'),
]


class PreventWheelValueChanges(QObject):
    """Ignore unintended wheel edits globally; keep popup-list scrolling usable."""
    def eventFilter(self, obj, event):
        if event.type() != QEvent.Type.Wheel:
            return False
        if isinstance(obj, (QComboBox, QAbstractSpinBox)):
            event.ignore()
            return True
        # The editable spinbox's internal QLineEdit can forward wheel to the spinbox.
        if isinstance(obj, QLineEdit) and isinstance(obj.parentWidget(), QAbstractSpinBox):
            event.ignore()
            return True
        return False


class RotationDragGrip(QLabel):
    """Only this grip starts a drag, leaving the element dropdown interactive."""
    def __init__(self, card):
        super().__init__('⠿')
        self.card = card
        self._pressed = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip('按住這裡拖曳卡片，可直接改變施放順序並自動重算')
        self.setMinimumWidth(27)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet('font-size: 21px; font-weight: bold;')

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._pressed is None or not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        if (event.position().toPoint() - self._pressed).manhattanLength() < QApplication.startDragDistance():
            return
        self._pressed = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData('application/x-ro-skill-card', b'local-reorder')
        drag.setMimeData(mime)
        pixmap = self.card.grab()
        if not pixmap.isNull():
            drag.setPixmap(pixmap)
            drag.setHotSpot(self.mapTo(self.card, event.position().toPoint()))
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseReleaseEvent(self, event):
        self._pressed = None
        super().mouseReleaseEvent(event)


class RotationSkillCard(QFrame):
    """可拖曳、依卡片數量調整高度的技能卡片（無獨立捲動）。"""
    def __init__(self, owner, skill_id, name, level, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.skill_id = int(skill_id)
        self.name = str(name)
        self.level = int(level)
        self.entry_id = owner.allocate_card_id()
        self.setObjectName('rotationSkillCard')
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet('QFrame#rotationSkillCard { border: 1px solid palette(mid); border-radius: 8px; }')
        body = QVBoxLayout(self)
        self.card_body_layout = body
        body.setContentsMargins(8, 6, 8, 6)
        body.setSpacing(3)

        # 第一排：拖曳握把、技能名稱／等級、原始與套用屬性、移除。
        head = QHBoxLayout()
        head.setSpacing(4)
        head.addWidget(RotationDragGrip(self))
        self.title = QLabel()
        self.title.setStyleSheet('font-weight: 650; font-size: 12px;')
        self.title.setMinimumWidth(0)
        head.addWidget(self.title, 2)
        self.original = QLabel()
        self.original.setMinimumWidth(0)
        self.original.setStyleSheet('font-size: 10px;')
        head.addWidget(self.original, 2)
        self.remove_button = QPushButton('×')
        self.remove_button.setFixedWidth(27)
        self.remove_button.setToolTip('移除這個技能卡片')
        self.remove_button.clicked.connect(lambda: owner.remove_card(self))
        head.addWidget(self.remove_button)
        body.addLayout(head)

        # 第二排：只設定自訂屬性／自詠關係；時間及技能等級由主程式提供。
        options = QHBoxLayout()
        options.setSpacing(4)
        self.element_label = QLabel('屬性')
        options.addWidget(self.element_label)
        self.element = QComboBox()
        self.element.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.element.setMinimumWidth(66)
        self.element.addItem('自動（技能／主程式）', None)
        for element_id, element_name in owner.host.rotation_element_catalog():
            self.element.addItem(str(element_name), int(element_id))
        self.element.setToolTip('只覆寫此技能的攻擊屬性；保留主程式角色、增傷、減傷及怪物設定。')
        options.addWidget(self.element, 3)
        self.auto_label = QLabel('自詠')
        options.addWidget(self.auto_label)
        self.auto_skill = QComboBox()
        self.auto_skill.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.auto_skill.setMinimumWidth(66)
        self.auto_skill.addItem('無', None)
        self.auto_skill.setToolTip('A 詠唱完成時自詠 B：不等待 B 冷卻，也不占 B 詠唱／共延／ASPD；但會從觸發時啟動 B 獨立冷卻，主動施放 B 須等冷卻結束。不串聯觸發。')
        options.addWidget(self.auto_skill, 3)
        self.auto_only = QCheckBox('僅自詠')
        self.auto_only.setToolTip('勾選：本技能只會被自詠觸發，仍會顯示並啟動自身冷卻。\n未勾選：可以手動施放，但必須等待本技能最近一次主動或自詠造成的冷卻結束。自詠本身仍不等待冷卻。')
        options.addWidget(self.auto_only)
        body.addLayout(options)

        motion_options = QHBoxLayout()
        self.show_motion_interval = QCheckBox('顯示動作間隔')
        self.show_motion_interval.setToolTip('勾選後顯示此技能的動作間隔設定與時間軸淡藍條；取消勾選會保留已設定的數值。')
        motion_options.addWidget(self.show_motion_interval)
        self.motion_interval = QDoubleSpinBox()
        self.motion_interval.setDecimals(3)
        self.motion_interval.setRange(-0.001, 30.0)
        self.motion_interval.setSingleStep(0.01)
        self.motion_interval.setSpecialValueText('角色 ACT12 參考')
        self.motion_interval.setSuffix(' 秒')
        self.motion_interval.setValue(-0.001)
        self.motion_interval.setVisible(False)
        self.motion_interval.setToolTip('此技能自己的動作間隔，可依實測指定。預設使用目前角色外觀 ACT12 原速參考；A 自詠 B 時讀取 B 的此欄，不沿用 A。僅顯示動畫參考，尚未加入排程限制。')
        motion_options.addWidget(self.motion_interval)
        motion_options.addStretch()
        body.addLayout(motion_options)

        self.element.currentIndexChanged.connect(owner.schedule_recalculation)
        self.auto_skill.currentIndexChanged.connect(owner.schedule_recalculation)
        self.auto_only.toggled.connect(owner.schedule_recalculation)
        self.motion_interval.valueChanged.connect(owner.schedule_recalculation)
        self.show_motion_interval.toggled.connect(self._toggle_motion_interval)
        self.auto_only.toggled.connect(lambda checked: self.auto_skill.setEnabled(not checked))
        self.refresh_display()

    def set_card_density(self, count):
        """卡片愈多愈緊湊；保留兩排操作，避免出現卡片清單捲動條。"""
        if count <= 2:
            height, inset = 99, 9
        elif count <= 4:
            height, inset = 91, 7
        elif count <= 7:
            height, inset = 83, 5
        else:
            height, inset = 76, 3
        self.card_body_layout.setContentsMargins(8, inset, 8, inset)
        self.setMinimumHeight(height + 26)
        self.updateGeometry()

    def selected_id(self):
        return self.skill_id

    def element_override(self):
        return self.element.currentData()

    def motion_interval_ms(self):
        if not self.show_motion_interval.isChecked():
            return None
        if self.motion_interval.value() >= 0:
            return round(self.motion_interval.value() * 1000)
        reference = self.owner.host.rotation_character_motion(self.owner.motion_gender.currentData())
        return reference['interval_ms'] if reference else None

    def _toggle_motion_interval(self, checked):
        self.motion_interval.setVisible(checked)
        self.owner._adjust_cards_height()
        self.owner.schedule_recalculation()

    def refresh_auto_targets(self, cards):
        previous = self.auto_skill.currentData()
        self.auto_skill.blockSignals(True)
        try:
            self.auto_skill.clear()
            self.auto_skill.addItem('無', None)
            for card in cards:
                if card is not self and card.skill_id != self.skill_id:
                    self.auto_skill.addItem(f'{card.name} Lv.{card.level}', card.entry_id)
            index = self.auto_skill.findData(previous)
            self.auto_skill.setCurrentIndex(max(index, 0))
        finally:
            self.auto_skill.blockSignals(False)

    def refresh_display(self):
        self.title.setText(f'{self.name} Lv.{self.level}')
        attribute = self.owner.host.rotation_skill_attribute(self.skill_id)
        original = attribute.get('original', '未知')
        effective = attribute.get('effective', original)
        description = f'原始：{original} / 套用：{effective}'
        self.original.setText(description)
        self.original.setToolTip(description + '\n可用「屬性」下拉選單為本卡片指定自訂攻擊屬性。')


class RotationDragArea(QFrame):
    """Drop area that rearranges QFrame cards without rebuilding their controls."""
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self._insertion = None
        self.setAcceptDrops(True)
        self.setFrameShape(QFrame.Shape.NoFrame)

    def _source_card(self, event):
        source = event.source()
        if (isinstance(source, RotationDragGrip) and
                source.card.owner is self.owner and
                source.card in self.owner.cards and
                event.mimeData().hasFormat('application/x-ro-skill-card')):
            return source.card
        return None

    def _index_at(self, y):
        return sum(y >= c.y() + c.height() / 2 for c in self.owner.cards)

    def dragEnterEvent(self, event):
        if self._source_card(event) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._source_card(event) is None:
            event.ignore()
            return
        self._insertion = self._index_at(event.position().y())
        self.update()
        event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._insertion = None
        self.update()
        event.accept()

    def dropEvent(self, event):
        card = self._source_card(event)
        if card is None:
            event.ignore()
            return
        index = self._index_at(event.position().y())
        self._insertion = None
        self.update()
        self.owner.move_card_to(card, index)
        event.acceptProposedAction()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._insertion is None:
            return
        if not self.owner.cards:
            return
        if self._insertion >= len(self.owner.cards):
            y = self.owner.cards[-1].geometry().bottom() + 3
        else:
            y = self.owner.cards[self._insertion].geometry().top() - 3
        painter = QPainter(self)
        painter.setPen(QPen(self.palette().highlight().color(), 3))
        painter.drawLine(5, int(y), max(6, self.width()-5), int(y))
        painter.end()


def rotation_motion_reference(job_key, gender, records):
    """Raw ACT12 playback reference, separate from the simulator's ASPD gate."""
    sprite = str(job_key or '').lower()
    sprite = {'elemental_master': 'elemetal_master'}.get(sprite, sprite)
    fixed_gender = {'troubadour': '남', 'trouvere': '여',
                    'shinkiro': '남', 'shiranui': '여'}
    sex = fixed_gender.get(sprite, gender)
    race = '도람족' if sprite == 'spirit_handler' else '인간족'
    path = f'data/sprite/{race}/몸통/{sex}/{sprite}_{sex}.act'
    record = next((r for r in records if r.get('path') == path), None)
    if record is None:
        return None
    action = next((a for a in record.get('actions', []) if a.get('action') == 12), None)
    if action is None:
        return None
    frames, ticks = action.get('frames'), action.get('frame_interval_ticks')
    frames = frames if isinstance(frames, list) else [frames] * 8
    ticks = ticks if isinstance(ticks, list) else [ticks] * 8
    if (len(frames) != 8 or len(ticks) != 8 or
            any(not isinstance(v, (int, float)) or not isfinite(v) or v <= 0
                for v in frames + ticks)):
        return None
    lengths = [f * t * 24 for f, t in zip(frames, ticks)]
    # A single interval is only shown when all eight directions agree.
    if len(set(lengths)) != 1:
        return None
    return {'interval_ms': round(lengths[0]), 'gender': sex,
            'frames': frames[0], 'ticks': ticks[0], 'path': path}


class RotationTimeline(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.result = None
        self.setMinimumWidth(720)
        self.setMinimumHeight(140)

    def show_result(self, result):
        self.result = result
        self.setMinimumHeight(65 + 44 * len(result.by_skill) if result else 140)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), self.palette().base().color())
        result = self.result
        if result is None:
            p.setPen(self.palette().text().color())
            p.drawText(self.rect(), Qt.AlignCenter, '模擬後在此顯示各技能施放／冷卻／共延／攻速間隔／動作間隔時間軸')
            return
        left, right, top = 210, 18, 32
        width = max(50, self.width() - left - right)
        duration = result.duration_ms
        def px(t):
            return left + (min(duration, max(0, t)) / duration) * width

        text_color = self.palette().text().color()
        grid_color = self.palette().mid().color()
        p.setPen(grid_color)
        for i in range(11):
            x = int(left + i * width / 10)
            p.drawLine(x, top - 7, x, self.height() - 12)
            p.setPen(text_color)
            p.drawText(min(self.width() - 44, max(0, x - 18)), 8, 42, 17, Qt.AlignHCenter,
                       f'{duration * i / 10000:g}s')
            p.setPen(grid_color)
        events_by_skill = defaultdict(list)
        for ev in result.events:
            events_by_skill[(ev.skill_id, ev.level)].append(ev)
        for index, spec in enumerate(result.by_skill):
            y = top + index * 44
            base = COLORS[index % len(COLORS)]
            p.setPen(text_color)
            fm = QFontMetrics(p.font())
            p.drawText(5, y + 15, fm.elidedText(spec.name, Qt.ElideRight, left - 15))
            skill_events = events_by_skill[(spec.skill_id, spec.level)]
            aspd_values = sorted({(e.aspd_end_ms - e.cast_end_ms) / 1000 for e in skill_events})
            motion_values = sorted({e.motion_ms / 1000 for e in skill_events if e.motion_ms is not None})
            def interval_text(values):
                if not values:
                    return '—'
                return f'{values[0]:.3f}' if len(values) == 1 else f'{values[0]:.3f}～{values[-1]:.3f}'
            p.save()
            small_font = p.font()
            small_font.setPointSize(8)
            p.setFont(small_font)
            detail = f'攻速 {interval_text(aspd_values)}s／動作 {interval_text(motion_values)}s'
            p.drawText(5, y + 32, QFontMetrics(small_font).elidedText(detail, Qt.ElideRight, left - 15))
            p.restore()
            p.setPen(Qt.NoPen)
            p.setBrush(self.palette().alternateBase().color())
            p.drawRoundedRect(left, y, width, 21, 2, 2)
            cooldown_color = QColor(base)
            cooldown_color.setAlpha(70)
            # Draw both delays in the skill's row; the translucent black GCD
            # remains distinguishable where it overlaps the colored cooldown.
            for end_field, color in (
                ('cooldown_end_ms', cooldown_color),
                ('gcd_end_ms', QColor(0, 0, 0, 85)),
            ):
                p.setBrush(color)
                for ev in events_by_skill[(spec.skill_id, spec.level)]:
                    # Auto casts start cooldown, but never occupy GCD or ASPD.
                    end_ms = getattr(ev, end_field)
                    if end_ms <= ev.cast_end_ms or ev.cast_end_ms >= duration:
                        continue
                    start, end = px(ev.cast_end_ms), px(end_ms)
                    p.drawRect(int(start), y + 3, max(1, int(end - start)), 15)
            for ev in events_by_skill[(spec.skill_id, spec.level)]:
                if ev.start_ms >= duration:
                    continue
                p.setBrush(base)
                start = px(ev.start_ms)
                end = px(ev.cast_end_ms)
                if ev.triggered_by is not None:
                    # Narrow bar identifies an automatic cast running in parallel.
                    if ev.cast_end_ms > ev.start_ms:
                        p.drawRoundedRect(int(start), y + 9, max(3, int(end - start)), 4, 2, 2)
                    else:
                        p.drawRect(int(start), y + 9, 3, 4)
                elif ev.cast_end_ms > ev.start_ms:
                    p.drawRoundedRect(int(start), y + 3, max(3, int(end - start)), 15, 2, 2)
                else:
                    p.drawRect(int(start), y + 2, 3, 18)
            # Touching strips below the cast row: white ASPD, then light-blue
            # motion. Motion belongs to the event's skill, including auto B.
            p.setPen(QPen(QColor('#606060'), 1))
            p.setBrush(QColor('#FFFFFF'))
            for ev in events_by_skill[(spec.skill_id, spec.level)]:
                if ev.aspd_end_ms <= ev.cast_end_ms or ev.cast_end_ms >= duration:
                    continue
                start, end = px(ev.cast_end_ms), px(ev.aspd_end_ms)
                p.drawRect(int(start), y + 18, max(1, int(end - start)), 4)
            p.setPen(QPen(QColor('#5E91B0'), 1))
            p.setBrush(QColor('#ADD8E6'))
            for ev in skill_events:
                if ev.motion_ms is None or ev.motion_ms <= 0 or ev.cast_end_ms >= duration:
                    continue
                start, end = px(ev.cast_end_ms), px(ev.cast_end_ms + ev.motion_ms)
                p.drawRect(int(start), y + 22, max(1, int(end - start)), 4)
        p.setPen(text_color)
        p.drawText(5, self.height() - 9, '實色＝施放（細條自詠）　半透明＝冷卻　黑半透明＝共延　白＝攻速間隔　淡藍＝動作間隔（參考）')
        p.end()


class MultiSkillRotationWidget(QWidget):
    """Auto-recalculating card editor; NO manual cast, cooldown or ASPD fields."""
    def __init__(self, host, parent=None):
        super().__init__(parent)
        self.host = host
        self.cards = []
        self._next_uid = 1
        self._catalog_fingerprint = None
        self._all_catalog = []
        self._job_catalog = []
        self._last_result = None
        self._refreshing = False
        self._calculating = False
        self._default_card_added = False
        self._cache = {}  # cached per-skill formulas; dragging does not recalculate damage formulas
        self._auto_timer = QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.timeout.connect(self.run_simulation)
        self.setObjectName('multiSkillRotationWindowContent')
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(9)
        heading = QLabel('多技能連段｜拖曳卡片・自詠・最高 DPS 搜尋')
        font = heading.font()
        font.setBold(True)
        font.setPointSize(max(11, font.pointSize() + 1))
        heading.setFont(font)
        outer.addWidget(heading)
        explanation = QLabel('左側拖曳卡片即刻更新；A 詠唱完成時自詠 B，自詠不檢查 B 冷卻與詠唱／共延／攻速，但會從觸發時啟動 B 的獨立冷卻，手動施放 B 必須等待。右側顯示主動／自詠傷害與總計。')
        explanation.setWordWrap(True)
        outer.addWidget(explanation)
        self.context_summary = QLabel('角色／增傷／減傷設定：待同步')
        self.context_summary.setWordWrap(True)
        self.context_summary.setObjectName('rotationContextSummary')
        self.context_summary.setStyleSheet('QLabel#rotationContextSummary { padding: 8px; border: 1px solid palette(mid); border-radius: 5px; }')
        outer.addWidget(self.context_summary)

        controls = QHBoxLayout()
        controls.addWidget(QLabel('模擬時間'))
        self.duration = QDoubleSpinBox()
        self.duration.setRange(0.1, 600.0)
        self.duration.setDecimals(1)
        self.duration.setSingleStep(1.0)
        self.duration.setValue(10.0)
        self.duration.setSuffix(' 秒')
        self.duration.setMaximumWidth(105)
        controls.addWidget(self.duration)
        controls.addWidget(QLabel('施放方式'))
        self.mode = QComboBox()
        self.mode.addItem('優先序自動施放', 'priority')
        self.mode.addItem('固定順序循環', 'fixed')
        self.mode.addItem('最高 DPS 自動排程（近似搜尋）', 'optimal')
        self.mode.setMinimumWidth(230)
        controls.addWidget(self.mode)
        controls.addWidget(QLabel('動作外觀'))
        self.motion_gender = QComboBox()
        self.motion_gender.addItem('男', '남')
        self.motion_gender.addItem('女', '여')
        controls.addWidget(self.motion_gender)
        controls.addStretch()
        refresh = QPushButton('↻ 同步角色設定')
        refresh.clicked.connect(self.refresh_from_host)
        controls.addWidget(refresh)
        outer.addLayout(controls)
        self.duration.valueChanged.connect(self.schedule_recalculation)
        self.mode.currentIndexChanged.connect(self._on_mode_changed)
        self.motion_gender.currentIndexChanged.connect(self._refresh_interval_display)
        self.motion_gender.currentIndexChanged.connect(self.schedule_recalculation)

        # Left: skill cards and drag sorting. Right: aggregated damage.
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left_col = QVBoxLayout(left)
        left_col.setContentsMargins(1, 1, 4, 1)
        left_col.setSpacing(7)
        left_col.addWidget(QLabel('① 技能卡片／拖曳順序'))
        picker = QHBoxLayout()
        self.picker = QComboBox()
        self.picker.setMinimumWidth(140)
        picker.addWidget(self.picker, 1)
        add = QPushButton('＋ 技能')
        add.clicked.connect(self.add_picker_skill)
        picker.addWidget(add)
        current = QPushButton('＋ 目前技能')
        current.clicked.connect(self.add_current_skill)
        picker.addWidget(current)
        left_col.addLayout(picker)
        self.picker_search = QLineEdit()
        self.picker_search.setPlaceholderText('搜尋全部職業技能：名稱 / Code / ID')
        self.picker_search.setClearButtonEnabled(True)
        left_col.addWidget(self.picker_search)
        self.picker_search.textChanged.connect(self._on_skill_search)
        self.cards_host = RotationDragArea(self)
        self.cards_layout = QVBoxLayout(self.cards_host)
        self.cards_layout.setSpacing(7)
        self.cards_layout.setContentsMargins(5, 5, 5, 5)
        self.cards_layout.addStretch()
        # 不建立左側 card_scroll；讓卡片清單自然增高，避免獨立內層捲軸。
        self.cards_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.cards_host.setMinimumHeight(20)
        left_col.addWidget(self.cards_host, 0)
        left_col.addStretch(1)
        left_note = QLabel('A 自詠 B 會啟動 B 的冷卻；B 未勾「僅自詠」時可手動施放，但須等最後一次主動／自詠觸發的冷卻結束。')
        left_note.setWordWrap(True)
        left_col.addWidget(left_note)
        split.addWidget(left)

        right = QWidget()
        right_col = QVBoxLayout(right)
        right_col.setContentsMargins(4, 1, 1, 1)
        right_col.setSpacing(7)
        right_col.addWidget(QLabel('② 各技能傷害／總計'))
        self.status = QLabel('新增技能後會自動重算。')
        self.status.setWordWrap(True)
        right_col.addWidget(self.status)
        self.summary = QLabel('總傷害：—    DPS：—')
        font = self.summary.font()
        font.setBold(True)
        font.setPointSize(max(15, font.pointSize() + 5))
        self.summary.setFont(font)
        self.summary.setWordWrap(True)
        right_col.addWidget(self.summary)
        self.summary_detail = QLabel('主動：— 次    自詠：— 次    合計：— 次')
        right_col.addWidget(self.summary_detail)
        self.results = QTableWidget(0, 8)
        self.results.setHorizontalHeaderLabels([
            '技能', '主動', '自詠', '合計次數', '單次傷害', '總傷害', '占比', '最低總傷害'])
        self.results.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.results.setMinimumHeight(265)
        self.results.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        right_col.addWidget(self.results, 1)
        right_note = QLabel('最高 DPS 模式以有限搜尋及多種候選排程比較，非數學上保證的全域最優。')
        right_note.setWordWrap(True)
        right_col.addWidget(right_note)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setSizes([450, 700])
        split.setMinimumHeight(365)
        self.cards_splitter = split
        self.cards_left_panel = left
        self._adjust_cards_height()
        outer.addWidget(split, 1)

        timeline_heading = QLabel('③ 技能時間軸｜實色施放、半透明冷卻、黑半透明共延；白色攻速間隔、淡藍色動作間隔')
        timeline_heading.setWordWrap(True)
        outer.addWidget(timeline_heading)
        self.interval_display = QLabel('攻速間隔：— 秒　動作間隔：— 秒')
        self.interval_display.setWordWrap(True)
        self.interval_display.setToolTip('攻速間隔沿用目前角色 ASPD。動作間隔為目前職業預設外觀 ACT12 的原速播放參考；尚未作為技能排程限制。')
        outer.addWidget(self.interval_display)
        self.timeline = RotationTimeline()
        self.timeline_scroll = QScrollArea()
        self.timeline_scroll.setWidgetResizable(True)
        self.timeline_scroll.setWidget(self.timeline)
        self.timeline_scroll.setMinimumHeight(195)
        self.timeline_scroll.setMaximumHeight(390)
        outer.addWidget(self.timeline_scroll)
        outer.addWidget(QLabel('④ 施放事件明細（前 300 筆）'))
        self.events = QTableWidget(0, 10)
        self.events.setHorizontalHeaderLabels([
            '序號', '技能', '觸發方式', '開始 s', '完成 s', '共延結束 s', '獨立冷卻結束 s', '攻速結束 s', '攻速間隔 s', '動作間隔 s（參考）'])
        self.events.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.events.setMinimumHeight(155)
        self.events.setMaximumHeight(245)
        outer.addWidget(self.events)
        note = QLabel('自詠模擬規則：A 詠唱完成時才觸發 B；A 未在模擬時間內完成詠唱就不會觸發 B。自詠不檢查 B 當下冷卻，也不佔用 B 的詠唱／共延／ASPD；每次自詠會從觸發時啟動或延長 B 的獨立冷卻，淡色區段和事件明細同步顯示。B 未勾「僅自詠」時，主動施放須等最後一次主動或自詠的冷卻結束；自詠仍可在冷卻中觸發。不遞迴觸發 C。此為設定的模擬模型，實際伺服器規則可能不同。')
        note.setWordWrap(True)
        outer.addWidget(note)
        outer.addStretch()

    def allocate_card_id(self):
        uid = self._next_uid
        self._next_uid += 1
        return uid

    def _refresh_autocast_targets(self):
        for card in self.cards:
            card.refresh_auto_targets(self.cards)
        self._adjust_cards_height()

    def _adjust_cards_height(self):
        """依卡片數量增減左側內容高度，完全不使用左側獨立捲動區。"""
        count = len(self.cards)
        for card in self.cards:
            card.set_card_density(count)
        spacing = self.cards_layout.spacing()
        margins = self.cards_layout.contentsMargins()
        # 用各張卡片的實際 sizeHint，確保高 DPI/字體縮放時也不截斷。
        card_height = sum(max(card.minimumHeight(), card.sizeHint().height()) for card in self.cards)
        needed = (card_height + max(0, count - 1) * spacing
                  + margins.top() + margins.bottom())
        self.cards_host.setMinimumHeight(max(22, needed))
        self.cards_host.updateGeometry()
        if hasattr(self, 'cards_splitter'):
            # 一次擴展整個左右欄的最小高度；不讓左欄出現第二層捲軸。
            # 畫面不足時只有最外層視窗捲動（保留右側表格的正常捲動）。
            self.cards_splitter.setMinimumHeight(max(365, needed + 175))
            self.cards_splitter.updateGeometry()

    def refresh_from_host(self, *_):
        """Copy currently active reduction/damage settings, never mutate them."""
        if self._refreshing:
            return
        self._refreshing = True
        try:
            self._cache.clear()
            self.refresh_catalog()
            base = self.host.build_core_stage17_damage_request()
            if base is None:
                self.context_summary.setText('⚠ 角色效果尚未計算完成，請先在主程式完成計算。')
            else:
                monster = base.damage.get('monster', {}) or {}
                special = base.damage.get('special', {}) or {}
                names = {
                    'wanzih': '萬字', 'poison_weak': '毒弱化', 'magic_poison': '魔力中毒',
                    'attribute_seal': '屬性烙印', 'sneak_attack': '偷襲', 'spore_attack': '孢子',
                    'dark_crow': '黑暗之鴉', 'rush_attack': '突擊', 'oleum_attack': '油',
                    'lex_aeterna': '天使之怒',
                }
                active_special = [v for k, v in names.items() if special.get(k)]
                buff_count = len(getattr(base.request, 'enabled_skill_names', []) or [])
                self.context_summary.setText(
                    f'已沿用目前角色／裝備／卡片／Buff（{buff_count} 項）／怪物／增傷減傷設定\n'
                    f'目標倍率：{monster.get("damage_multiplier_percent", 100)}%　'
                    f'亡魂減傷：{monster.get("betelgeuse_reduction_percent", 0)}%　'
                    f'DEF/RES：{monster.get("def", 0)}/{monster.get("res", 0)}　'
                    f'MDEF/MRES：{monster.get("mdef", 0)}/{monster.get("mres", 0)}\n'
                    '特殊效果：' + ('、'.join(active_special) if active_special else '未勾選')
                )
            for card in self.cards:
                card.refresh_display()
            self._renumber()
        finally:
            self._refreshing = False
        self._refresh_interval_display()
        self.schedule_recalculation()

    def _refresh_interval_display(self, *_):
        aspd_ms = self.host.rotation_aspd_interval_ms()
        reference = self.host.rotation_character_motion(self.motion_gender.currentData())
        aspd_text = '—' if aspd_ms is None else f'{aspd_ms / 1000:.3f}'
        if reference:
            sex = '男' if reference['gender'] == '남' else '女'
            motion_text = (f'{reference["interval_ms"] / 1000:.3f} 秒'
                           f'（{sex}／ACT12 {reference["frames"]:g} 張，原速參考）')
        else:
            motion_text = '— 秒（無對應動作資料）'
        self.interval_display.setText(f'攻速間隔：{aspd_text} 秒　預設動作間隔：{motion_text}\n'
                                      '動作依各技能卡片設定；A 自詠 B 使用 B 的動作間隔，淡藍條顯示在 B 行。')
        self.timeline.update()

    def refresh_catalog(self):
        all_catalog = list(self.host.rotation_skill_catalog(job_only=False))
        job_catalog = list(self.host.rotation_skill_catalog(job_only=True))
        fingerprint = (tuple(all_catalog), tuple(job_catalog))
        if fingerprint != self._catalog_fingerprint:
            self._all_catalog = all_catalog
            self._job_catalog = job_catalog
            self._catalog_fingerprint = fingerprint
            self._populate_picker()
        if not self.cards and all_catalog and not self._default_card_added:
            self._default_card_added = True
            self.add_current_skill()
        return job_catalog

    def _populate_picker(self):
        selected = self.picker.currentData()
        query = self.picker_search.text().strip()
        options = (self.host.rotation_search_skills(query) if query else self._job_catalog)
        self.picker.blockSignals(True)
        try:
            self.picker.clear()
            self.picker.addItem('請選擇技能…', None)
            for sid, name, _ in options:
                self.picker.addItem(str(name), int(sid))
            index = self.picker.findData(selected)
            self.picker.setCurrentIndex(index if index >= 1 else 0)
        finally:
            self.picker.blockSignals(False)

    def _on_skill_search(self, *_):
        self._populate_picker()
        # A search never alters any existing card, so no damage recalculation.

    def _catalog_info(self, sid):
        return next((entry for entry in self._all_catalog if int(entry[0]) == int(sid)), None)

    def add_picker_skill(self):
        sid = self.picker.currentData()
        if sid is None:
            self.status.setText('請先在選單選擇技能；搜尋可以查全職業。')
            return
        self.add_card(int(sid))
        self.picker_search.clear()

    def add_card(self, skill_id, level=None):
        if len(self.cards) >= 12:
            self.status.setText('最多可加入 12 張卡片。')
            return
        info = self._catalog_info(skill_id)
        if info is None:
            self.status.setText(f'找不到技能 ID：{skill_id}')
            return
        # Read the skill level from the existing skill catalog; main currently
        # selected skill retains the level the user entered in the main UI.
        if level is None:
            current_id, current_level = self.host.rotation_current_skill()
            level = current_level if current_id == skill_id else info[2]
        level = max(1, min(int(level), int(info[2])))
        card = RotationSkillCard(self, skill_id, info[1], level, self.cards_host)
        self.cards.append(card)
        self.cards_layout.insertWidget(len(self.cards)-1, card)
        self._renumber()
        self._refresh_autocast_targets()
        self.schedule_recalculation()

    def add_current_skill(self):
        sid, level = self.host.rotation_current_skill()
        if sid is None:
            return
        if self._catalog_fingerprint is None:
            self._all_catalog = list(self.host.rotation_skill_catalog(job_only=False))
            self._job_catalog = list(self.host.rotation_skill_catalog(job_only=True))
            self._catalog_fingerprint = (tuple(self._all_catalog), tuple(self._job_catalog))
            self._populate_picker()
        self.add_card(int(sid), level)

    def remove_card(self, card):
        if card not in self.cards:
            return
        self.cards.remove(card)
        self.cards_layout.removeWidget(card)
        card.setParent(None)
        card.deleteLater()
        self._renumber()
        self._refresh_autocast_targets()
        self.schedule_recalculation()

    def move_card_to(self, card, raw_index):
        """Move the *existing* QWidget; rebuild neither dropdown nor skill data."""
        if card not in self.cards:
            return
        old = self.cards.index(card)
        insert = min(max(0, int(raw_index)), len(self.cards))
        if insert > old:
            insert -= 1
        if insert == old:
            return
        self.cards.pop(old)
        self.cards.insert(insert, card)
        for item in self.cards:
            self.cards_layout.removeWidget(item)
        for index, item in enumerate(self.cards):
            self.cards_layout.insertWidget(index, item)
        self._renumber()
        self.schedule_recalculation(immediate=True)

    def _on_mode_changed(self, *_):
        self._renumber()
        self.schedule_recalculation()

    def _renumber(self):
        for i, card in enumerate(self.cards, start=1):
            card.title.setText(f'{i}. {card.name}  Lv.{card.level}')

    def schedule_recalculation(self, *_, immediate=False):
        if self._refreshing or self._calculating or not hasattr(self, 'status'):
            return
        if self.cards:
            self.status.setText('正在自動更新時間軸與傷害…')
            self._auto_timer.start(0 if immediate else 65)
        else:
            self._auto_timer.stop()
            self.clear_results()
            self.status.setText('請先新增技能卡片。')

    def clear_results(self, *_):
        """Compatibility with host setting updates; automatically recalculate."""
        self._cache.clear()
        if not self.cards:
            self._last_result = None
            self.results.setRowCount(0)
            self.events.setRowCount(0)
            self.timeline.show_result(None)
            self.summary.setText('總傷害：—    DPS：—')
            self.summary_detail.setText('主動：— 次    自詠：— 次    合計：— 次')
        else:
            self.schedule_recalculation()

    @staticmethod
    def _display_number(number):
        return f'{number:,.0f}' if float(number).is_integer() else f'{number:,.2f}'

    def run_simulation(self):
        if self._calculating or self._refreshing:
            return
        if not self.cards:
            self.clear_results()
            return
        if not getattr(self.host, '_workspace_startup_ready', False):
            self.status.setText('⚠ 主程式資料尚未載入完成。')
            return
        if (getattr(self.host, '_calc_running', False) or
                getattr(self.host, '_equipment_worker', None) is not None or
                (getattr(self.host, '_calc_timer', None) is not None and self.host._calc_timer.isActive())):
            self.status.setText('主程式正在更新裝備／增減傷，完成後會自動重新計算。')
            return
        self._calculating = True
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            specs = []
            for card in self.cards:
                is_auto_only = card.auto_only.isChecked()
                key = (card.skill_id, card.level, card.element_override(), is_auto_only)
                if key not in self._cache:
                    # 「僅自詠」仍需讀取實際 cooldown_ms，否則冷卻會被錯誤歸零。
                    # 自詠本身的詠唱／共延仍在 _rotation_fire 中視為瞬發。
                    timing = self.host.rotation_skill_timing(card.skill_id, card.level)
                    if not timing or not timing.get('available', False):
                        raise ValueError((timing or {}).get('error', f'{card.name} 的技能時間資料不可用'))
                    damage = self.host.rotation_skill_damage(card.skill_id, card.level,
                                                             element_override=card.element_override())
                    if not damage or not damage.get('available', False):
                        raise ValueError((damage or {}).get('error', f'{card.name} 的傷害資料不可用'))
                    self._cache[key] = (timing, damage)
                timing, damage = self._cache[key]
                specs.append(RotationSkill(
                    skill_id=card.skill_id, name=card.name, level=card.level,
                    cast_ms=int(timing['cast_ms']), gcd_ms=int(timing['gcd_ms']),
                    cooldown_ms=int(timing['cooldown_ms']),
                    damage=float(damage['damage']),
                    min_damage=float(damage.get('min_damage', damage['damage'])),
                    uses_aspd=True,
                    entry_id=card.entry_id,
                    auto_cast_target=card.auto_skill.currentData(),
                    auto_only=card.auto_only.isChecked(),
                    motion_ms=card.motion_interval_ms(),
                ))
            aspd_ms = self.host.rotation_aspd_interval_ms()
            if aspd_ms is None:
                raise ValueError('主程式尚未取得 ASPD 間隔；請先在原本的攻速欄完成計算。')
            result = simulate_rotation(
                specs, duration_ms=round(self.duration.value() * 1000),
                mode=self.mode.currentData(), aspd_ms=int(aspd_ms),
            )
            self._refresh_interval_display()
            self._show_result(result)
        except Exception as exc:
            self._last_result = None
            self.results.setRowCount(0)
            self.events.setRowCount(0)
            self.timeline.show_result(None)
            self.summary.setText('總傷害：—    DPS：—')
            self.summary_detail.setText('主動：— 次    自詠：— 次    合計：— 次')
            self.status.setText(f'⚠ 無法完成自動計算：{exc}')
        finally:
            QApplication.restoreOverrideCursor()
            self._calculating = False

    def _show_result(self, result):
        self._last_result = result
        label = '最高 DPS 候選搜尋' if result.mode == 'optimal' else '自動重排'
        self.status.setText(
            f'✓ {label}完成；{len(result.events)} 次技能效果（含自詠）。'
            + (' 此為有限搜尋結果，未保證全域最優。' if result.mode == 'optimal' else '')
        )
        manual_count = sum(e.triggered_by is None for e in result.events)
        auto_count = len(result.events) - manual_count
        self.summary.setText(
            f'總傷害：{self._display_number(result.total_damage)}    '
            f'DPS：{self._display_number(result.dps)}'
        )
        self.summary_detail.setText(
            f'主動：{manual_count:,} 次    自詠：{auto_count:,} 次    合計：{len(result.events):,} 次'
        )
        self.results.setRowCount(len(result.by_skill) + 1)
        for i, spec in enumerate(result.by_skill):
            values = [spec.name, spec.manual_count, spec.auto_count, spec.count,
                      self._display_number(spec.damage_per_cast),
                      self._display_number(spec.total_damage), f'{spec.share_percent:.1f}%',
                      self._display_number(spec.min_total_damage)]
            for j, value in enumerate(values):
                self.results.setItem(i, j, QTableWidgetItem(str(value)))
        i = len(result.by_skill)
        for j, value in enumerate([
            '總和', manual_count, auto_count, len(result.events), '—',
            self._display_number(result.total_damage),
            '100%' if result.total_damage else '0%',
            self._display_number(result.min_total_damage),
        ]):
            self.results.setItem(i, j, QTableWidgetItem(str(value)))
        self.results.resizeColumnsToContents()
        self.timeline.show_result(result)
        self.events.setRowCount(min(len(result.events), 300))
        for i, event in enumerate(result.events[:300]):
            trigger = '主動' if event.triggered_by is None else f'自詠（ID {event.triggered_by} 觸發）'
            values = [i + 1, event.name, trigger,
                      f'{event.start_ms / 1000:.3f}',
                      f'{event.cast_end_ms / 1000:.3f}',
                      f'{event.gcd_end_ms / 1000:.3f}',
                      f'{event.cooldown_end_ms / 1000:.3f}',
                      f'{event.aspd_end_ms / 1000:.3f}',
                      f'{(event.aspd_end_ms - event.cast_end_ms) / 1000:.3f}',
                      '—' if event.motion_ms is None else f'{event.motion_ms / 1000:.3f}']
            for j, value in enumerate(values):
                self.events.setItem(i, j, QTableWidgetItem(str(value)))
        self.events.resizeColumnsToContents()

class MultiSkillRotationWindow(QDialog):
    """Independent, non-modal window; uses the current ItemSearchApp as read-only host.

    Only the multi-skill plan lives here. ItemSearchApp remains the single source
    of truth for equipment, buffs, target reductions, and other damage options.
    """
    def __init__(self, host):
        super().__init__(host)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.Window)
        self.setModal(False)
        self.setWindowTitle('RO 多技能連段｜自詠／最高 DPS 搜尋｜套用目前角色設定')
        self.resize(1210, 840)
        self.setMinimumSize(880, 620)
        self.simulator = MultiSkillRotationWidget(host, self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        scroller = QScrollArea(self)
        scroller.setWidgetResizable(True)
        scroller.setWidget(self.simulator)
        outer.addWidget(scroller, 1)
        bar = QHBoxLayout()
        bar.addWidget(QLabel('注意：此視窗不修改主程式的角色、裝備、增傷或減傷設定。'))
        bar.addStretch()
        close = QPushButton('關閉視窗')
        close.clicked.connect(self.close)
        bar.addWidget(close)
        outer.addLayout(bar)

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self.parent(), '_workspace_startup_ready', False):
            self.simulator.refresh_from_host()

# ========= End of embedded multi-skill extension =========


# === 條件輸入：上方條件產生器與下方 FunctionSyntaxTextEdit 共用 ===
# syntax 保持 Lua/RO 資料原始格式，parser 端已有 if / elseif / else / end 支援。
CONDITION_VALUE_DEFS = {
    "refine_current": {"label": "當前裝備精煉值", "syntax": "GetRefineLevel(GetLocation())", "keywords": "精煉 refine"},
    "grade_current": {"label": "當前裝備階級", "syntax": "GetEquipGradeLevel(GetLocation())", "keywords": "階級 grade"},
    "armor_lv_current": {"label": "當前防具等級", "syntax": "GetEquipArmorLv(GetLocation())", "keywords": "防具等級 armor"},
    "weapon_lv_current": {"label": "當前武器等級", "syntax": "GetEquipWeaponLv(GetLocation())", "keywords": "武器等級 weapon"},
    "weapon_class_current": {"label": "當前武器類型", "syntax": "GetWeaponClass(GetLocation())", "keywords": "武器類型 weapon class"},
    "pet_relationship": {"label": "寵物親密度", "syntax": "GetPetRelationship()", "keywords": "寵物 親密度 pet"},
    "base_lv": {"label": "BaseLv", "syntax": "get(11)", "keywords": "BaseLv 基礎等級"},
    "job_lv": {"label": "JobLv", "syntax": "get(12)", "keywords": "JobLv 職業等級"},
    "job": {"label": "JOB", "syntax": "get(19)", "keywords": "職業"},
    "str": {"label": "STR", "syntax": "get(32)", "keywords": "STR"},
    "agi": {"label": "AGI", "syntax": "get(33)", "keywords": "AGI"},
    "vit": {"label": "VIT", "syntax": "get(34)", "keywords": "VIT"},
    "int": {"label": "INT", "syntax": "get(35)", "keywords": "INT"},
    "dex": {"label": "DEX", "syntax": "get(36)", "keywords": "DEX"},
    "luk": {"label": "LUK", "syntax": "get(37)", "keywords": "LUK"},
    "pow": {"label": "POW", "syntax": "get(255)", "keywords": "POW"},
    "sta": {"label": "STA", "syntax": "get(256)", "keywords": "STA"},
    "wis": {"label": "WIS", "syntax": "get(257)", "keywords": "WIS"},
    "spl": {"label": "SPL", "syntax": "get(258)", "keywords": "SPL"},
    "con": {"label": "CON", "syntax": "get(259)", "keywords": "CON"},
    "crt": {"label": "CRT", "syntax": "get(260)", "keywords": "CRT"},
    #"skill_level": {"label": "技能等級（可改技能ID）", "syntax": "GetSkillLevel(技能ID)", "keywords": "技能 skill level"},
}

CONDITION_OPERATORS = {
    "==": "等於",
    "~=": "不等於",
    ">=": "大於等於",
    "<=": "小於等於",
    ">": "大於",
    "<": "小於",
}

CONTROL_FLOW_DEFS = {
    "if": {"display": "if 條件 then", "desc": "新增 IF 條件", "template": "if 條件 then\n    \nend"},
    "elseif": {"display": "elseif 條件 then", "desc": "新增 ELSEIF 條件", "template": "elseif 條件 then"},
    "else": {"display": "else", "desc": "新增 ELSE", "template": "else"},
    "end": {"display": "end", "desc": "結束條件", "template": "end"},
}

class NoWheelComboBox(QComboBox):#忽略滾輪的下拉式選單
    def wheelEvent(self, event):
        if self.view().isVisible():
            super().wheelEvent(event)
        else:
            event.ignore()

class FunctionSyntaxTextEdit(QTextEdit):
    """函數語法輸入框：支援函數名稱與 map 參數值下拉補完。"""
    COMPLETION_DESC_SEP = "  —  "
    PARAM_DESC_SEP = " = "

    def __init__(self, parent=None):
        super().__init__(parent)
        self._completer = None
        self._completion_kind = "function"  # function | param
        self._function_defs = {}
        self._function_items = []
        self._function_insert_map = {}
        self._function_templates = {}
        self._function_search_text = {}
        self._map_registry = {}
        self._control_insert_map = {}
        self._condition_value_insert_map = {}
        self._condition_operator_insert_map = {}
        self._condition_edit_part = None  # left | operator | right

        # 中文輸入法（IME）常走 inputMethodEvent，不一定會觸發 keyPressEvent。
        # 用 textChanged / cursorPositionChanged 統一延遲刷新，讓中文提交後也會即時更新候選清單。
        self._completion_refresh_timer = QTimer(self)
        self._completion_refresh_timer.setSingleShot(True)
        self._completion_refresh_timer.setInterval(0)
        self._completion_refresh_timer.timeout.connect(self._refresh_completion_popup)
        self.textChanged.connect(self._schedule_completion_refresh)
        self.cursorPositionChanged.connect(self._schedule_completion_refresh)

        # 參數泡泡框只是視覺層，底下仍保留原本純文字語法。
        self.textChanged.connect(self.viewport().update)
        self.cursorPositionChanged.connect(self.viewport().update)

        # 避免滑鼠按下後 cursorPositionChanged 立刻把 QCompleter popup 打開，
        # 導致 popup 搶走 mouseRelease，造成第一次點擊沒有完成整欄反白。
        self._param_mouse_pressed = False
        self._param_mouse_press_pos = None

    def set_map_registry(self, maps: dict):
        """提供 map 參數補完資料來源，例如 size_map、element_map、skill_map。"""
        self._map_registry = maps or {}

    # ---------- function template ----------
    def set_function_defs(self, defs: dict):
        """
        依 function_defs 建立函數補完清單。

        功能：
        - 輸入 Add / Sub / Race 等英文片段，可列出包含該片段的函數。
        - 選取函數後，插入可解析的語法模板。
        - 若參數來自 map，例如 size_map / element_map，會自動選取該參數並顯示
          「0 = 小型」「0 = 無屬性」這類下拉補完。
        """
        self._function_defs = defs or {}
        self._function_items = []
        self._function_insert_map = {}
        self._function_templates = {}
        self._function_search_text = {}
        self._control_insert_map = {}

        for func_name, spec in self._function_defs.items():
            template = self._build_function_template(func_name, spec)
            syntax = template["syntax"]
            desc = spec.get("desc", "")

            visible_arg_labels = [
                p["name"] for p in template["params"]
                if p.get("visible", True)
            ]

            detail_parts = []
            if desc:
                detail_parts.append(desc)
            if visible_arg_labels:
                detail_parts.append("參數：" + "、".join(visible_arg_labels))

            display = (
                f"{syntax}{self.COMPLETION_DESC_SEP}{'｜'.join(detail_parts)}"
                if detail_parts else syntax
            )

            self._function_items.append(display)
            self._function_insert_map[display] = func_name
            self._function_templates[func_name] = template
            self._function_search_text[display] = self._normalize_search_text(
                " ".join([
                    func_name,
                    syntax,
                    desc or "",
                    " ".join(visible_arg_labels),
                ])
            )

        # 控制流程與函數共用同一個 QCompleter，但插入方式分開處理。
        for keyword, spec in CONTROL_FLOW_DEFS.items():
            display = f"{spec['display']}{self.COMPLETION_DESC_SEP}{spec['desc']}"
            self._function_items.append(display)
            self._control_insert_map[display] = keyword
            self._function_search_text[display] = self._normalize_search_text(
                f"{keyword} {spec['display']} {spec['desc']} 條件"
            )

        # Python 使用者常打 elif；UI 接受它，但正式輸出一律轉成 Lua 的 elseif。
        elif_display = f"elif 條件 then{self.COMPLETION_DESC_SEP}ELSEIF 輸入別名"
        self._function_items.append(elif_display)
        self._control_insert_map[elif_display] = "elseif"
        self._function_search_text[elif_display] = self._normalize_search_text(
            "elif elseif 其他條件 ELSEIF 輸入別名"
        )

        self._function_items.sort(key=str.lower)

        # 有些內容可能在 function_defs 設定前就已經載入。
        # 現在 defs 已完整，立刻把舊的完整語法轉成 UI 精簡格式，
        # 所有固定值都保留在畫面文字中。
        raw_display_text = super().toPlainText()
        compact_text = self._rewrite_hidden_args(raw_display_text, compact=True)
        if compact_text != raw_display_text:
            super().setPlainText(compact_text)

    def _is_hidden_arg(self, arg: dict) -> bool:
        # 現在所有正式語法參數都保留在文字中，不再從 UI 隱藏。
        return False

    def _is_no_bubble_arg(self, arg: dict) -> bool:
        # 「無意義」參數仍顯示實際值，但不要畫成泡泡輸入框。
        return arg.get("name") == "無意義"

    def _is_fixed_visible_arg(self, arg: dict) -> bool:
        """有意義、要顯示，但值固定不可修改的參數。"""
        return arg.get("name") == "目標" and str(arg.get("map", "")) == "unit_map"

    def _hidden_arg_value(self, arg: dict) -> str:
        """與 on_function_changed / on_generate 的固定參數規則保持一致。"""
        map_name = str(arg.get("map", ""))
        if map_name == "unit_map":
            return "1"
        if map_name.isdigit():
            return map_name
        return "0"

    def _arg_placeholder(self, arg: dict) -> str:
        # 數字 map 代表固定值，例如 {"name": "無意義", "map": "1"}。
        # 文字要正常顯示 1，只是不替它畫泡泡。
        map_name = str(arg.get("map", ""))
        if map_name.isdigit():
            return map_name

        # 「目標」是有意義但固定的正式參數：UI 顯示實際固定值 1。
        if self._is_fixed_visible_arg(arg):
            return self._hidden_arg_value(arg)

        # 數值型參數不要開下拉式選單；模板直接顯示 n，讓使用者自行改成數字/公式。
        if arg.get("type") == "value":
            return "n"
        if arg.get("type") == "var_select":
            return arg.get("name", "變數")
        if "map" in arg:
            return arg.get("name", arg.get("map", "參數"))
        return arg.get("name", "參數")

    def _build_function_template(self, func_name: str, spec: dict) -> dict:
        args = spec.get("args", []) or []
        tokens = []
        param_meta = []

        # 所有參數文字都保留；「無意義」參數只是不畫泡泡框。
        for actual_index, arg in enumerate(args):
            if self._is_hidden_arg(arg):
                continue

            token = self._arg_placeholder(arg)
            tokens.append(token)
            param_meta.append({
                "index": actual_index,
                "display_index": len(param_meta),
                "name": arg.get("name", token),
                "map": arg.get("map"),
                "type": arg.get("type"),
                "visible": True,
                "token": token,
                "start": None,
                "end": None,
            })

        syntax = f"{func_name}({', '.join(tokens)})"

        # 計算每個可見參數在畫面語法中的相對位置。
        offset = len(func_name) + 1
        for i, meta in enumerate(param_meta):
            token = tokens[i]
            meta["start"] = offset
            meta["end"] = offset + len(token)
            offset += len(token)
            if i < len(tokens) - 1:
                offset += 2  # comma + space

        return {"syntax": syntax, "params": param_meta}

    def _args_for_display_call(self, func_name: str, arg_count: int):
        """
        依目前畫面上的參數數量判斷它是：
        - 新版精簡格式：隱藏固定參數
        - 舊版完整格式：仍包含固定參數

        這讓舊文字貼進來時也不會把參數對錯欄。
        """
        all_args = self._function_defs.get(func_name, {}).get("args", []) or []
        visible_args = [arg for arg in all_args if not self._is_hidden_arg(arg)]

        if len(all_args) != len(visible_args) and arg_count == len(all_args):
            return all_args
        return visible_args

    def _rewrite_hidden_args(self, text: str, *, compact: bool) -> str:
        """
        目前不再隱藏任何參數文字；保留此函式只為相容舊流程。
        """
        if not text or not getattr(self, "_function_defs", None):
            return str(text or "")

        pattern = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(")
        lines = str(text).splitlines(keepends=True)
        rewritten_lines = []

        for line in lines:
            pos = 0
            out = []

            while pos < len(line):
                match = pattern.search(line, pos)
                if not match:
                    out.append(line[pos:])
                    break

                func_name = match.group(1)
                if func_name not in self._function_defs:
                    out.append(line[pos:match.end()])
                    pos = match.end()
                    continue

                open_pos = match.end() - 1
                close_pos = self._matching_close_paren(line, open_pos)
                if close_pos is None:
                    out.append(line[pos:])
                    break

                ranges = self._split_top_level_arg_ranges(line, open_pos + 1, close_pos)
                values = [line[s:e].strip() for s, e in ranges]

                # Func() 會被切成一個空參數，先正規化成空陣列。
                if len(values) == 1 and values[0] == "":
                    values = []

                all_args = self._function_defs.get(func_name, {}).get("args", []) or []
                visible_args = [arg for arg in all_args if not self._is_hidden_arg(arg)]
                has_hidden = len(all_args) != len(visible_args)

                replacement = None

                if has_hidden and compact and len(values) == len(all_args):
                    compact_values = [
                        value
                        for arg, value in zip(all_args, values)
                        if not self._is_hidden_arg(arg)
                    ]
                    replacement = ", ".join(compact_values)

                elif has_hidden and not compact and len(values) == len(visible_args):
                    expanded_values = []
                    visible_index = 0

                    for arg in all_args:
                        if self._is_hidden_arg(arg):
                            expanded_values.append(self._hidden_arg_value(arg))
                        else:
                            if visible_index < len(values):
                                expanded_values.append(values[visible_index])
                            else:
                                expanded_values.append("")
                            visible_index += 1

                    replacement = ", ".join(expanded_values)

                out.append(line[pos:open_pos + 1])

                if replacement is None:
                    out.append(line[open_pos + 1:close_pos])
                else:
                    out.append(replacement)

                out.append(")")
                pos = close_pos + 1

            rewritten_lines.append("".join(out))

        return "".join(rewritten_lines)

    def toPlainText(self):
        """
        對程式其他地方仍回傳完整可解析語法。
        所有參數文字都會保留；「無意義」只是不畫泡泡框。
        """
        display_text = super().toPlainText()
        return self._rewrite_hidden_args(display_text, compact=False)

    def setPlainText(self, text):
        """載入舊的完整語法時，自動轉成不顯示固定參數的 UI 格式。"""
        display_text = self._rewrite_hidden_args(str(text or ""), compact=True)
        super().setPlainText(display_text)

    def insertFromMimeData(self, source):
        """貼上舊語法時也自動隱藏固定/無意義參數。"""
        if source is not None and source.hasText():
            cursor = self.textCursor()
            cursor.insertText(self._rewrite_hidden_args(source.text(), compact=True))
            self.setTextCursor(cursor)
            return
        super().insertFromMimeData(source)

    # ---------- search helpers ----------
    def _normalize_search_text(self, text: str) -> str:
        """搜尋用正規化：讓英文、數字、中文、全形符號都可比對。"""
        return (
            str(text or "")
            .casefold()
            .replace("％", "%")
            .replace("．", ".")
            .replace("　", " ")
            .strip()
        )

    def _filter_completion_items(self, items, prefix: str, search_text_map=None):
        """手動過濾項目，避免 QCompleter 只對字首或英文數字表現正常。"""
        keyword = self._normalize_search_text(prefix)
        if not keyword:
            return list(items)

        filtered = []
        for item in items:
            haystack = (search_text_map or {}).get(item)
            if haystack is None:
                haystack = self._normalize_search_text(item)
            if keyword in haystack:
                filtered.append(item)
        return filtered

    # ---------- generic completer helpers ----------
    def _new_completer(self, items):
        completer = QCompleter(items, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QCompleter.PopupCompletion)
        completer.setWidget(self)
        completer.activated[str].connect(self.insert_completion)
        return completer

    def _hide_and_dispose_completer(self):
        """每次重建 completer 前先把舊 popup 關掉，避免多個下拉視窗殘留。"""
        if not self._completer:
            return

        try:
            popup = self._completer.popup()
            if popup:
                popup.hide()
                popup.close()
        except Exception:
            pass

        try:
            self._completer.activated[str].disconnect(self.insert_completion)
        except Exception:
            pass

        try:
            self._completer.setWidget(None)
            self._completer.deleteLater()
        except Exception:
            pass

        self._completer = None

    def _hide_completion_popup(self):
        if not self._completer:
            return
        try:
            popup = self._completer.popup()
            if popup:
                popup.hide()
                popup.close()
        except Exception:
            pass

    def _set_completer(self, items, kind: str, prefix: str):
        # 之前每輸入一個字母都 new 一個 QCompleter，舊 popup 沒被關閉就會殘留。
        # 所以這裡一定先關掉並釋放舊 completer，再建立新的。
        self._hide_and_dispose_completer()

        self._completion_kind = kind
        self._completer = self._new_completer(items)
        # 中文搜尋與「中文描述」搜尋已在呼叫端手動過濾；
        # 這裡固定清空 prefix，只負責顯示已過濾後的清單。
        self._completer.setCompletionPrefix("")

        if self._completer.completionModel().rowCount() == 0:
            self._hide_completion_popup()
            return

        self._completer.popup().setCurrentIndex(
            self._completer.completionModel().index(0, 0)
        )

        rect = self.cursorRect()
        rect.setWidth(
            self._completer.popup().sizeHintForColumn(0)
            + self._completer.popup().verticalScrollBar().sizeHint().width()
        )
        self._completer.complete(rect)

    def text_under_cursor(self):
        """取得游標前方正在輸入的關鍵字；支援中文，不只限英文 WordUnderCursor。"""
        cursor = self.textCursor()
        if cursor.hasSelection():
            return cursor.selectedText().replace("\u2029", "").strip()

        block_text = cursor.block().text()
        left_text = block_text[:cursor.positionInBlock()]
        # 抓取目前正在輸入的 token：排除空白與 Lua 參數分隔符即可。
        # 這比只列英文/數字更穩，中文、日文、韓文、技能名稱中的特殊字元都能參與搜尋。
        match = re.search(r"[^\s,()\[\]{};]+$", left_text)
        return match.group(0) if match else ""

    def _replace_current_token(self, insert_text: str):
        cursor = self.textCursor()
        if cursor.hasSelection():
            cursor.insertText(insert_text)
            self.setTextCursor(cursor)
            return

        prefix = self.text_under_cursor()
        cursor.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, len(prefix))
        cursor.insertText(insert_text)
        self.setTextCursor(cursor)

    def _select_next_function_argument(self):
        """After committing a map value, select the following argument."""
        context = self._current_function_context()
        if not context:
            return

        cursor = self.textCursor()
        block = cursor.block()
        block_text = block.text()
        candidates = list(re.finditer(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", block_text))
        match = next(
            (m for m in reversed(candidates) if m.group(1) == context["func_name"]
             and m.end() - 1 < cursor.positionInBlock()),
            None,
        )
        if match is None:
            return

        ranges = self._split_top_level_arg_ranges(
            block_text, match.end(), self._matching_close_paren(block_text, match.end() - 1) or len(block_text)
        )
        next_index = context["arg_index"] + 1
        if next_index >= len(ranges):
            return

        start, end = ranges[next_index]
        while start < end and block_text[start].isspace():
            start += 1
        while end > start and block_text[end - 1].isspace():
            end -= 1
        if start >= end:
            return

        next_cursor = QTextCursor(self.document())
        next_cursor.setPosition(block.position() + start)
        next_cursor.setPosition(block.position() + end, QTextCursor.KeepAnchor)
        self.setTextCursor(next_cursor)
        QTimer.singleShot(0, self._show_param_completion_if_available)

    # ---------- parameter context ----------
    def _lookup_map(self, map_name: str):
        """依名稱取得 map；優先使用主程式傳入的 registry，再退回 globals。"""
        if not map_name or str(map_name).isdigit():
            return {}

        value_map = self._map_registry.get(map_name)
        if value_map is None:
            value_map = globals().get(map_name, {})

        # 若編輯期間技能 map 尚未更新，嘗試從已載入的 skill_df 補回。
        if map_name == "skill_map" and not value_map:
            df = globals().get("skill_df")
            try:
                if df is not None and not df.empty and "ID" in df.columns and "Name" in df.columns:
                    value_map = dict(zip(df["ID"], df["Name"]))
            except Exception:
                pass

        return value_map if isinstance(value_map, dict) else {}

    def _skill_extra_text(self, skill_id):
        """技能補完除了中文名稱，也把 Code 等欄位放進搜尋字串。"""
        skill_all = self._lookup_map("skill_map_all")
        row = None
        for key in (skill_id, str(skill_id)):
            try:
                if key in skill_all:
                    row = skill_all.get(key)
                    break
            except Exception:
                pass
        if row is None:
            try:
                int_key = int(skill_id)
                row = skill_all.get(int_key)
            except Exception:
                row = None

        if isinstance(row, dict):
            parts = []
            for field in ("Code", "SkillCode", "SkillNameCode", "Name"):
                val = row.get(field)
                if val:
                    parts.append(str(val))
            return " ".join(parts)
        return ""

    def _map_items_with_search(self, map_name: str):
        """回傳 (顯示清單, 搜尋文字表)。顯示可讀，插入仍只插入等號前的數值。"""
        value_map = self._lookup_map(map_name)
        if not value_map:
            return [], {}

        items = list(value_map.items())
        if map_name in ("effect_map", "skill_map"):
            items = sorted(items, key=lambda item: str(item[1]))

        display_items = []
        search_text = {}
        for k, v in items:
            if map_name == "skill_map":
                extra = self._skill_extra_text(k)
                display = f"{k}{self.PARAM_DESC_SEP}{v}"
                # 若有技能 Code，顯示在後方，也納入搜尋；插入時仍只會取等號前的 ID。
                code = extra.split()[0] if extra else ""
                if code and code != str(v):
                    display = f"{display} ({code})"
                search_text[display] = self._normalize_search_text(f"{k} {v} {extra}")
            else:
                display = f"{k}{self.PARAM_DESC_SEP}{v}"
                search_text[display] = self._normalize_search_text(f"{k} {v}")
            display_items.append(display)

        return display_items, search_text

    def _map_items(self, map_name: str):
        # 保留舊呼叫介面：只需要知道是否有候選項時使用。
        return self._map_items_with_search(map_name)[0]

    def _current_function_context(self):
        """回傳目前游標所在的 function 與可見參數 context。"""
        cursor = self.textCursor()
        block_text = cursor.block().text()
        pos = cursor.positionInBlock()
        left_text = block_text[:pos]

        candidates = list(re.finditer(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", left_text))
        if not candidates:
            return None

        match = None
        func_name = None
        for candidate in reversed(candidates):
            name = candidate.group(1)
            if name in self._function_defs:
                match = candidate
                func_name = name
                break

        if match is None:
            return None

        open_pos = match.end() - 1
        close_pos = self._matching_close_paren(block_text, open_pos)
        if close_pos is None:
            close_pos = len(block_text)

        if not (open_pos < pos <= close_pos):
            return None

        ranges = self._split_top_level_arg_ranges(block_text, open_pos + 1, close_pos)
        if len(ranges) == 1:
            s, e = ranges[0]
            if not block_text[s:e].strip():
                ranges = []

        if not ranges:
            return None

        arg_defs = self._args_for_display_call(func_name, len(ranges))

        target_index = None
        current_arg_text = ""

        for i, (start, end) in enumerate(ranges):
            raw_start, raw_end = start, end

            while start < end and block_text[start].isspace():
                start += 1
            while end > start and block_text[end - 1].isspace():
                end -= 1

            # 逗號後面的空白也視為下一個欄位，方便剛點進去就能判斷。
            if raw_start <= pos <= raw_end:
                target_index = i
                current_arg_text = block_text[start:end].strip()
                break

        if target_index is None or target_index >= len(arg_defs):
            return None

        arg = arg_defs[target_index]
        if self._is_hidden_arg(arg):
            return None

        return {
            "func_name": func_name,
            "arg_index": target_index,
            "arg": arg,
            "current_arg_text": current_arg_text,
        }

    def _show_param_completion_if_available(self):
        context = self._current_function_context()
        if not context:
            return False

        arg = context["arg"]

        # 固定且有意義的參數（例如目標=1）顯示在畫面上，
        # 但不允許用下拉選單改成其他值。
        if self._is_fixed_visible_arg(arg):
            self._hide_completion_popup()
            return True

        # 數值型參數只保留 n 佔位，不顯示任何下拉式選單，
        # 也不要掉回函數名稱補完，避免在 n/數值位置彈出無關候選。
        if arg.get("type") == "value":
            self._hide_completion_popup()
            return True

        map_name = arg.get("map")
        items, search_text_map = self._map_items_with_search(map_name)
        if not items:
            # We are already inside a known function argument. Keep function
            # name completion from treating the argument text as a new call.
            self._hide_completion_popup()
            return True

        cursor = self.textCursor()
        prefix = self.text_under_cursor().strip()
        placeholder = arg.get("name", "").strip()

        # 只要整個參數目前是被選取狀態（例如滑鼠點進欄位後自動全選），
        # 就顯示完整 map 清單；開始輸入後 selection 會被取代，再依新文字過濾。
        if cursor.hasSelection() or prefix == placeholder:
            prefix = ""

        filtered_items = self._filter_completion_items(items, prefix, search_text_map)
        if not filtered_items:
            self._hide_completion_popup()
            return True

        self._set_completer(filtered_items, "param", prefix)
        return True

    # ---------- condition / control-flow completion ----------
    def _condition_completion_items(self):
        items = []
        search_text = {}
        self._condition_value_insert_map = {}
        for spec in CONDITION_VALUE_DEFS.values():
            display = f"{spec['syntax']}{self.COMPLETION_DESC_SEP}{spec['label']}"
            items.append(display)
            self._condition_value_insert_map[display] = spec["syntax"]
            search_text[display] = self._normalize_search_text(
                f"{spec['syntax']} {spec['label']} {spec.get('keywords', '')}"
            )
        return items, search_text

    def _condition_operator_items(self):
        items = []
        search_text = {}
        self._condition_operator_insert_map = {}
        for op, label in CONDITION_OPERATORS.items():
            display = f"{op}{self.COMPLETION_DESC_SEP}{label}"
            items.append(display)
            self._condition_operator_insert_map[display] = op
            search_text[display] = self._normalize_search_text(f"{op} {label}")
        return items, search_text

    def _condition_parts_from_line(self, block_text: str):
        """解析單行 if/elseif，回傳條件左右值/運算子的文字範圍。"""
        m = re.match(r"^(\s*)(if|elseif|elif)\b", block_text)
        if not m:
            return None

        keyword_end = m.end()
        # 只有剛打完 `if` 時，先保留控制流程補完；輸入空白後才進條件補完。
        if keyword_end >= len(block_text):
            return None
        if not block_text[keyword_end].isspace():
            return None

        tail = block_text[keyword_end:]
        then_m = re.search(r"\s+then\b", tail)
        cond_end = keyword_end + then_m.start() if then_m else len(block_text)
        raw_condition_end = cond_end
        cond_start = keyword_end
        while cond_start < cond_end and block_text[cond_start].isspace():
            cond_start += 1
        while cond_end > cond_start and block_text[cond_end - 1].isspace():
            cond_end -= 1

        ctx = {
            "keyword": "elseif" if m.group(2) == "elif" else m.group(2),
            "keyword_end": keyword_end,
            "condition_start": cond_start,
            "condition_end": cond_end,
            "raw_condition_end": raw_condition_end,
            "condition_text": block_text[cond_start:cond_end],
            "left": None,
            "operator": None,
            "right": None,
        }

        if cond_start >= cond_end:
            return ctx

        text = block_text[cond_start:cond_end]
        quote = None
        escaped = False
        depth = 0
        op_info = None
        operators = (">=", "<=", "==", "~=", ">", "<")
        i = 0
        while i < len(text):
            ch = text[i]
            if quote is not None:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == quote:
                    quote = None
                i += 1
                continue
            if ch in ("'", '"'):
                quote = ch
                i += 1
                continue
            if ch in "([{":
                depth += 1
                i += 1
                continue
            if ch in ")]}" and depth > 0:
                depth -= 1
                i += 1
                continue
            if depth == 0:
                for op in operators:
                    if text.startswith(op, i):
                        op_info = (i, i + len(op), op)
                        break
                if op_info:
                    break
            i += 1

        def trim_range(start, end):
            while start < end and block_text[start].isspace():
                start += 1
            while end > start and block_text[end - 1].isspace():
                end -= 1
            return (start, end) if start < end else None

        if op_info:
            op_s, op_e, op = op_info
            abs_op_s = cond_start + op_s
            abs_op_e = cond_start + op_e
            ctx["left"] = trim_range(cond_start, abs_op_s)
            ctx["operator"] = (abs_op_s, abs_op_e)
            ctx["right"] = trim_range(abs_op_e, cond_end)
            ctx["operator_text"] = op
        else:
            ctx["left"] = trim_range(cond_start, cond_end)

        return ctx

    def _current_condition_context(self):
        cursor = self.textCursor()
        block_text = cursor.block().text()
        pos = cursor.positionInBlock()
        ctx = self._condition_parts_from_line(block_text)
        if not ctx:
            return None
        # 游標必須位於 if/elseif 的條件區；then 後面不接管函數補完。
        if pos < ctx["keyword_end"] or pos > max(ctx.get("raw_condition_end", ctx["condition_end"]), ctx["keyword_end"] + 1):
            return None
        ctx["cursor_pos"] = pos
        ctx["block_text"] = block_text
        return ctx

    def _condition_part_at_cursor(self, ctx):
        cursor = self.textCursor()
        block_base = cursor.block().position()
        sel_start = cursor.selectionStart() - block_base
        sel_end = cursor.selectionEnd() - block_base
        pos = cursor.positionInBlock()

        for part in ("left", "operator", "right"):
            rng = ctx.get(part)
            if not rng:
                continue
            start, end = rng
            if cursor.hasSelection() and sel_start == start and sel_end == end:
                return part
            if start <= pos <= end:
                return part
        return None

    def _show_condition_completion_if_available(self):
        ctx = self._current_condition_context()
        if not ctx:
            self._condition_edit_part = None
            return False

        cursor = self.textCursor()
        part = self._condition_edit_part or self._condition_part_at_cursor(ctx)
        condition_text = ctx.get("condition_text", "").strip()

        # 點擊/選取右值時只讓使用者直接輸入，不要掉回函數名稱補完。
        if part == "right":
            self._hide_completion_popup()
            return True

        if part == "operator":
            items, search_text = self._condition_operator_items()
            prefix = "" if cursor.hasSelection() else self.text_under_cursor().strip()
            filtered = self._filter_completion_items(items, prefix, search_text)
            if filtered:
                self._set_completer(filtered, "condition_operator", prefix)
            else:
                self._hide_completion_popup()
            return True

        known_syntax = {spec["syntax"] for spec in CONDITION_VALUE_DEFS.values()}

        # 尚未輸入條件，或正在編輯左值/「條件」placeholder -> 顯示條件來源。
        if (
            not condition_text
            or condition_text == "條件"
            or part == "left" and (cursor.hasSelection() or condition_text not in known_syntax)
            or self._condition_edit_part == "left"
        ):
            items, search_text = self._condition_completion_items()
            if cursor.hasSelection() or condition_text == "條件":
                prefix = ""
            else:
                prefix = self.text_under_cursor().strip() or condition_text
            filtered = self._filter_completion_items(items, prefix, search_text)
            if filtered:
                self._set_completer(filtered, "condition_value", prefix)
            else:
                self._hide_completion_popup()
            return True

        # 左值完整後，自動提示比較運算子。
        if not ctx.get("operator") and condition_text in known_syntax:
            items, search_text = self._condition_operator_items()
            self._set_completer(items, "condition_operator", "")
            return True

        # 已經進入 if/elseif 條件列時，不要顯示一般函數名稱補完。
        self._hide_completion_popup()
        return True

    def _iter_condition_bubble_ranges(self, block_text: str):
        """條件式的左值 / 比較符號 / 右值各自畫一個泡泡。"""
        ctx = self._condition_parts_from_line(block_text)
        if not ctx:
            return
        for part in ("left", "operator", "right"):
            rng = ctx.get(part)
            if rng:
                yield rng[0], rng[1], part

    def _select_condition_at_cursor(self, source_cursor=None):
        cursor = QTextCursor(source_cursor) if source_cursor is not None else self.textCursor()
        block_text = cursor.block().text()
        pos = cursor.positionInBlock()
        ctx = self._condition_parts_from_line(block_text)
        if not ctx:
            return False

        for part in ("left", "operator", "right"):
            rng = ctx.get(part)
            if not rng:
                continue
            start, end = rng
            if not (start <= pos <= end):
                continue
            block_base = cursor.block().position()
            select_cursor = QTextCursor(cursor)
            select_cursor.setPosition(block_base + start)
            select_cursor.setPosition(block_base + end, QTextCursor.KeepAnchor)
            self._condition_edit_part = part
            self.setTextCursor(select_cursor)
            QTimer.singleShot(0, self._show_condition_completion_if_available)
            self.viewport().update()
            return True
        return False

    def insert_control_block(self, keyword: str, condition: str = "條件"):
        """上方條件產生器與下方 completer 共用的控制流程插入方法。"""
        keyword = str(keyword or "").strip().lower()
        if keyword not in CONTROL_FLOW_DEFS:
            return

        cursor = self.textCursor()
        block_text = cursor.block().text()
        indent = re.match(r"\s*", block_text).group(0)

        # 若游標在現有文字中間，先換行，避免把 if 黏到函數後面。
        prefix_text = block_text[:cursor.positionInBlock()]
        need_leading_newline = bool(prefix_text.strip())

        # 如果是在既有 `... then` 後面新增 IF，視為巢狀 IF：
        # 保留 then，並自動多縮排一層。
        insert_indent = indent
        if keyword == "if" and re.search(r"\bthen\s*$", prefix_text, re.IGNORECASE):
            insert_indent = indent + "    "

        if keyword == "if":
            body_indent = insert_indent + "    "
            text = f"if {condition} then\n{body_indent}\n{insert_indent}end"
        elif keyword == "elseif":
            text = f"elseif {condition} then"
        else:
            text = keyword

        if need_leading_newline:
            text = "\n" + insert_indent + text

        inserted_start = cursor.position()
        cursor.insertText(text)
        self.setTextCursor(cursor)
        self._hide_completion_popup()

        # placeholder 模式：選取「條件」，立刻開條件來源候選。
        if condition == "條件" and keyword in ("if", "elseif"):
            doc_text = self.document().toPlainText()
            search_from = inserted_start
            cond_pos = doc_text.find("條件", search_from)
            if cond_pos >= 0:
                sel = self.textCursor()
                sel.setPosition(cond_pos)
                sel.setPosition(cond_pos + len("條件"), QTextCursor.KeepAnchor)
                self._condition_edit_part = "left"
                self.setTextCursor(sel)
                QTimer.singleShot(0, self._show_condition_completion_if_available)
                return

        # 上方直接產生完整 IF 時，把游標放到 then 下一行，方便繼續輸入函數。
        if keyword == "if" and condition != "條件":
            doc_text = self.document().toPlainText()
            target = doc_text.find("\n" + insert_indent + "    ", inserted_start)
            if target >= 0:
                c = self.textCursor()
                c.setPosition(target + 1 + len(insert_indent) + 4)
                self.setTextCursor(c)

    def _show_function_completion_if_available(self):
        prefix = self.text_under_cursor().strip()
        if len(prefix) < 1 or not self._function_items:
            self._hide_completion_popup()
            return False

        filtered_items = self._filter_completion_items(
            self._function_items,
            prefix,
            self._function_search_text,
        )
        if not filtered_items:
            self._hide_completion_popup()
            return False

        self._set_completer(filtered_items, "function", prefix)
        return True

    def _select_first_map_parameter(self, func_name: str, inserted_start: int):
        template = self._function_templates.get(func_name)
        if not template:
            return

        for meta in template.get("params", []):
            if not meta.get("visible", True):
                continue
            if self._map_items(meta.get("map")):
                cursor = self.textCursor()
                cursor.setPosition(inserted_start + meta["start"])
                cursor.setPosition(inserted_start + meta["end"], QTextCursor.KeepAnchor)
                self.setTextCursor(cursor)
                QTimer.singleShot(0, self._show_param_completion_if_available)
                return

    def _select_argument_at_cursor(self, source_cursor=None):
        """點進函數參數時，一次點擊就選取整個可見參數。"""
        cursor = QTextCursor(source_cursor) if source_cursor is not None else self.textCursor()

        block_text = cursor.block().text()
        pos = cursor.positionInBlock()
        left_text = block_text[:pos]

        candidates = list(re.finditer(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", left_text))
        if not candidates:
            return False

        match = None
        func_name = None
        for candidate in reversed(candidates):
            name = candidate.group(1)
            if name in self._function_defs:
                match = candidate
                func_name = name
                break

        if match is None:
            return False

        open_pos = match.end() - 1
        close_pos = self._matching_close_paren(block_text, open_pos)
        if close_pos is None:
            close_pos = len(block_text)

        if not (open_pos < pos <= close_pos):
            return False

        ranges = self._split_top_level_arg_ranges(block_text, open_pos + 1, close_pos)
        if len(ranges) == 1:
            s, e = ranges[0]
            if not block_text[s:e].strip():
                return False

        arg_defs = self._args_for_display_call(func_name, len(ranges))

        for arg_index, (start, end) in enumerate(ranges):
            raw_start, raw_end = start, end

            while start < end and block_text[start].isspace():
                start += 1
            while end > start and block_text[end - 1].isspace():
                end -= 1

            if start >= end:
                continue

            # 點文字本身，或點到該參數左右緊鄰的空白，都視為同一個泡泡。
            if not (raw_start <= pos <= raw_end):
                continue

            if arg_index >= len(arg_defs):
                return False

            arg = arg_defs[arg_index]
            if self._is_hidden_arg(arg):
                return False

            # 「無意義」欄位只保留普通文字，不畫泡泡、也不做整欄反白。
            if self._is_no_bubble_arg(arg):
                self._hide_completion_popup()
                self.viewport().update()
                return True

            # 固定 1 要顯示，但不是可修改輸入欄。
            if self._is_fixed_visible_arg(arg):
                self._hide_completion_popup()
                self.viewport().update()
                return True

            select_cursor = QTextCursor(cursor)
            block_base = cursor.block().position()
            select_cursor.setPosition(block_base + start)
            select_cursor.setPosition(block_base + end, QTextCursor.KeepAnchor)
            self.setTextCursor(select_cursor)

            # map 欄位直接開完整候選；value 欄位只反白，輸入即可取代。
            QTimer.singleShot(0, self._show_param_completion_if_available)
            self.viewport().update()
            return True

        return False

    # ---------- bubble parameter rendering ----------
    def _matching_close_paren(self, text: str, open_pos: int):
        """找指定左括號對應的右括號；忽略字串內容，支援巢狀括號。"""
        depth = 0
        quote = None
        escaped = False

        for i in range(open_pos, len(text)):
            ch = text[i]

            if quote is not None:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == quote:
                    quote = None
                continue

            if ch in ("'", '"'):
                quote = ch
                continue

            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return i

        return None

    def _split_top_level_arg_ranges(self, text: str, start: int, end: int):
        """把 function(...) 的最外層參數切成 (start, end) 範圍。"""
        ranges = []
        arg_start = start
        nested = 0
        quote = None
        escaped = False

        for i in range(start, end):
            ch = text[i]

            if quote is not None:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == quote:
                    quote = None
                continue

            if ch in ("'", '"'):
                quote = ch
            elif ch in "([{":
                nested += 1
            elif ch in ")]}":
                nested = max(0, nested - 1)
            elif ch == "," and nested == 0:
                ranges.append((arg_start, i))
                arg_start = i + 1

        ranges.append((arg_start, end))
        return ranges

    def _iter_bubble_ranges(self, block_text: str):
        """只回傳可見參數的泡泡範圍；固定/無意義參數完全不畫。"""
        occupied_until = -1
        condition_ctx = self._condition_parts_from_line(block_text)
        condition_left = condition_ctx.get("left") if condition_ctx else None

        for match in re.finditer(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", block_text):
            # 條件左值本身由 condition bubble 接管，避免和函數參數泡泡重疊。
            if condition_left and condition_left[0] <= match.start() < condition_left[1]:
                continue
            func_name = match.group(1)
            if func_name not in self._function_defs:
                continue

            open_pos = match.end() - 1
            if open_pos < occupied_until:
                continue

            close_pos = self._matching_close_paren(block_text, open_pos)
            if close_pos is None:
                close_pos = len(block_text)

            ranges = self._split_top_level_arg_ranges(block_text, open_pos + 1, close_pos)
            if len(ranges) == 1:
                s, e = ranges[0]
                if not block_text[s:e].strip():
                    ranges = []

            arg_defs = self._args_for_display_call(func_name, len(ranges))

            for arg_index, (start, end) in enumerate(ranges):
                while start < end and block_text[start].isspace():
                    start += 1
                while end > start and block_text[end - 1].isspace():
                    end -= 1

                if start >= end or arg_index >= len(arg_defs):
                    continue

                arg = arg_defs[arg_index]
                if self._is_hidden_arg(arg):
                    continue

                # 無意義參數：值仍在 QTextEdit 裡正常顯示，只是不畫泡泡框。
                if self._is_no_bubble_arg(arg):
                    continue

                yield start, end, self._is_fixed_visible_arg(arg)

            occupied_until = close_pos + 1

    def _selection_matches_range(self, block, start: int, end: int):
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return False

        block_base = block.position()
        return (
            cursor.selectionStart() == block_base + start
            and cursor.selectionEnd() == block_base + end
        )

    def _draw_parameter_bubbles(self):
        """在 QTextEdit 文字上方畫圓角參數框；文字本身仍是可直接編輯的純文字。"""
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing, True)

        palette = self.palette()
        accent = palette.color(QPalette.Highlight)
        disabled_color = palette.color(QPalette.Disabled, QPalette.Text)

        block = self.document().firstBlock()
        while block.isValid():
            block_text = block.text()

            bubble_ranges = list(self._iter_bubble_ranges(block_text))
            bubble_ranges.extend(
                (start, end, False)
                for start, end, _part in self._iter_condition_bubble_ranges(block_text)
            )

            for start, end, is_fixed in bubble_ranges:
                block_base = block.position()

                start_cursor = QTextCursor(self.document())
                start_cursor.setPosition(block_base + start)

                end_cursor = QTextCursor(self.document())
                end_cursor.setPosition(block_base + end)

                start_rect = self.cursorRect(start_cursor)
                end_rect = self.cursorRect(end_cursor)

                top = min(start_rect.top(), end_rect.top())
                bottom = max(start_rect.bottom(), end_rect.bottom())
                if bottom < 0 or top > self.viewport().height():
                    continue

                # 正常函數參數都在同一行；跨行時先不畫，避免畫成長框。
                if abs(start_rect.top() - end_rect.top()) > max(4, start_rect.height() // 2):
                    continue

                # 泡泡框只包「參數文字本身」。
                #
                # 以前左右各多加 4px：
                #     left  = start_rect.left() - 4
                #     right = end_rect.left() + 4
                # 在 `234,`、`14)` 這種沒有空白的語法裡，
                # 右側 padding 就會視覺上把逗號 / 右括號一起包進去。
                #
                # 現在右邊界刻意停在參數結尾游標之前，讓 , 和 ) 明確留在框外。
                left = start_rect.left()
                right = end_rect.left() - 2

                if right <= left:
                    value_text = block_text[start:end]
                    text_width = self.fontMetrics().horizontalAdvance(value_text)
                    right = left + max(4, text_width - 2)

                rect = start_rect.adjusted(0, 0, 0, 0)
                rect.setLeft(left)
                rect.setRight(right)
                rect.setTop(start_rect.top() - 1)
                rect.setBottom(start_rect.bottom() + 1)

                selected = self._selection_matches_range(block, start, end)

                if selected and not is_fixed:
                    fill = QColor("#3D9CFF")
                    fill.setAlpha(90)

                    border = QColor("#5AB0FF")
                    border.setAlpha(240)

                    pen = QPen(border, 1.5)

                elif is_fixed:
                    fill = QColor("#888888")
                    fill.setAlpha(25)

                    border = QColor("#888888")
                    border.setAlpha(100)

                    pen = QPen(border, 1.0)

                else:
                    fill = QColor("#5C7C99")
                    fill.setAlpha(45)

                    border = QColor("#87A8C4")
                    border.setAlpha(150)

                    pen = QPen(border, 1.0)

                painter.setPen(pen)
                painter.setBrush(fill)
                painter.drawRoundedRect(rect, 5, 5)

            block = block.next()

        painter.end()

    def paintEvent(self, event):
        # 先畫正常文字，再疊上半透明圓角泡泡。
        super().paintEvent(event)
        self._draw_parameter_bubbles()

    # ---------- insertion ----------
    def insert_completion(self, completion):
        if not self._completer or self._completer.widget() is not self:
            return

        if self._completion_kind == "param":
            # Popup 顯示「0 = 小型」，實際寫進語法只寫入 0。
            insert_text = completion.split(self.PARAM_DESC_SEP, 1)[0].strip()
            self._replace_current_token(insert_text)
            self._hide_completion_popup()
            self._select_next_function_argument()
            return

        if self._completion_kind == "condition_value":
            insert_text = self._condition_value_insert_map.get(
                completion,
                completion.split(self.COMPLETION_DESC_SEP, 1)[0].strip(),
            )
            self._replace_current_token(insert_text)
            self._condition_edit_part = None
            self._hide_completion_popup()
            QTimer.singleShot(0, self._show_condition_completion_if_available)
            return

        if self._completion_kind == "condition_operator":
            insert_text = self._condition_operator_insert_map.get(
                completion,
                completion.split(self.COMPLETION_DESC_SEP, 1)[0].strip(),
            )
            self._replace_current_token(insert_text + " ")
            self._condition_edit_part = "right"
            self._hide_completion_popup()
            return

        # if / elseif / else / end 不是函數，使用控制流程模板。
        keyword = self._control_insert_map.get(completion)
        if keyword:
            # 重要：不要用 text_under_cursor() 的 selection 來決定刪除範圍。
            # 條件泡泡 / QCompleter 有可能讓 QTextCursor 還帶著 selection，
            # 若再用 KeepAnchor 往左移，會把前面的 `then` 一起選進去刪掉。
            #
            # 這裡改成只看「游標前方實際文字」，並用絕對位置精準刪除
            # 最後輸入的控制關鍵字。例：
            #     if A thenif|
            # 只刪除最後 2 個字元 `if`，`then` 永遠保留。
            cursor = self.textCursor()
            block = cursor.block()
            block_text = block.text()
            pos_in_block = cursor.positionInBlock()
            left_text = block_text[:pos_in_block]

            typed_keywords = [keyword]
            if keyword == "elseif":
                typed_keywords.append("elif")

            matched_keyword = None
            left_lower = left_text.lower()
            for typed_keyword in sorted(typed_keywords, key=len, reverse=True):
                if left_lower.endswith(typed_keyword.lower()):
                    matched_keyword = typed_keyword
                    break

            if matched_keyword:
                block_base = block.position()
                remove_end = block_base + pos_in_block
                remove_start = remove_end - len(matched_keyword)

                # 重建一個全新的 cursor，完全丟掉舊 selection/anchor。
                remove_cursor = QTextCursor(self.document())
                remove_cursor.setPosition(remove_start)
                remove_cursor.setPosition(remove_end, QTextCursor.KeepAnchor)
                remove_cursor.removeSelectedText()
                self.setTextCursor(remove_cursor)

            self.insert_control_block(keyword, "條件" if keyword in ("if", "elseif") else "")
            return

        # Popup 顯示「語法 — 中文說明/參數」，實際插入只插入語法模板。
        display_text = completion
        func_name = self._function_insert_map.get(display_text)
        if not func_name:
            syntax = completion.split(self.COMPLETION_DESC_SEP, 1)[0]
            func_name = syntax.split("(", 1)[0]
        else:
            syntax = self._function_templates[func_name]["syntax"]

        # If completion is chosen while editing the name of an existing call,
        # replace only that identifier. Inserting the full template here would
        # leave the suffix of the typed name and its existing arguments behind
        # (for example: AddAttrTolerace(...)erace(...)).
        cursor = self.textCursor()
        block = cursor.block()
        block_text = block.text()
        pos_in_block = cursor.positionInBlock()
        for name_match in re.finditer(r"[A-Za-z_][A-Za-z0-9_]*", block_text):
            if not (name_match.start() <= pos_in_block <= name_match.end()):
                continue
            if re.match(r"\s*\(", block_text[name_match.end():]):
                replace_cursor = QTextCursor(self.document())
                name_start = block.position() + name_match.start()
                name_end = block.position() + name_match.end()
                replace_cursor.setPosition(name_start)
                replace_cursor.setPosition(name_end, QTextCursor.KeepAnchor)
                replace_cursor.insertText(func_name)
                replace_cursor.setPosition(name_start + len(func_name))
                self.setTextCursor(replace_cursor)
                self._hide_completion_popup()
                return

        prefix = self.text_under_cursor()
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, len(prefix))
        inserted_start = cursor.selectionStart()
        cursor.insertText(syntax)
        self.setTextCursor(cursor)
        self._hide_completion_popup()

        self._select_first_map_parameter(func_name, inserted_start)

    # ---------- refresh / input handling ----------
    def _schedule_completion_refresh(self):
        """排程刷新補完清單。

        英文/數字鍵盤輸入通常會進 keyPressEvent；中文輸入法則常在組字完成後
        透過 inputMethodEvent / textChanged 才更新文字。因此統一走這個 timer，
        可以避免中文候選清單必須重新 focus 才刷新。

        滑鼠左鍵按住期間不刷新 popup：
        否則 cursorPositionChanged 會在 mousePress 後立刻開啟 QCompleter，
        popup 可能搶走 mouseRelease，造成第一次點擊只關/開 popup、第二次才反白。
        """
        if not self.hasFocus():
            return

        if getattr(self, "_param_mouse_pressed", False):
            return

        self._completion_refresh_timer.start()

    def _refresh_completion_popup(self):
        if not self.hasFocus():
            self._hide_completion_popup()
            return

        # if / elseif 條件輸入優先於一般函數參數，避免 GetRefineLevel(...)
        # 在條件左值中被誤判為一般函數參數。
        if self._show_condition_completion_if_available():
            return

        # 再判斷是否正在一般函數參數內；若是 map 參數，顯示 map 值。
        if self._show_param_completion_if_available():
            return

        # 否則才顯示函數名稱 / 控制流程補完。
        self._show_function_completion_if_available()

    def inputMethodEvent(self, event):
        # 中文/日文/韓文 IME 組字提交後，主動刷新補完清單。
        super().inputMethodEvent(event)
        self._schedule_completion_refresh()

    def keyPressEvent(self, event):
        if self._completer and self._completer.popup().isVisible():
            if event.key() in (Qt.Key_Enter, Qt.Key_Return, Qt.Key_Escape, Qt.Key_Tab, Qt.Key_Backtab):
                event.ignore()
                return

        if event.key() in (Qt.Key_Enter, Qt.Key_Return):
            # If Enter is pressed at the end of a numeric argument, keep the
            # function's closing ')' on the current line before starting a new
            # line. This avoids splitting a call into unparsable fragments.
            cursor = self.textCursor()
            context = self._current_function_context()
            if context and not cursor.hasSelection() and context["arg"].get("type") == "value":
                block = cursor.block()
                block_text = block.text()
                pos = cursor.positionInBlock()
                candidates = list(re.finditer(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", block_text[:pos]))
                match = next(
                    (candidate for candidate in reversed(candidates)
                     if candidate.group(1) == context["func_name"]),
                    None,
                )
                if match:
                    close_pos = self._matching_close_paren(block_text, match.end() - 1)
                    if close_pos is not None and block_text[pos:close_pos].strip() == "":
                        cursor.setPosition(block.position() + close_pos + 1)
                        self.setTextCursor(cursor)

        super().keyPressEvent(event)
        self._schedule_completion_refresh()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._param_mouse_pressed = True
            self._param_mouse_press_pos = event.position().toPoint()

            # 先停止尚未執行的 0ms refresh，也先收掉舊 popup。
            # 這是避免「第一次點擊被 completer 吃掉」的核心。
            self._completion_refresh_timer.stop()
            self._hide_completion_popup()
        else:
            self._param_mouse_press_pos = None

        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        release_pos = event.position().toPoint()
        press_pos = getattr(self, "_param_mouse_press_pos", None)

        # 先讓 QTextEdit 完成原始的游標/拖曳處理。
        super().mouseReleaseEvent(event)

        if event.button() != Qt.LeftButton:
            return

        # 一定要先解除 guard，後面才允許重新開 completer。
        self._param_mouse_pressed = False

        if press_pos is None:
            self._schedule_completion_refresh()
            return

        app = QApplication.instance()
        drag_distance = app.startDragDistance() if app is not None else 4

        # 真正拖曳時保留使用者原本的文字選取，不強制整欄反白。
        if (release_pos - press_pos).manhattanLength() > drag_distance:
            self._schedule_completion_refresh()
            return

        # 用實際放開的位置重新算 cursor，不依賴 QTextEdit 此刻的 selection 狀態。
        click_cursor = self.cursorForPosition(release_pos)

        # 條件左值 / 運算子 / 右值優先整欄反白。
        if self._select_condition_at_cursor(click_cursor):
            return

        # 單擊成功命中一般函數參數 -> 立刻整欄反白。
        # _select_argument_at_cursor 內會自行排程 map 候選 popup。
        if self._select_argument_at_cursor(click_cursor):
            return

        # 點在函數名稱、括號、逗號等非參數位置才恢復一般補完刷新。
        self._schedule_completion_refresh()

    def leaveEvent(self, event):
        # 少數情況按住滑鼠後移出 editor 再放開，mouseRelease 可能不回來；
        # 避免 guard 一直卡住。
        self._param_mouse_pressed = False
        self._condition_edit_part = None
        super().leaveEvent(event)


enabled_skill_levels = {}  # 存放已啟用技能的等級
Use_skill_levels = {}#已啟用的技能id
global_weapon_level_map = {}#武器等級
global_armor_weapon_map = {}#裝備類型(防具武器)
global_armor_level_map = {}#防具等級
global_weapon_type_map = {}#武器類型
global_weapon_atk_map = {}#武器基礎攻擊力
global_weapon_matk_map = {}#武器基礎魔法攻擊力
function_defs = {}#公式變數字典
slot_item_id_map = {}#部位裝備的ID


def build_desktop_calculation_context():
    """Desktop -> Core 的暫時相容橋接。

    Mutable dict 保持原物件參考，所以 Stage 2 不會改變現有 Desktop parser
    對技能、武器/防具資料 map 的寫入副作用。Web 未來不使用此 helper，而是
    每個 request 自己建立 CalculationContext。
    """
    return CalculationContext.from_state(globals())
def build_desktop_core_dependencies():
    """Build read-mostly Lua parser dependencies from the existing Desktop state.

    This is a migration bridge only. Values are referenced, not deep-copied.
    Future Web code should construct CoreDependencies directly and must not
    import ItemSearchApp.py.
    """
    deps = CoreDependencies.from_state(
        globals(),
        required_names=CORE_LUA_DEPENDENCY_NAMES,
    )
    deps.validate(CORE_LUA_DEPENDENCY_NAMES)
    return deps


def register_function(name, desc, args, vars=None):
    if name in function_defs:
        return

    function_defs[name] = {
        "desc": desc,
        "args": args,
    }


def load_python_dict(path, var_name):
    """
    從外部 .py 檔載入指定變數。
    
    path: 外部 .py 檔案路徑
    var_name: 要讀取的 dict 變數名稱，例如 'all_skill_entries'
    """
    if not os.path.exists(path):
        raise FileNotFoundError(f"外部資料檔不存在: {path}")

    spec = importlib.util.spec_from_file_location("external_module", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    if not hasattr(module, var_name):
        raise AttributeError(f"{path} 裡找不到變數: {var_name}")

    return getattr(module, var_name)


class DataRegistry:
    """
    用於統一管理所有外部 py 資料來源。
    key = 資料名稱（如：skill, job）
    value = {
        "path": 本地路徑,
        "var_name": py 裡的變數名稱,
        "default": 預設 fallback dict,
        "on_reload": 重新載入後要執行的 callback（例如 UI 更新）
    }
    """
    sources = {}

    loaded_data = {}   # 儲存已載入的資料，如：loaded_data["skill"] = {...}
    window = None   # 🔥 讓 UI 建好後再塞進來
    @classmethod
    def register(cls, key, path, var_name, default, on_reload=None):
        cls.sources[key] = {
            "path": path,
            "var_name": var_name,
            "default": default,
            "on_reload": on_reload,
        }

    @classmethod
    def load(cls, key):
        snapshot = read_registry_sources(
            {key: cls.sources[key]}, get_app_base_dir(), strict=False,
        )
        target = cls.loaded_data.setdefault(key, {})
        target.clear()
        target.update(snapshot[key])
        return cls.loaded_data[key]

    @classmethod
    def publish(cls, snapshot):
        # Validate the complete snapshot before touching any live mapping.
        for key in cls.sources:
            if not isinstance(snapshot.get(key), dict):
                raise ValueError(f"外部資料缺少有效的 {key}")
        for key in cls.sources:
            # Keep aliases held by the calculator and other windows valid.
            target = cls.loaded_data.setdefault(key, {})
            if target is not snapshot[key]:
                target.clear()
                target.update(snapshot[key])

    @classmethod
    def reload_all(cls):
        print("=== 重新載入所有資料來源 ===")
        snapshot = read_registry_sources(cls.sources, get_app_base_dir())
        cls.publish(snapshot)
        for info in cls.sources.values():
            cb = info["on_reload"]
            if cb and cls.window:
                cb(cls.window)


 # 註冊 all_skill_entries
DataRegistry.register(
    key="skills",
    path="data/all_skill_entries.py",
    var_name="all_skill_entries",
    default={},
    on_reload=lambda win: win.rebuild_skill_tab()  # UI 更新
)

# 註冊 job_dict
DataRegistry.register(
    key="jobs",
    path="data/job_dict.py",
    var_name="job_dict",
    default={
    0: {"id": "","id_jobneme": "","id_jobneme_OL": "","selectskill": "", "name": "沒有資料", "TJobMaxPoint": [0,0,0,0,0,0,0,0,0,0,0,0],"point":"0"}}, 
    on_reload=lambda win: win.reload_job_list()  # 職業列表更新
)

DataRegistry.register(
    key="jobHPSP",
    path="data/job_dict.py",
    var_name="job_4th_hpsp",
    default={},
)

DataRegistry.register(
    key="ASPD",
    path="data/job_dict.py",
    var_name="WPASPDdata",
    default={
    0: {0:144}},
)
# Importing the UI must not read data files. Startup publishes one validated
# snapshot before creating the widgets; these aliases remain stable on reload.
DataRegistry.loaded_data = {
    key: dict(info["default"]) for key, info in DataRegistry.sources.items()
}
all_skill_entries = DataRegistry.loaded_data["skills"]# 載入技能效果資料
job_dict  = DataRegistry.loaded_data["jobs"]#職業job_id
job_4th_hpsp = DataRegistry.loaded_data["jobHPSP"]#HPSP
WPASPDdata = DataRegistry.loaded_data["ASPD"]#攻速資料

stat_fields = {
    11: "BaseLv", 12: "JobLv", 19: "JOB", 200: "MHP", 202: "MSP",
    32: "STR", 33: "AGI", 34: "VIT", 35: "INT", 36: "DEX", 37: "LUK",
    255: "POW", 256: "STA", 257: "WIS", 258: "SPL", 259: "CON", 260: "CRT",
    263: "石碑開啟格數", 264: "石碑精煉"
}
default_values = {
    "BaseLv": 275,"JobLv": 60,"STR": 1,"AGI": 1,"AGI": 1,"VIT": 1,"INT": 1,"DEX": 1,"LUK": 1,
    "POW": 0,"STA": 0,"WIS": 0,"SPL": 0,"CON": 0,"CRT": 0,
}

refine_parts = {
    # === 裝備部位 ===
    "頭上":   {"slot": 10, "type": "裝備"},
    "頭中":   {"slot": 11, "type": "裝備"},
    "頭下":   {"slot": 12, "type": "裝備"},
    "鎧甲":   {"slot": 2,  "type": "裝備"},
    "右手(武器)":   {"slot": 4,  "type": "裝備"},
    "投擲物品":   {"slot": 110,  "type": "裝備"},
    "左手(盾牌)":   {"slot": 3,  "type": "裝備"},
    "披肩":   {"slot": 5,  "type": "裝備"},
    "鞋子":   {"slot": 6,  "type": "裝備"},
    "飾品右": {"slot": 7,  "type": "裝備"},
    "飾品左": {"slot": 8,  "type": "裝備"},

    # === 影子裝備 ===
    "影子鎧甲":   {"slot": 30, "type": "影子"},
    "影子手套":   {"slot": 31, "type": "影子"},
    "影子盾牌":     {"slot": 32, "type": "影子"},
    "影子鞋子":   {"slot": 33, "type": "影子"},
    "影子耳環右": {"slot": 34, "type": "影子"},
    "影子墬子左": {"slot": 35, "type": "影子"},

    # === 服飾部位 ===
    "服飾頭上":   {"slot": 41, "type": "服飾"},
    "服飾頭中":   {"slot": 42, "type": "服飾"},
    "服飾頭下":   {"slot": 43, "type": "服飾"},
    "服飾斗篷":   {"slot": 44, "type": "服飾"},
            
    # === 石碑/寵物部位 === slot部位自定義，遊戲未定義此位置。
    "符文石碑":   {"slot": 100, "type": "石碑"},
    "寵物蛋":   {"slot": 101, "type": "寵物"},
    # === 技能欄位 === slot部位自定義，遊戲未定義此位置。
    "技能":   {"slot": 102, "type": "技能"},
}


equip_sitetype = {
    10 : "頭上",11: "頭中",12: "頭下",2: "鎧甲",4: "右手(武器)",3: "左手(盾牌)",5: "披肩",6: "鞋子",7: "飾品右",8: "飾品左",
    30: "影子鎧甲",31: "影子手套",32: "影子盾牌",33: "影子鞋子",34: "影子耳環右",35: "影子墬子左"
}

effect_map = {
    41: "ATK", 45: "DEF", 47: "MDEF", 49: "HIT", 50: "FLEE", 51: "完全迴避", 52: "CRI", 54: "ASPD",
    103: "STR", 104: "AGI", 105: "VIT", 106: "INT", 107: "DEX", 108: "LUK",
    109: "MHP", 110: "MSP", 111: "MHP%", 112: "MSP%", 113: "HP自然恢復%", 114: "SP自然恢復%",
    140: "MATK%", 167: "攻擊後延遲", 200: "MATK", 207: "ATK%",
    234: "POW", 235: "STA", 236: "WIS", 237: "SPL", 238: "CON", 239: "CRT",
    242: "P.ATK", 243: "S.MATK", 244: "RES", 245: "MRES",
    253: "C.RATE", 254: "H.PLUS",
    #非官方編碼 用於二轉以下的技能跟集中覺醒波色克藥水
    301: "(2轉以下)攻擊後延遲",302: "(2轉以下)ASPD"
}
element_map = {
    0: "無屬性",
    1: "水屬性",
    2: "地屬性",
    3: "火屬性",
    4: "風屬性",
    5: "毒屬性",
    6: "聖屬性",
    7: "暗屬性",
    8: "念屬性",
    9: "不死屬性",
    10: "全屬性",
    999: "（不使用）"
}

size_map = {
    0: "小型",
    1: "中型",
    2: "大型"
}

race_map = {
    0: "無形",
    1: "不死",
    2: "動物",
    3: "植物",
    4: "昆蟲",
    5: "魚貝",
    6: "惡魔",
    7: "人形",
    8: "天使",
    9: "龍族",
    10: "玩家（人類）",
    11: "玩家（貓族）",
    9999: "全種族"
}

unit_map = {
    0: "玩家",
    1: "魔物"
}

class_map = {
    0: "一般",
    1: "首領",
    2: "監護人"
    #2: "玩家"
}


stat_name_sets  = {#裝備基礎編碼
    "armor": [
        "DEF", "STR", "INT", "VIT", "DEX", "AGI", "LUK", "MHP", "MSP",
        "MDEF", "防具等級", "POW", "SPL", "STA", "WIS", "CON", "CRT"
    ],
    "Mweapon": [
        "武器屬性", "武器類型", "武器ATK", "武器MATK", "STR", "INT", "VIT", "DEX", "AGI",
        "LUK", "武器等級", "POW", "SPL", "STA", "WIS", "CON", "CRT"
    ],
    "Rweapon": [
        "武器類型", "武器ATK", "STR", "INT", "VIT", "DEX", "AGI", "LUK", "武器等級",
         "POW", "SPL", "STA", "WIS", "CON", "CRT"
    ],
    "ammo": [
        "屬性", "箭矢/彈藥ATK"
    ],
    "Cannonball": [
        "屬性", "砲彈ATK"
    ]
}


weapon_type_map = { # WPon()

    0: "空手",1: "短劍", 2: "單手劍", 3: "雙手劍", 4: "單手矛", 5: "雙手矛",
    6: "單手斧", 7: "雙手斧", 8: "鈍器", 10: "單手仗", 12: "拳套",
    13: "樂器", 14: "鞭子", 15: "書", 16: "拳刃", 23: "雙手仗",
    11: "弓", 17: "左輪手槍", 18: "來福槍", 19: "格林機關槍",
    20: "霰彈槍", 21: "榴彈槍", 22: "風魔飛鏢"
}


weapon_class_codes = {#輸出用
    0: "Empty",# 空手
    1: "Daggers",  # 短劍
    2: "OneHandedSwords",  # 單手劍
    3: "TwoHandedSword",  # 雙手劍
    4: "Spears",  # 單手矛
    5: "Spears",  # 雙手矛
    6: "Axes",  # 單手斧
    7: "Axes",  # 雙手斧
    8: "Maces",  # 鈍器
    10: "Rods",  # 單手仗
    11: "Bows",  # 弓
    12: "Knuckles",  # 拳套
    13: "Instruments",  # 樂器
    14: "Whips",  # 鞭子
    15: "Books",  # 書
    16: "Katars",  # 拳刃
    17: "Pistol",  # 左輪手槍
    18: "Rifle",  # 來福槍
    19: "Gatling",  # 格林機關槍
    20: "Shotgun",  # 霰彈槍
    21: "Grenade",  # 榴彈槍
    22: "Shuriken",  # 風魔飛鏢
    23: "Rods",  # 雙手仗
}
#weapon_class
weapon_type_size_penalty = {#武器體型修正
    0: [100, 100, 100],# 空手
    1: [100, 75, 50],  # 短劍
    2: [75, 100, 75],  # 單手劍
    3: [75, 75, 100],  # 雙手劍
    4: [75, 75, 100],  # 單手矛
    5: [75, 75, 100],  # 雙手矛
    6: [50, 75, 100],  # 單手斧
    7: [50, 75, 100],  # 雙手斧
    8: [75, 100, 100],  # 鈍器
    10: [100, 100, 100],  # 單手仗
    11: [100, 100, 75],  # 弓
    12: [100, 100, 75],  # 拳套
    13: [75, 100, 75],  # 樂器
    14: [75, 100, 75],  # 鞭子
    15: [100, 100, 50],  # 書
    16: [75, 100, 75],  # 拳刃
    17: [100, 100, 100],  # 左輪手槍
    18: [100, 100, 100],  # 來福槍
    19: [100, 100, 100],  # 格林機關槍
    20: [100, 100, 100],  # 霰彈槍
    21: [100, 100, 100],  # 榴彈槍
    22: [75, 75, 100],  # 風魔飛鏢
    23: [100, 100, 100],  # 雙手仗

}


excluded_stat_names = {#過濾不顯示到效果
    "防具等級","武器等級","武器類型"
    }

# 定義多組排序規則
custom_sort_orders = {
    "增傷詞條": [
        "ATK",
        "MATK",
        "P.ATK",
        "S.MATK",
        "屬性 的",
        "小型",
        "中型",
        "大型",
        "全種族",
        "型怪",
        "全屬性",
        "對象",
        "階級",
        "距離",
        "防禦",
        "技能",
        "詠唱",
    ],
    "ROCalculator輸入": [
        "STR",
        "AGI",
        "VIT",
        "INT",
        "DEX",
        "LUK",
        "POW",
        "STA",
        "WIS",
        "SPL",
        "CON",
        "CRT",
        "技能",
        "CRI",
        "P.ATK",
        "S.MATK",
        "ATK",
        "全種族",
        "型怪",
        "小型",
        "中型",
        "大型",
        "階級",
        "全屬性",
        "對象",
        "魔法傷害",
        "爆擊傷害",
        "C.RATE",
        "距離",
    ],
}

def get_custom_sort_value(key, sort_mode):
    """依照指定 sort_mode 的順序表來決定排序位置"""
    order_list = custom_sort_orders.get(sort_mode, [])
    for idx, keyword in enumerate(order_list):
        if keyword in key:
            return idx
    return len(order_list)  # 沒找到的放最後


# 屬性倍率表（level, attacker, defender）

# Lv1 ~ Lv4 相剋表（依 element_map 順序）
damage_tables = {
    1: [ #無   水   地    火   風   毒    聖    暗   念  不死
        [100, 100, 100, 100, 100, 100, 100, 100,  90, 100],
        [100,  25, 100, 150,  90, 150, 100, 100, 100, 100],
        [100, 100,  25,  90, 150, 150, 100, 100, 100, 100],
        [100,  90, 150,  25, 100, 150, 100, 100, 100, 125],
        [100, 150,  90, 100,  25, 150, 100, 100, 100, 100],
        [100, 150, 150, 150, 150,   0,  75,  75,  75,  75],
        [100, 100, 100, 100, 100,  75,   0, 125, 100, 125],
        [100, 100, 100, 100, 100,  75, 125,   0, 100,   0],
        [ 90, 100, 100, 100, 100,  75,  90,  90, 125, 100],
        [100,  90, 100, 100, 100,  75, 125,   0, 100,   0],
    ],
    2: [ #無   水   地    火   風   毒    聖    暗   念  不死
        [100, 100, 100, 100, 100, 100, 100, 100,  70, 100],
        [100,   0, 100, 175,  80, 150, 100, 100, 100, 100],
        [100, 100,   0,  80, 175, 150, 100, 100, 100, 100],
        [100,  80, 175,   0, 100, 150, 100, 100, 100, 150],
        [100, 175,  80, 100,   0, 150, 100, 100, 100, 100],
        [100, 150, 150, 150, 150,   0,  75,  75,  75,  50],
        [100, 100, 100, 100, 100,  75,   0, 150, 100, 150],
        [100, 100, 100, 100, 100,  75, 150,   0, 100,   0],
        [ 70, 100, 100, 100, 100,  75,  80,  80, 150, 125],
        [100,  80, 100, 100, 100,  50, 150,   0, 125,   0],
    ],
    3: [ #無   水   地    火   風   毒    聖    暗   念  不死
        [100, 100, 100, 100, 100, 100, 100, 100,  50, 100],
        [100,   0, 100, 200,  70, 125, 100, 100, 100, 100],
        [100, 100,   0,  70, 200, 125, 100, 100, 100, 100],
        [100,  70, 200,   0, 100, 125, 100, 100, 100, 175],
        [100, 200,  70, 100,   0, 125, 100, 100, 100, 100],
        [100, 125, 125, 125, 125,   0,  50,  50,  50,  25],
        [100, 100, 100, 100, 100,  50,   0, 175, 100, 175],
        [100, 100, 100, 100, 100,  50, 175,   0, 100,   0],
        [ 50, 100, 100, 100, 100,  50,  70,  70, 175, 150],
        [100,  70, 100, 100, 100,  25, 175,   0, 150,   0],
    ],
    4: [ #無   水   地    火   風   毒    聖    暗   念  不死
        [100, 100, 100, 100, 100, 100, 100, 100,   0, 100],
        [100,   0, 100, 200,  60, 125, 100, 100, 100, 100],
        [100, 100,   0,  60, 200, 125, 100, 100, 100, 100],
        [100,  60, 200,   0, 100, 125, 100, 100, 100, 200],
        [100, 200,  60, 100,   0, 125, 100, 100, 100, 100],
        [100, 125, 125, 125, 125,   0,  50,  50,  50,   0],
        [100, 100, 100, 100, 100,  50,   0, 200, 100, 200],
        [100, 100, 100, 100, 100,  50, 200,   0, 100,   0],
        [  0, 100, 100, 100, 100,  50,  60,  60, 200, 175],
        [100,  60, 100, 100, 100,   0, 200,   0, 175,   0],
    ]
}


equipid_mapping = {#主程式equip to ROCalculator 轉換
    "equip_STR": "STR",
    "equip_AGI": "AGI",
    "equip_VIT": "VIT",
    "equip_INT": "INT",
    "equip_DEX": "DEX",
    "equip_LUK": "LUK",
    "equip_POW": "POW",
    "equip_STA": "STA",
    "equip_WIS": "WIS",
    "equip_SPL": "SPL",
    "equip_CON": "CON",
    "equip_CRT": "CRT",
    "Use_Skills": "SkillDamagePercent",
    "HP":"HP",
    "HPPercent":"HPPercent",
    "SP":"SP",
    "SPPercent":"SPPercent",
    "HPRegenPercent":"HPRegenPercent",
    "SPRegenPercent":"SPRegenPercent",

    #魔法
    "SMATK": "SMATK",
    "MATK_armor": "Matk",
    "MATK_percent": "MatkPercent",
    "RaceMatkPercent": "RaceMatkPercent",
    "SizeMatkPercent": "SizeMatkPercent",
    "LevelMatkPercent": "LevelMatkPercent",
    "ElementalMatkPercent": "ElementalMatkPercent",
    "ElementalMagicPercent": "ElementalMagicPercent",
    "target_monsterMDamage": "MonsterMatkPercent",

    #物理
    "PATK": "PATK",
    "CRATE":"CRIDR",
    "ATK_armor": "Atk",
    "ATK_percent": "AtkPercent",
    "RaceAtkPercent": "RaceAtkPercent",
    "SizeAtkPercent": "SizeAtkPercent",
    "LevelAtkPercent": "LevelAtkPercent",
    "ElementalAtkPercent": "ElementalAtkPercent",
    "Damage_CRI": "CriDamagePercent",
    "MeleeAttackDamage": "MeleeDamagePercent",
    "RangeAttackDamage": "RangedDamagePercent",
    "target_monsterDamage": "MonsterAtkPercent",
    "Damage_HIT": "HitAtkDamagePercent",
}

status_mapping = {#主程式status to ROCalculator 轉換
    "BaseLv": "Level",
    "JobLv": "JOBLevel",
    "job_idcore": "classid",
    "base_STR": "STR",
    "base_AGI": "AGI",
    "base_VIT": "VIT",
    "base_INT": "INT",
    "base_DEX": "DEX",
    "base_LUK": "LUK",
    "base_POW": "POW",
    "base_STA": "STA",
    "base_WIS": "WIS",
    "base_SPL": "SPL",
    "base_CON": "CON",
    "base_CRT": "CRT",
}

weapon_mapping = {#主程式weapon to ROCalculator 轉換
    "weapon_codes": ("type", "id"),
    "weapon_weapon_size0": ("type", "sizefix", "small"),
    "weapon_weapon_size1": ("type", "sizefix", "middle"),
    "weapon_weapon_size2": ("type", "sizefix", "large"),
    "weaponR_Level": ("level", "id"),
    "weaponGradeR": ("grade", "id"),
    "ATK_Mweapon": "ATK",
    "MATK_Mweapon": "MATK",
    "weaponRefineR": "refinelevel",
    "ammoATK": "ArrowATK"
}

SubWeapon_mapping = {#主程式Subweapon to ROCalculator 轉換
    "Subweapon_codes": ("type", "id"),
    "weaponL_Level": ("level", "id"),
    "weaponGradeL": ("grade", "id"),
    "MATK_MweaponL": "MATK",
    "weaponRefineL": "refinelevel"
}
SkillOption_mapping = {#主程式Subweapon to ROCalculator 轉換
    "WeaponMasteryATK": "WeaponMasteryATKInput",
}


class CastBarWidget(QWidget):
    """動態四軌技能週期；零耗時項目不顯示，繪製長條模式專用。"""

    def __init__(self, parent=None):
        super().__init__(parent)

        self._cast_ms = 0
        self._gcd_ms = 0
        self._cd_ms = 0
        self._aspd_value = None
        self._aspd_ms = None
        self._aspd_display = "—"
        self._fixed_cast_text = "0s"
        self._variable_cast_text = "0s"
        self._fixed_cast_raw_text = "0s"
        self._variable_cast_raw_text = "0s"
        self._gcd_display_text = "0s"
        self._gcd_raw_text = "0s"
        self._cd_display_text = "0s"
        self._cd_raw_text = "0s"
        self._aspd_per_second = None

        # 單一單調計時器。完整週期：詠唱 -> GCD/CD/攻速同步 -> 重複。
        self._cycle_elapsed = QElapsedTimer()
        # QElapsedTimer 本身不支援 pause；使用累積毫秒保存失焦當下的時間。
        self._elapsed_offset_ms = 0
        self._paused_elapsed_ms = 0
        self._paused = False
        self._active = False
        self._state = "idle"  # idle | cast | post
        self._cast_progress = 0.0
        self._gcd_progress = 0.0
        self._cd_progress = 0.0
        self._aspd_progress = 0.0
        self._cast_remaining_ms = None
        self._gcd_remaining_ms = None
        self._cd_remaining_ms = None
        self._aspd_remaining_ms = None

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self.update)
        self.setMinimumWidth(200)
        self.setMouseTracking(True)
        self._sync_row_height()  # 初始全零，不佔用四條空白列
        self.setToolTip("詠唱後 GCD、CD 與攻速同步開始，全部完成後重複；只顯示耗時大於 0 的項目。")

    def _visible_rows(self):
        """時間為 0 的列連同標籤與佔位一起移除。"""
        rows = []
        if self._cast_ms > 0:
            rows.append(("詠唱", self._cast_progress, self._cast_remaining_ms,
                         self._cast_ms, "#22C55E"))
        if self._gcd_ms > 0:
            rows.append(("共通延遲", self._gcd_progress, self._gcd_remaining_ms,
                         self._gcd_ms, "#22D3EE"))
        if self._cd_ms > 0:
            rows.append(("技能冷卻", self._cd_progress, self._cd_remaining_ms,
                         self._cd_ms, "#94A3B8"))
        if self._aspd_ms is not None and self._aspd_ms > 0:
            rows.append(("攻速", self._aspd_progress, self._aspd_remaining_ms,
                         self._aspd_ms, "#F59E0B"))
        return rows

    def _sync_row_height(self):
        # 0 秒的進度條不佔版面；時間變化才通知左下角重新排版。
        wanted = len(self._visible_rows()) * 30
        if self.height() != wanted:
            self.setFixedHeight(wanted)
            self.updateGeometry()
        # Qt layout reparents the bar into status_box. Keep the actual UI
        # controller as a stable reference, so 0s -> nonzero updates show rows.
        host = getattr(self, "_cast_info_host", None) or self.parent()
        update_visibility = getattr(host, "_update_cast_info_visibility", None)
        if callable(update_visibility):
            update_visibility()
        self.update()

    def _restart_cycle(self):
        """技能時間／ASPD 更新才重跑，不受重繪或切換外觀影響。"""
        if not self._active:
            return
        self._elapsed_offset_ms = 0
        self._paused_elapsed_ms = 0
        self._cycle_elapsed.restart()
        if self._paused:
            self._timer.stop()
        else:
            self._timer.start()
        self._advance_progress()
        self.update()

    def set_paused(self, paused: bool):
        """主視窗失焦暫停動畫及倒數；重新聚焦後從原位置繼續。"""
        paused = bool(paused)
        if self._paused == paused:
            return
        if paused:
            if self._active:
                self._paused_elapsed_ms = self._elapsed_offset_ms + self._cycle_elapsed.elapsed()
                self._advance_progress()
            self._paused = True
            self._timer.stop()
        else:
            self._elapsed_offset_ms = self._paused_elapsed_ms
            self._cycle_elapsed.restart()
            self._paused = False
            if self._active:
                self._timer.start()
                self._advance_progress()
        self.update()

    def start(self, cast_ms: int, gcd_ms: int = 0, cooldown_ms: int = 0):
        """原有三個參數的呼叫介面保持不變。"""
        cast_ms = max(0, int(cast_ms))
        gcd_ms = max(0, int(gcd_ms))
        cd_ms = max(0, int(cooldown_ms))
        if self._active and (cast_ms, gcd_ms, cd_ms) == (
            self._cast_ms, self._gcd_ms, self._cd_ms
        ):
            return

        self._cast_ms = cast_ms
        self._gcd_ms = gcd_ms
        self._cd_ms = cd_ms
        self._active = True
        self._sync_row_height()
        self._restart_cycle()

    @staticmethod
    def _format_seconds(value):
        """以原本技能計算結果顯示秒數，不重算固詠與變詠。"""
        try:
            value_float = float(value)
            if math.isfinite(value_float):
                return f"{value_float:g}s"
        except (TypeError, ValueError, OverflowError):
            pass
        value_str = str(value or "0").strip()
        if value_str.endswith("秒"):
            return value_str[:-1] + "s"
        return value_str if value_str.lower().endswith("s") else value_str + "s"

    def set_cast_parts(self, fixed_seconds, variable_seconds,
                       fixed_required=None, variable_required=None):
        """固／變詠顯示秒數及原始技能需求秒數，純文字更新不重置時鐘。"""
        parts = (
            self._format_seconds(fixed_seconds),
            self._format_seconds(variable_seconds),
            self._format_seconds(fixed_seconds if fixed_required is None else fixed_required),
            self._format_seconds(variable_seconds if variable_required is None else variable_required),
        )
        if parts != (self._fixed_cast_text, self._variable_cast_text,
                     self._fixed_cast_raw_text, self._variable_cast_raw_text):
            (self._fixed_cast_text, self._variable_cast_text,
             self._fixed_cast_raw_text, self._variable_cast_raw_text) = parts
            self.update()

    def set_delay_parts(self, gcd_seconds, gcd_required,
                        cooldown_seconds, cooldown_required):
        """共延／冷卻的技能需求秒數直接沿用 timing engine 的 display。"""
        parts = tuple(self._format_seconds(v) for v in (
            gcd_seconds, gcd_required, cooldown_seconds, cooldown_required))
        if parts != (self._gcd_display_text, self._gcd_raw_text,
                     self._cd_display_text, self._cd_raw_text):
            (self._gcd_display_text, self._gcd_raw_text,
             self._cd_display_text, self._cd_raw_text) = parts
            self.update()

    def _bar_segments(self, label, remaining_ms, total_ms):
        """左名稱、中目前秒數(技能需求)、右倒數秒數/顯示秒數。"""
        if label == "詠唱":
            name = "詠唱"
            detail = (f"固詠:{self._fixed_cast_text}({self._fixed_cast_raw_text}) "
                      f"變詠:{self._variable_cast_text}({self._variable_cast_raw_text})")
        elif label == "共通延遲":
            name = "共延"
            detail = f"{self._gcd_display_text}({self._gcd_raw_text})"
        elif label == "技能冷卻":
            name = "冷卻"
            detail = f"{self._cd_display_text}({self._cd_raw_text})"
        elif label == "攻速":
            name = "攻速"
            attacks = (f"{self._aspd_per_second:.2f}下/秒"
                       if self._aspd_per_second is not None else "—下/秒")
            detail = f"{self._aspd_display} ({attacks})"
        else:
            name, detail = label, f"{total_ms / 1000:g}s"

        right = self._seconds_text(remaining_ms, total_ms)
        return name, detail, right

    def set_aspd(self, aspd):
        """ASPD -> 攻擊間隔：(200 - min(193, int(ASPD))) / 50 秒。"""
        try:
            value = float(aspd)
            if not math.isfinite(value):
                raise ValueError("invalid ASPD")
            aspd_value = max(0, min(193, int(value)))
            interval_ms = (200 - aspd_value) * 20
            # 顯示原始 ASPD 小數，不要顯示用來換算的整數部分。
            aspd_display = f"{value:.3f}".rstrip("0").rstrip(".")
            attacks_per_second = 1000.0 / interval_ms
        except (TypeError, ValueError, OverflowError):
            aspd_value, interval_ms, aspd_display = None, None, "—"
            attacks_per_second = None

        if (self._aspd_value, self._aspd_ms) == (aspd_value, interval_ms):
            if (self._aspd_display, self._aspd_per_second) != (aspd_display, attacks_per_second):
                self._aspd_display = aspd_display
                self._aspd_per_second = attacks_per_second
                self.update()  # ASPD 小數變動但攻擊間隔沒變，不重啟週期
            return
        self._aspd_value, self._aspd_ms = aspd_value, interval_ms
        self._aspd_display = aspd_display
        self._aspd_per_second = attacks_per_second
        self.setToolTip(
            "詠唱結束後，GCD、CD、攻速同步開始；最長的後置時間結束後重播。"
            + (f" ASPD {aspd_value}，攻擊間隔 {interval_ms / 1000:.2f} 秒。"
               if interval_ms is not None else " 攻速資料目前不可用。")
        )
        self._sync_row_height()
        if self._active:
            self._restart_cycle()

    def stop(self):
        self._timer.stop()
        self._active = False
        self._state = "idle"
        self._cast_ms = self._gcd_ms = self._cd_ms = 0
        self._aspd_value = self._aspd_ms = None
        self._aspd_display = "—"
        self._fixed_cast_text = self._variable_cast_text = "0s"
        self._fixed_cast_raw_text = self._variable_cast_raw_text = "0s"
        self._gcd_display_text = self._gcd_raw_text = "0s"
        self._cd_display_text = self._cd_raw_text = "0s"
        self._aspd_per_second = None
        self._elapsed_offset_ms = self._paused_elapsed_ms = 0
        self._cast_progress = self._gcd_progress = 0.0
        self._cd_progress = self._aspd_progress = 0.0
        self._cast_remaining_ms = self._gcd_remaining_ms = None
        self._cd_remaining_ms = self._aspd_remaining_ms = None
        self._sync_row_height()

    def _advance_progress(self):
        if not self._active:
            return

        # 一輪從詠唱開始；GCD／CD／ASPD 均以詠唱結束為同一起點。
        post_ms = max(self._gcd_ms, self._cd_ms, self._aspd_ms or 0)
        cycle_ms = self._cast_ms + post_ms
        if cycle_ms <= 0:
            self._state = "post"
            self._cast_progress = self._gcd_progress = self._cd_progress = 1.0
            self._aspd_progress = 0.0
            self._cast_remaining_ms = self._gcd_remaining_ms = 0
            self._cd_remaining_ms = 0
            self._aspd_remaining_ms = None
            self._timer.stop()
            return

        current_elapsed = (self._paused_elapsed_ms if self._paused else
                           self._elapsed_offset_ms + self._cycle_elapsed.elapsed())
        elapsed_ms = current_elapsed % cycle_ms
        if self._cast_ms > 0 and elapsed_ms < self._cast_ms:
            self._state = "cast"
            self._cast_progress = elapsed_ms / self._cast_ms
            self._cast_remaining_ms = self._cast_ms - elapsed_ms
            self._gcd_progress = self._cd_progress = self._aspd_progress = 0.0
            self._gcd_remaining_ms = self._cd_remaining_ms = None
            self._aspd_remaining_ms = None
        else:
            self._state = "post"
            post_elapsed_ms = elapsed_ms - self._cast_ms
            self._cast_progress = 1.0
            self._cast_remaining_ms = 0
            self._gcd_progress = (min(1.0, post_elapsed_ms / self._gcd_ms)
                                  if self._gcd_ms else 1.0)
            self._cd_progress = (min(1.0, post_elapsed_ms / self._cd_ms)
                                 if self._cd_ms else 1.0)
            self._gcd_remaining_ms = max(0, self._gcd_ms - post_elapsed_ms)
            self._cd_remaining_ms = max(0, self._cd_ms - post_elapsed_ms)
            if self._aspd_ms is not None:
                self._aspd_progress = min(1.0, post_elapsed_ms / self._aspd_ms)
                self._aspd_remaining_ms = max(0, self._aspd_ms - post_elapsed_ms)
            else:
                self._aspd_progress = 0.0
                self._aspd_remaining_ms = None

    @staticmethod
    def _seconds_text(remaining_ms, total_ms):
        if remaining_ms is None:
            return f"--/{total_ms / 1000:.2f}s"
        return f"{remaining_ms / 1000:.2f}/{total_ms / 1000:.2f}s"

    def mouseMoveEvent(self, event):
        rows = self._visible_rows()
        row_index = int(event.position().y()) // 30
        if 0 <= row_index < len(rows):
            label, _, remaining_ms, total_ms, _ = rows[row_index]
            name, detail, right = self._bar_segments(label, remaining_ms, total_ms)
            self.setToolTip(f"{name}　{detail}　{right}")
        super().mouseMoveEvent(event)

    def paintEvent(self, event):
        self._advance_progress()
        rows = self._visible_rows()
        if not rows:
            return

        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        font = painter.font()
        # 在左欄最小寬度 290px 的 UI 中確保三組文字可同列顯示。
        if font.pointSizeF() > 9:
            font.setPointSizeF(9)
            painter.setFont(font)

        palette = self.palette()
        base_color = palette.color(QtGui.QPalette.ColorRole.Base)
        border_color = palette.color(QtGui.QPalette.ColorRole.Mid)
        row_height = 30
        margin = 4
        track_height = 24
        track_width = max(1, self.width() - margin * 2)

        for row, (label, fraction, remaining_ms, total_ms, color) in enumerate(rows):
            y = row * row_height + (row_height - track_height) / 2
            track_rect = QRectF(margin, y, track_width, track_height)
            painter.setPen(QtGui.QPen(border_color, 1))
            painter.setBrush(base_color)
            painter.drawRoundedRect(track_rect, 5, 5)

            fraction = min(1.0, max(0.0, fraction))
            fill_width = (track_width - 2) * fraction
            if fill_width > 0:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QtGui.QColor(color))
                painter.drawRoundedRect(QRectF(margin + 1, y + 1, fill_width,
                                                track_height - 2), 4, 4)

            name, detail, right = self._bar_segments(label, remaining_ms, total_ms)
            metrics = painter.fontMetrics()
            # 跨配色維持白字可讀性，同一條長條只加一層輕薄暗色蒙版。
            text_bg = QRectF(margin + 1, y + 1, track_width - 2, track_height - 2)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QtGui.QColor(15, 23, 42, 92))
            painter.drawRoundedRect(text_bg, 4, 4)
            painter.setPen(QtGui.QColor(255, 255, 255))

            left_pad, right_pad, gap = 8, 8, 5
            left_w = max(metrics.horizontalAdvance(name) + 2, 30)
            right_w = metrics.horizontalAdvance(right) + 2
            left_x = margin + left_pad
            right_x = margin + track_width - right_pad - right_w
            # 中間文字在剩餘空間內置中；窄視窗時只省略中欄內容，
            # 左側名稱與右側時間仍完整保留，絕不互相重疊。
            mid_x = left_x + left_w + gap
            mid_end = right_x - gap
            mid_w = max(0, mid_end - mid_x)
            # 中欄可放不下時才省略，需求秒數完整資訊可透過 tooltip 閱讀。
            detail = metrics.elidedText(detail, Qt.ElideRight, int(mid_w)) if mid_w > 0 else ""

            text_height = track_height - 2
            painter.drawText(QRectF(left_x, y + 1, left_w, text_height),
                             Qt.AlignLeft | Qt.AlignVCenter, name)
            if detail:
                painter.drawText(QRectF(mid_x, y + 1, mid_w, text_height),
                                 Qt.AlignCenter, detail)
            painter.drawText(QRectF(right_x, y + 1, right_w, text_height),
                             Qt.AlignRight | Qt.AlignVCenter, right)
        painter.end()

class SaveManagerDialog(QDialog):  # 儲存裝備選擇
    def __init__(self, part_name, save_list, on_delete, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("window.save_manager", part_name=part_name))
        self.resize(360, 420)
        self.setMinimumSize(300, 320)
        self.part_name = part_name
        self.save_list = save_list
        self.selected_save = None
        self.on_delete = on_delete

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.listWidget = QListWidget(self)
        layout.addWidget(self.listWidget, 1)

        button_layout = QHBoxLayout()
        button_layout.addStretch(1)
        self.loadButton = QPushButton(tr("button.load", "載入"), self)
        self.deleteButton = QPushButton(tr("button.delete", "刪除"), self)
        self.cancelButton = QPushButton(tr("button.cancel", "取消"), self)
        button_layout.addWidget(self.loadButton)
        button_layout.addWidget(self.deleteButton)
        button_layout.addWidget(self.cancelButton)
        layout.addLayout(button_layout)

        self.listWidget.addItems(self.save_list)
        self.loadButton.clicked.connect(self.load_selected)
        self.deleteButton.clicked.connect(self.delete_selected)
        self.cancelButton.clicked.connect(self.reject)
        self.listWidget.itemDoubleClicked.connect(self.load_selected)


    def load_selected(self, item=None):
        if item:  # 如果是雙擊傳進來的 item
            self.selected_save = item.text()
            self.accept()
        else:  # 如果是按下按鈕呼叫
            current_item = self.listWidget.currentItem()
            if current_item:
                self.selected_save = current_item.text()
                self.accept()

    def delete_selected(self):
        current_item = self.listWidget.currentItem()
        if current_item:
            save_name = current_item.text()
            if confirm_action(
                self,
                tr("message.title.confirm_delete"),
                tr("message.confirm_delete_save", save_name=save_name),
                anchor=self.listWidget.viewport(), rect=self.listWidget.visualItemRect(current_item),
            ):
                # 👇 呼叫主程式的刪除邏輯
                self.on_delete(self.part_name, save_name)

                # 從清單移掉
                self.save_list.remove(save_name)
                self.listWidget.takeItem(self.listWidget.row(current_item))


# 特性點規律已集中到 ro_core；保留此 wrapper 避免既有 Desktop 呼叫受影響。
def get_total_tstat_points(level: int) -> int:
    return core_get_total_tstat_points(level)


skill_df = pd.DataFrame(columns=[#檔案不在使用硬編碼以防跳錯
    "ID","Code","Name","attack_type","Rangedamage","skill_cannon","Special_WPRange","Slv","Calculation","element","hits",
    "Critical_hit","combo","combo_element","combo_hits","Special_Calculation","combo_Special_Calculation",
    "monster_race","skill_buff","Special_Critical_hit","decay_hits","bonus_add","bonus_step","ignore_projectile_element","magic_projectile_element"
])

# 初始化技能映射變數
skill_map = {}
skill_map_all = {}

def load_skill_map(filepath=None):
    global skill_map, skill_map_all, skill_df
    import skill_tree
    import pandas as pd
    import os

    # 若 filepath 沒指定 → 不做任何事
    if filepath is None:
        print("未指定路徑，使用預設空白技能列表。")
        return

    if not os.path.exists(filepath):
        print(f"{filepath} 找不到，保留空白技能列表。")
        return

    publish_skill_table(read_skill_table(filepath))
    print("技能列表載入成功")


def publish_skill_table(frame):
    """Bind the parsed skill snapshot on the GUI thread."""
    global skill_df, skill_map, skill_map_all
    skill_df = frame
    skill_map = dict(zip(skill_df["ID"], skill_df["Name"]))
    skill_map_all = skill_df.set_index("ID").to_dict(orient="index")

    # === skill_tree 用 ===
    skill_tree.skill_id_to_name = dict(zip(skill_df["ID"], skill_df["Name"]))
    skill_tree.skill_code_to_id = dict(zip(skill_df["Code"], skill_df["ID"]))
    skill_tree.skill_code_to_name = dict(zip(skill_df["Code"], skill_df["Name"]))


def update_skill_delay_labels(#技能延遲標籤更新
    skill_name: str,
    skill_map_all: dict,
    lua_text: str,
    fix_label,
    delay_label,
    cast_bar,
    skill_level,
    effect_dict,
    total_dex,
    total_int,
):
    """Stage 21.24: Desktop UI wrapper over the shared ro_core timing engine."""
    shared = _core_stage24_calculate_skill_timing_from_effects(
        skill_name=skill_name,
        skill_map_all=skill_map_all,
        lua_text=lua_text,
        skill_level=skill_level,
        effect_dict=effect_dict,
        total_dex=total_dex,
        total_int=total_int,
    )

    if not shared.get("available"):
        error_code = shared.get("error_code")
        if error_code == "skill_code_not_found":
            fix_label.setText(tr("message.skill_code_not_found"))
        elif error_code == "lua_skill_not_found":
            fix_label.setText(
                tr(
                    "message.lua_skill_not_found",
                    skill_code=shared.get("skill_code", ""),
                )
            )
        else:
            fix_label.setText(tr("message.skill_data_parse_failed"))
        delay_label.setText("")
        return 0.0

    display = shared["display"]
    fix_label.setText(
        tr(
            "label.cast_delay_info",
            fixed=display["fixed"],
            fixed_raw=display["fixed_raw"],
            stat=display["variable"],
            stat_raw=display["variable_raw"],
        )
    )
    delay_label.setText(
        tr(
            "label.post_delay_info",
            gpost=display["global_post"],
            gpost_raw=display["global_post_raw"],
            spost=display["cooldown"],
            spost_raw=display["cooldown_raw"],
        )
    )

    # CastBar 與文字標籤均按選定技能等級（Lv.1 為陣列第一筆）顯示。
    runtime = shared["desktop_runtime"]
    cast_bar.start(
        int(runtime["cast_total_ms"]),
        int(runtime["global_post_ms"]),
        int(runtime["cooldown_ms"]),
    )
    cast_bar.set_cast_parts(
        display["fixed"], display["variable"],
        display["fixed_raw"], display["variable_raw"],
    )
    cast_bar.set_delay_parts(
        display["global_post"], display["global_post_raw"],
        display["cooldown"], display["cooldown_raw"],
    )
    return max(0.0, float(runtime["global_post_raw_ms"])) / 1000.0

#動態下拉式選單

class MultiComboField(QWidget):
    def __init__(self, options, parent=None):
        """
        options: list[(label, data)]
                 例如 [("無形",0),("不死",1),...,("龍族",9)]
                 可包含 ("", None) 作為空白選項
        """
        super().__init__(parent)
        self.options = options
        self.combos: list[QComboBox] = []

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        self.box_layout = QHBoxLayout()
        self.box_layout.setContentsMargins(0, 0, 0, 0)
        self.box_layout.setSpacing(6)
        root.addLayout(self.box_layout)

        self.add_btn = QPushButton("+")
        self.add_btn.setFixedWidth(28)
        self.add_btn.clicked.connect(self.add_combo)
        root.addWidget(self.add_btn)

        # 預設先放一個下拉
        self.add_combo()

    def _make_combo(self) -> QComboBox:
        cb = QComboBox()
        for label, data in self.options:
            cb.addItem(label, data)
        return cb

    def add_combo(self, preset_data=None):
        cb = self._make_combo()
        if preset_data is not None:
            idx = cb.findData(preset_data)
            if idx < 0 and isinstance(preset_data, str):
                idx = cb.findText(preset_data)
            if idx >= 0:
                cb.setCurrentIndex(idx)
        self.box_layout.addWidget(cb)
        self.combos.append(cb)
        return cb

    def set_values(self, values):
        """values: 例如 [0,5,9] 或 ['無形','不死'] 或混合"""
        for cb in self.combos:
            cb.deleteLater()
        self.combos.clear()

        if not values:
            self.add_combo()
            return

        for v in values:
            self.add_combo(v)

    def get_values(self):
        """回傳去重後的 userData 陣列（忽略空白/None）"""
        vals = []
        for cb in self.combos:
            data = cb.currentData()
            if data is None or str(data) == "":
                continue
            vals.append(data)

        uniq, seen = [], set()
        for v in vals:
            if v not in seen:
                seen.add(v)
                uniq.append(v)
        return uniq


UPDATER_EXE = "update.exe"
TARGET_EXE = "ItemSearchApp.exe"
GITHUB_OWNER = "z2911902"
GITHUB_REPO = "ROItemSearchApp"

GITHUB_LATEST_RELEASE_API = (
    f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
)

ZIP_URL_TEMPLATE = (#使用https://download.githubcdn.com/?url= 代理
    # "https://github.com/z2911902/ROItemSearchApp/releases/download/{ver}/ROItemSearchApp.zip" 
    "https://download.githubcdn.com/?url=https://github.com/z2911902/ROItemSearchApp/releases/download/{ver}/ROItemSearchApp.zip"
)


def build_data_update_items(include_kro=False, update_mode="online_only"):
    """「刪除資料」畫面與更新公告共用的資料檔檢查清單。"""
    items = [
        ("EquipmentProperties.lua", "data/EquipmentProperties.lua"),
        ("iteminfo_new.lua", "data/iteminfo_new.lua"),
        ("EnchantList.lua", "data/EnchantList.lua"),
        ("ItemDBNameTbl.lua", "data/ItemDBNameTbl.lua"),
        ("ItemReformSystem.lua", "data/ItemReformSystem.lua"),
        ("stateiconinfo.lua", "data/stateiconinfo.lua"),
        ("EFSTIDs.lua", "data/EFSTIDs.lua"),
        ("lapineupgradebox.lub", "data/lapineupgradebox.lub"),
        *((name, f"data/{name}") for name in NAVIGATION_FILES),
        ("skilltreeview.lub", "data/skilltreeview.lub"),
        ("SkillInfoList.lub", "data/SkillInfoList.lub"),
        ("SkillDescript.lub", "data/SkillDescript.lub"),
    ]
    items.extend((filename, f"data/{filename}") for filename in RUNE_FILES)
    if update_mode != "local_only":
        items.append((CATALOG_FILE, f"data/{CATALOG_FILE}"))
    items.extend([
        ("equipment_slot_rules.json", "data/equipment_slot_rules.json"),
        *((name, f"data/{name}") for name in USER_FILENAMES),
        ("skillneme.csv", "data/skillneme.csv"),
        ("skillbuff.lua", "data/skillbuff.lua"),
        ("all_skill_entries.py", "data/all_skill_entries.py"),
        ("job_dict.py", "data/job_dict.py"),
        ("EnchantName.lua", "data/EnchantName.lua"),
        ("lapine_random_options.json", "data/lapine_random_options.json"),
    ])
    if include_kro:
        items.extend([
            ("KRO_itemInfo_true.lua", "data/KRO_itemInfo_true.lua"),
            ("KRO_equipmentproperties.lua", "data/KRO_equipmentproperties.lua"),
        ])
    return sorted(items, key=lambda entry: entry[0] not in LOCAL_REBUILDABLE_DATA_FILES)


# 本機來源模式的 DesktopDataLoader.fill_local_files() 能從 TWRO／GRF 重建的檔案。
# 其餘檔案仍顯示於刪除資料清單，但不應由本機模式預設勾選。
LOCAL_REBUILDABLE_DATA_FILES = frozenset({
    "skilltreeview.lub",
    "SkillInfoList.lub",
    "SkillDescript.lub",
    "iteminfo_new.lua",
    "EquipmentProperties.lua",
    "EnchantList.lua",
    "ItemDBNameTbl.lua",
    "ItemReformSystem.lua",
    "stateiconinfo.lua",
    "EFSTIDs.lua",
    "lapineupgradebox.lub",
    *NAVIGATION_FILES,
    *RUNE_FILES,
})


def apply_data_update_selection_policy(scanned_files, update_mode):
    """依更新模式決定 UI 預設勾選；本機模式只看能否由本機重建。"""
    if update_mode != "local_only":
        return list(scanned_files)
    return [
        (filename, filename in LOCAL_REBUILDABLE_DATA_FILES)
        for filename, _is_outdated in scanned_files
    ]


def read_remote_version_github(timeout: int = 8) -> str:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "ROItemSearchApp-Updater",
    }
    r = requests.get(GITHUB_LATEST_RELEASE_API, headers=headers, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    # tag_name 例如 "v1.2.3"
    return (data.get("tag_name") or "").strip()


def normalize_version(v: str) -> tuple[tuple[int, ...], int]:
    """
    'v0.1.22-260110' -> ((0, 1, 22), 260110)
    'v0.1.22'        -> ((0, 1, 22), 0)
    """
    v = v.strip().lstrip("vV")

    # 拆版本與日期（日期可有可無）
    if "-" in v:
        ver_part, date_part = v.split("-", 1)
    else:
        ver_part, date_part = v, "0"

    # 版本段：0.1.22
    ver_nums = tuple(int(x) for x in ver_part.split(".") if x.isdigit())

    # 日期段：只取前面的數字（避免後面夾字）
    m = re.match(r"(\d+)", date_part.strip())
    date_num = int(m.group(1)) if m else 0

    return ver_nums, date_num


def compare_versions(a: str, b: str) -> int:
    """
    回傳:
      1  表示 a > b
      0  表示 a == b
     -1  表示 a < b

    規則：
      先比主版本 (0,1,22)
      若相同再比日期 260110
    """
    (va, da) = normalize_version(a)
    (vb, db) = normalize_version(b)

    n = max(len(va), len(vb))
    va = va + (0,) * (n - len(va))
    vb = vb + (0,) * (n - len(vb))

    if va != vb:
        return (va > vb) - (va < vb)

    return (da > db) - (da < db)


skill_editor = None
class CSVEditor(QMainWindow):
    def center_to_parent(self):
        if self.parent():
            parent_geometry = self.parent().frameGeometry()
            parent_center = parent_geometry.center()
            this_geometry = self.frameGeometry()
            this_geometry.moveCenter(parent_center)
            self.move(this_geometry.topLeft())
        else:
            # 若沒有父視窗，就置中到螢幕中央
            screen = QApplication.primaryScreen().geometry()
            x = (screen.width() - self.width()) // 2
            y = (screen.height() - self.height()) // 2
            self.move(x, y)

    def __init__(self, file_path, parent=None):
        super().__init__(parent)  # ✅ 把 parent 傳給 QMainWindow
        self.file_path = file_path
        self.setWindowTitle(tr("window.skill_editor"))
        self.resize(600, 600)
        self.center_to_parent()
        self.file_path = file_path

        # 主容器
        widget = QWidget()
        self.setCentralWidget(widget)
        main_layout = QVBoxLayout(widget)

        # === 搜尋 + 選擇 技能（同一行） ===
        search_name_layout = QHBoxLayout()

        search_label = QLabel(tr("label.search_skill"))
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText(tr("placeholder.search_name"))
        self.search_box.textChanged.connect(self.filter_names)

        # 🔹 清空按鈕
        self.clear_search_button = QPushButton(tr("button.clear"))
        self.clear_search_button.setFixedWidth(50)
        self.clear_search_button.setToolTip(tr("tooltip.clear_search_text"))
        self.clear_search_button.clicked.connect(self.search_box.clear)

        name_label = QLabel(tr("label.select_skill"))
        self.name_combo = QComboBox()
        self.name_combo.setMinimumWidth(200)

        # 加入到同一行
        search_name_layout.addWidget(search_label)
        search_name_layout.addWidget(self.search_box)
        search_name_layout.addWidget(self.clear_search_button)
        search_name_layout.addSpacing(20)
        search_name_layout.addWidget(name_label)
        search_name_layout.addWidget(self.name_combo)
        search_name_layout.addStretch()

        main_layout.addLayout(search_name_layout)


        # === 欄位編輯區 ===
        self.form = QFormLayout()
        main_layout.addLayout(self.form)
        # 建立一個橫向排版
        button_layout = QHBoxLayout()

        # 儲存但不關閉
        self.save_only_button = QPushButton(tr("button.save_only"))
        self.save_only_button.clicked.connect(lambda: self.save_changes(close_after=False))
        button_layout.addWidget(self.save_only_button)

        # 儲存並關閉
        self.save_button = QPushButton(tr("button.save_and_close"))
        self.save_button.clicked.connect(lambda: self.save_changes(close_after=True))
        button_layout.addWidget(self.save_button)

        # 加到主layout（假設main_layout是垂直排版 QVBoxLayout）
        main_layout.addLayout(button_layout)

        # === 初始化資料 ===
        self.all_rows = []     # 存所有行
        self.filtered_rows = []  # 搜尋後顯示的行
        self.field_edits = {}

        # === 載入 CSV ===
        self.load_csv(file_path)
        self.name_combo.currentIndexChanged.connect(self.update_fields)

    def load_csv(self, file_path):
        """讀取 CSV 並初始化資料"""
        with open(file_path, newline='', encoding='utf-8-sig') as csvfile:
            reader = csv.reader(csvfile)
            rows = list(reader)

        if not rows:
            QMessageBox.warning(self, tr("message.title.error"), tr("message.csv_empty"))
            return

        self.headers = rows[0]
        self.data = rows[1:]
        if "ignore_projectile_element" not in self.headers:
            if "projectile_element" in self.headers:
                flag_index = self.headers.index("projectile_element")
                self.headers[flag_index] = "ignore_projectile_element"
                for row in self.data:
                    row.extend([""] * (len(self.headers) - len(row)))
                    row[flag_index] = "0" if row[flag_index].strip().lower() in ("1", "true") else "1"
            else:
                self.headers.append("ignore_projectile_element")
        if "magic_projectile_element" not in self.headers:
            self.headers.append("magic_projectile_element")
        for row in self.data:
            row.extend([""] * (len(self.headers) - len(row)))

        # 找出 Name 欄位索引
        try:
            self.name_index = next(i for i, h in enumerate(self.headers) if h.lower() in ["name", "skillname"])
        except StopIteration:
            QMessageBox.warning(self, tr("message.title.error"), tr("message.csv_missing_name_column"))
            return

        # 將所有行資料加入
        self.all_rows = [row for row in self.data if len(row) > self.name_index]
        self.filtered_rows = self.all_rows.copy()

        # 填入所有 Name（允許重複）
        self.name_combo.clear()
        self.name_combo.addItems([row[self.name_index].strip() for row in self.filtered_rows])


        # === 欄位資訊（名稱 + 提示文字） ===
        header_info = {
            "ID": {
                "label": tr("skill_editor.field.id"),
                "tooltip": "技能在資料表中的唯一識別碼，通常不可修改。"
            },
            "Code": {
                "label": tr("skill_editor.field.code"),
                "tooltip": "內部使用的技能代碼，用於程式判斷。"
            },
            "attack_type": {
                "label": tr("skill_editor.field.attack_type"),
                "tooltip": "選擇攻擊類型：magic 為魔法攻擊，physical 為物理攻擊。"
            },
            "Slv": {
                "label": tr("skill_editor.field.skill_level"),
                "tooltip": "此欄可填入技能等級對應數值。(不輸入時不顯示在下拉式選單)"
            },
            "Calculation": {
                "label": tr("skill_editor.field.calculation"),
                "tooltip": "技能傷害或效果的計算公式，可使用 BaseLv、Sklv 等變數。"
            },
            "element": {
                "label": tr("skill_editor.field.element"),
                "tooltip": "無屬性物理技能可依武器帶入；勾選不受投擲武器影響時，忽略投擲物品屬性。"
            },
            "hits": {
                "label": tr("skill_editor.field.hits"),
                "tooltip": "技能打擊次數。(負值為總傷害/次數)"
            },
            "Critical_hit": {
                "label": tr("skill_editor.field.critical_hit"),
                "tooltip": "設定爆擊倍率，例如 0.5 代表半爆擊；設定命中增傷設定0；負數代表兩者不啟用。"
            },
            "combo": {
                "label": tr("skill_editor.field.combo"),
                "tooltip": "此技能觸發的下一個公式。"
            },
            "combo_element": {
                "label": tr("skill_editor.field.combo_element"),
                "tooltip": "連段技能的屬性。"
            },
            "combo_hits": {
                "label": tr("skill_editor.field.combo_hits"),
                "tooltip": "連段技能的打擊次數。(負值為總傷害/次數)"
            },
            "combo_Special_Calculation": {
                "label": tr("skill_editor.field.combo_special_calculation"),
                "tooltip": "觸發特殊條件下的技能公式，會覆蓋連段公式。"
            },
            "Special_Calculation": {
                "label": tr("skill_editor.field.special_calculation"),
                "tooltip": "觸發特殊條件下的技能公式，會覆蓋一般公式。"
            },
            "monster_race": {
                "label": tr("skill_editor.field.monster_race"),
                "tooltip": "怪物種族觸發特別公式。"
            },
            "skill_buff": {
                "label": tr("skill_editor.field.skill_buff"),
                "tooltip": "目前技能觸發的特殊技能 ID（例如狀態技能）。"
            },
            "Special_Critical_hit": {
                "label": tr("skill_editor.field.special_critical_hit"),
                "tooltip": "觸發特殊條件爆擊倍率，例如 0.5 代表半爆擊；設定命中增傷設定0；負數代表兩者不啟用。"
            },
            "decay_hits": {
                "label": tr("skill_editor.field.decay_hits"),
                "tooltip": "設定每段的遞增或遞減次數，例如 4 代表 4 段。"
            },
            "bonus_add": {
                "label": tr("skill_editor.field.bonus_add"),
                "tooltip": "起始加成（或乘數），可輸入 +800 或 *1。"
            },
            "bonus_step": {
                "label": tr("skill_editor.field.bonus_step"),
                "tooltip": "每段遞增/減的變化量，例如 -100 或 +0.1。"
            },
            "Rangedamage": {
                "label": tr("skill_editor.field.rangedamage"),
                "tooltip": "技能套用遠距傷害計算。"
            },
            "Delayed_Rangedamage": {
                "label": tr("skill_editor.field.delayed_rangedamage"),
                "tooltip": "遠距傷害移到def後計算。"
            },
            "half_bypass_def": {
                "label": tr("skill_editor.field.half_bypass_def"),
                "tooltip": "無視後DEF乘算，數字加算到前DEF。"
            },
            "half_bypass_res": {
                "label": tr("skill_editor.field.half_bypass_res"),
                "tooltip": "無視RES"
            },
            "special_wprange": {
                "label": tr("skill_editor.field.special_wprange"),
                "tooltip": "裝備該類型的武器自動轉換遠傷。"
            },
            "skill_SpecialATK": {
                "label": tr("skill_editor.field.skill_special_atk"),
                "tooltip": "綠光減傷前加算。"
            },
            "skill_cannon": {
                "label": tr("skill_editor.field.skill_cannon"),
                "tooltip": "計算公式加入砲彈ATK。"
            }

        }


        self.ignore_projectile_element_checkbox = QCheckBox("不受投擲武器影響")
        self.ignore_projectile_element_checkbox.setToolTip("勾選後忽略投擲物品屬性，改採武器屬性；未勾選時投擲物品優先，砲彈另需勾選砲彈ATK。")
        self.field_edits["ignore_projectile_element"] = self.ignore_projectile_element_checkbox
        self.magic_projectile_element_checkbox = QCheckBox("受投擲武器影響")
        self.magic_projectile_element_checkbox.setToolTip("魔法技能預設保留技能屬性；勾選後採投擲物品屬性，不繼承武器屬性。")
        self.field_edits["magic_projectile_element"] = self.magic_projectile_element_checkbox
        # 建立欄位編輯器
        for header in self.headers:
            if header.strip().lower() in ("ignore_projectile_element", "magic_projectile_element"):
                continue
            if header.lower() == "name":
                continue

            # 取得中文名稱與提示文字
            info = header_info.get(header, {})
            display_name = info.get("label", header)
            tooltip_text = info.get("tooltip", "")

            label_title = QLabel(f"{display_name}：")

            # 有提示文字就加上 tooltip
            if tooltip_text:
                label_title.setToolTip(tooltip_text)

            # 建立編輯欄位（例：QLineEdit 或 QComboBox）
            if header.lower() == "attack_type":
                edit_field = QComboBox()                
                edit_field.addItem("物理", "physical")
                edit_field.addItem("魔法", "magic")
                edit_field.addItem("龍息", "d_b")
                edit_field.addItem("護盾", "shield")

            elif header.lower() in ("element","combo_element"):
                edit_field = QComboBox()
                element_options = [
                    ("", None),
                    ("無", 0), ("水", 1), ("地", 2), ("火", 3), ("風", 4),
                    ("毒", 5), ("聖", 6), ("暗", 7), ("念", 8), ("不死", 9),
                ]
                for label, code in element_options:
                    edit_field.addItem(label, code)
            
            elif header.lower() == "monster_race":
                race_options = [
                    ("", None),  # 空白
                    ("無形", 0), ("不死", 1), ("動物", 2), ("植物", 3), ("昆蟲", 4),
                    ("魚貝", 5), ("惡魔", 6), ("人形", 7), ("天使", 8), ("龍族", 9),
                ]
                edit_field = MultiComboField(race_options)

            elif header.lower() == "special_wprange":
                WPClass_options = [
                    ("", None),  # 空白
                    ("短劍", 1), ("單手劍", 2), ("雙手劍", 3), ("單手矛", 4),("雙手矛", 5),
                    ("單手斧", 6), ("雙手斧", 7), ("鈍器", 8), ("單手仗", 10), ("拳套", 12),
                    ("樂器", 13), ("鞭子", 14), ("書", 15),("拳刃", 16), ("雙手仗", 23),
                    ("弓", 11), ("左輪手槍", 17), ("來福槍", 18), ("格林機關槍", 19), ("霰彈槍", 20), ("榴彈槍", 21), ("風魔飛鏢", 22),
                ]
                edit_field = MultiComboField(WPClass_options)

            # ★★★ 用勾選框 ★★★
            elif header.lower() in ("rangedamage","half_bypass_def","half_bypass_res","skill_cannon","delayed_rangedamage","ignore_projectile_element","magic_projectile_element"):
                edit_field = QCheckBox()
            else:
                edit_field = QLineEdit()
                if header.lower() in ["id", "code"]:
                    edit_field.setReadOnly(True)
                    edit_field.setStyleSheet(
                        "background-color: palette(alternate-base); color: palette(mid);"
                    )

            self.field_edits[header] = edit_field
            if header.strip().lower() == "attack_type":
                edit_field.currentIndexChanged.connect(self._update_projectile_element_checkbox)
            if header.strip().lower() == "element":
                element_row = QWidget()
                element_layout = QHBoxLayout(element_row)
                element_layout.setContentsMargins(0, 0, 0, 0)
                element_layout.addWidget(edit_field)
                element_layout.addWidget(self.ignore_projectile_element_checkbox)
                element_layout.addWidget(self.magic_projectile_element_checkbox)
                self.form.addRow(label_title, element_row)
            else:
                self.form.addRow(label_title, edit_field)

        if self.filtered_rows:
            self.update_fields(0)

    def _update_projectile_element_checkbox(self, *_):
        attack = next((widget for header, widget in self.field_edits.items()
                       if header.strip().lower() == "attack_type"), None)
        magic = attack is not None and attack.currentData() == "magic"
        self.ignore_projectile_element_checkbox.setVisible(not magic)
        self.magic_projectile_element_checkbox.setVisible(magic)

    def filter_names(self, text):
        """模糊搜尋 Name"""
        self.filtered_rows = [row for row in self.all_rows if text.lower() in row[self.name_index].lower()]
        self.name_combo.clear()
        self.name_combo.addItems([row[self.name_index].strip() for row in self.filtered_rows])
        if self.filtered_rows:
            self.update_fields(0)
        else:
            for widget in self.field_edits.values():
                if isinstance(widget, QLineEdit):
                    widget.setText("")
                elif isinstance(widget, QComboBox):
                    widget.setCurrentIndex(-1)  # 清空選擇（沒有選項）


    def update_fields(self, index):
        if index < 0 or index >= len(self.filtered_rows):
            return
        row = self.filtered_rows[index]
        for i, header in enumerate(self.headers):
            key = header.strip().lower()
            if key == "name":
                continue
            if header in self.field_edits:
                value = row[i] if i < len(row) else ""
                widget = self.field_edits[header]

                # monster_race（MultiComboField，多值）
                #if isinstance(widget, MultiComboField) and key == "monster_race":
                if isinstance(widget, MultiComboField) and key in ("monster_race","special_wprange"):
                    txt = str(value).strip()
                    if not txt:
                        widget.set_values([])  # 顯示 1 個空白下拉
                    else:
                        import re
                        parts = re.split(r'[,\|;/\s]+', txt)
                        vals = []
                        for p in parts:
                            if not p:
                                continue
                            try:
                                vals.append(int(float(p)))   # 數字優先
                            except:
                                vals.append(p)               # 兼容舊中文
                        widget.set_values(vals)
                    continue

                # element（單值 QComboBox）
                if isinstance(widget, QComboBox) and key in ("element","combo_element"):
                    txt = str(value).strip()
                    if txt == "":
                        idx = widget.findData(None)  # 空白
                    else:
                        try:
                            num = int(float(txt))
                            idx = widget.findData(num)
                        except:
                            # 舊資料若是中文
                            idx = widget.findText(txt)
                    widget.setCurrentIndex(idx if idx >= 0 else widget.findData(None))
                    continue

                if isinstance(widget, QComboBox) and key == "attack_type":
                    txt = ("" if value is None else str(value)).strip()
                    if txt == "":
                        # 若下拉有空白選項
                        idx = widget.findData(None)
                        if idx < 0:
                            idx = widget.findText("")
                    else:
                        # 先找英文 userData（magic/physical）
                        idx = widget.findData(txt.lower())
                        if idx < 0:
                            # 舊資料可能是中文 → 映射到英文再找
                            zh2en = {"魔法": "magic", "物理": "physical", "龍息":"d_b" , "護盾":"shield"}
                            mapped = zh2en.get(txt)
                            if mapped:
                                idx = widget.findData(mapped)
                        if idx < 0:
                            # 最後相容：用顯示文字找
                            idx = widget.findText(txt)
                    widget.setCurrentIndex(idx if idx >= 0 else 0)
                    continue

                if isinstance(widget, QCheckBox) and key in ("rangedamage","half_bypass_def","half_bypass_res","skill_cannon","delayed_rangedamage","ignore_projectile_element","magic_projectile_element"):
                    widget.setChecked(str(value).strip() in ("1", "true", "True"))
                    continue


                # 其它欄位照舊
                if isinstance(widget, QComboBox):
                    idx = widget.findText(str(value))
                    widget.setCurrentIndex(idx if idx >= 0 else 0)
                else:
                    widget.setText(str(value))

        self._update_projectile_element_checkbox()


    def save_changes(self, close_after=True):
        index = self.name_combo.currentIndex()
        if index < 0 or index >= len(self.filtered_rows):
            QMessageBox.warning(self, tr("message.title.error"), tr("message.select_name_first"))
            return

        row = self.filtered_rows[index]
        for i, header in enumerate(self.headers):
            key = header.strip().lower()
            if key == "name":
                continue
            if header in self.field_edits:
                widget = self.field_edits[header]

                # 只讀跳過
                if isinstance(widget, QLineEdit) and widget.isReadOnly():
                    continue

                # ✅ 強制規格：element / monster_race 只寫數字；沒選就空白
                if key in ("element","combo_element") and isinstance(widget, QComboBox):
                    data = widget.currentData()
                    new_value = "" if (data is None or str(data) == "") else str(int(data))

                elif key in ("monster_race","special_wprange") and hasattr(widget, "get_values"):
                    vals = widget.get_values()  # e.g. [0,5,9] 或 []
                    # 過濾成純數字字串
                    nums = []
                    for v in vals:
                        if v is None or str(v).strip() == "":
                            continue
                        try:
                            nums.append(str(int(v)))
                        except:
                            # 若意外拿到中文，直接忽略以避免寫中文
                            continue
                    new_value = ",".join(nums) if nums else ""

                # 其他欄位照舊；attack_type 依你規格存英文
                elif isinstance(widget, QComboBox) and key == "attack_type":
                    new_value = widget.currentData()  # "magic"/"physical"
                elif isinstance(widget, QComboBox):
                    new_value = widget.currentText()
                elif isinstance(widget, QCheckBox) and key in ("rangedamage","half_bypass_def","half_bypass_res","skill_cannon","delayed_rangedamage","ignore_projectile_element","magic_projectile_element"):
                    new_value = "1" if widget.isChecked() else "0"

                else:
                    new_value = widget.text()

                if i < len(row):
                    row[i] = new_value
                else:
                    row.append(new_value)


        # 這裡很重要：要把這筆 row 寫回 self.data 對應的那一筆
        id_index = self.headers.index("ID")
        row_id = row[id_index]
        for i, drow in enumerate(self.data):
            if drow[id_index] == row_id:
                self.data[i] = row[:]  # 或用 copy()
                break

        # 這裡才進行存檔，寫 self.data
        try:
            with open(self.file_path, "w", newline='', encoding='utf-8-sig') as csvfile:
                writer = csv.writer(csvfile)
                writer.writerow(self.headers)
                writer.writerows(self.data)
            load_skill_map("data/skillneme.csv")   # 重新載入技能列表
            if close_after:
                self.close()
        except Exception as e:
            QMessageBox.critical(self, tr("message.title.error"), tr("message.save_failed", error=e))
        # 讓主畫面即時看到變更，並選到當前編輯的技能
        self._refresh_and_select_in_main()


    def closeEvent(self, event):
        try:
            self._refresh_and_select_in_main()
        except Exception as e:
            print(f"[CSVEditor.closeEvent] 刷新/選取失敗：{e}")

        # 重新計算
        try:
            app = getattr(self, "app_instance", None)
            if app:
                setattr(app, "_last_calc_state", None)
                if hasattr(app, "trigger_total_effect_update"):
                    app.trigger_total_effect_update()
                elif hasattr(app, "replace_custom_calc_content"):
                    app.replace_custom_calc_content()
        except Exception as e:
            print(f"[CSVEditor.closeEvent] 重新計算失敗：{e}")

        super().closeEvent(event)


    def _refresh_and_select_in_main(self):
        """重建主畫面 skill_box，並用目前編輯列的 ID 精準選取。"""
        try:
            # 取出編輯器目前指到的那筆資料 ID
            idx_in_editor = self.name_combo.currentIndex()
            row_id = None
            if 0 <= idx_in_editor < len(self.filtered_rows):
                id_index = self.headers.index("ID")
                row = self.filtered_rows[idx_in_editor]
                if id_index < len(row):
                    row_id = row[id_index]

            app = getattr(self, "app_instance", None)
            if not app or not hasattr(app, "skill_box"):
                print("[CSVEditor] 找不到 app_instance 或 skill_box")
                return

            # 清除主畫面舊的關鍵字，避免被過濾掉
            if hasattr(app, "skill_filter_input"):
                app.skill_filter_input.blockSignals(True)
                app.skill_filter_input.clear()
                app.skill_filter_input.blockSignals(False)

            # 重建技能清單（需先把主畫面 filter_skills 掛到 self，前面你已做）
            if hasattr(app, "filter_skills"):
                app.filter_skills()

            # 用 ID（userData）精準選取；型別不一致時會嘗試轉型
            if row_id is not None:
                skill_box = app.skill_box
                idx = skill_box.findData(row_id)

                if idx == -1:
                    # 嘗試轉型再找
                    try_ids = []
                    try:
                        try_ids.append(int(row_id))
                    except:
                        pass
                    try_ids.append(str(row_id))
                    for cand in try_ids:
                        idx = skill_box.findData(cand)
                        if idx != -1:
                            break

                if idx != -1:
                    skill_box.setCurrentIndex(idx)
                else:
                    # 退而求其次，用名稱比對
                    name_txt = self.name_combo.currentText().strip()
                    name_idx = skill_box.findText(name_txt)
                    if name_idx != -1:
                        skill_box.setCurrentIndex(name_idx)
                    else:
                        print(f"[CSVEditor] skill_box 找不到 ID={row_id} 或名稱='{name_txt}'")

        except Exception as e:
            print(f"[CSVEditor] _refresh_and_select_in_main 失敗：{e}")


def open_skill_editor(app_instance=None):
    global skill_editor  

    if skill_editor is None or not skill_editor.isVisible():
        skill_editor = CSVEditor(r"data\skillneme.csv", parent=app_instance)
        skill_editor.app_instance = app_instance

        if app_instance:
            parent_pos = app_instance.pos()
            skill_editor.move(parent_pos.x() + 280,
                              parent_pos.y() + 75)

        skill_editor.show()
    else:
        skill_editor.raise_()
        skill_editor.activateWindow()

    # === 設定編輯器的 name_combo 下拉式 ===
    if app_instance and hasattr(app_instance, "skill_box"):
        try:
            skill_name = app_instance.skill_box.currentText().strip()
            if skill_name:
                idx = skill_editor.name_combo.findText(skill_name)
                if idx != -1:
                    skill_editor.name_combo.setCurrentIndex(idx)
                else:
                    print(f"[open_skill_editor] 編輯器內找不到技能：{skill_name}")
        except Exception as e:
            print(f"[open_skill_editor] 設定編輯器下拉式失敗：{e}")


class FileSelectionDialog(QDialog):#刪除清單
    """
    彈出多選檔案清單：
    files: [(檔名, 預設是否勾選)]
    base_path: 檔案所在資料夾
    """
    def __init__(self, files, base_path, parent=None, program_update_info=None,
                 update_mode="online_only"):
        super().__init__(parent)
        self.program_update_info = program_update_info or {}
        self.has_program_update = bool(self.program_update_info.get("available"))
        self.update_mode = update_mode

        self.setWindowTitle("更新資料" if update_mode != "local_only" else tr("window.delete_files"))
        self.resize(500, 500)

        self.base_path = base_path
        self.checkboxes = []
        self.update_program_checkbox = None

        layout = QVBoxLayout(self)

        desc_lines = (["預設勾選內容與 GitHub 不同或缺少的檔案。下載驗證成功後才會替換原檔。"]
                      if update_mode != "local_only" else [tr("message.update_file_selection_tip")])
        if self.update_mode == "local_only":
            desc_lines.append(tr(
                "message.local_mode_update_selection_tip",
                "本機來源模式會直接勾選所有可由本機重建的資料，不判斷是否過時；其他檔案維持未勾選。",
            ))
        if self.has_program_update:
            local_ver = self.program_update_info.get("local_ver", tr("label.current_version"))
            remote_ver = self.program_update_info.get("remote_ver", tr("label.latest_version"))
            desc_lines.append(tr("message.program_update_available", local_ver=local_ver, remote_ver=remote_ver))
        elif not files:
            desc_lines.append(tr("message.no_data_files_to_delete"))

        desc_label = QLabel("\n".join(desc_lines))
        desc_label.setWordWrap(True)
        layout.addWidget(desc_label)

        if self.has_program_update:
            local_ver = self.program_update_info.get("local_ver", tr("label.current_version"))
            remote_ver = self.program_update_info.get("remote_ver", tr("label.latest_version"))
            self.update_program_checkbox = QCheckBox(
                tr("checkbox.sync_program_update", local_ver=local_ver, remote_ver=remote_ver)
            )
            self.update_program_checkbox.setChecked(True)
            layout.addWidget(self.update_program_checkbox)

            release_url = self.program_update_info.get("release_url")
            if release_url:
                link = QLabel(tr("label.release_link_html", release_url=release_url))
                link.setOpenExternalLinks(True)
                layout.addWidget(link)

        # === scroll area ===
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        vbox = QVBoxLayout(content)

        for filename, default_checked in files:
            full_path = os.path.join(base_path, filename)
            if os.path.exists(full_path):
                mtime = datetime.fromtimestamp(os.path.getmtime(full_path))
                date_str = mtime.strftime("%Y-%m-%d %H:%M")
            else:
                date_str = tr("label.not_exists")

            cb = QCheckBox(f"{filename}    ({date_str})")
            cb.setChecked(default_checked)
            vbox.addWidget(cb)
            self.checkboxes.append((filename, cb))

        content.setLayout(vbox)
        scroll.setWidget(content)
        layout.addWidget(scroll)

        # === bottom buttons ===
        btn_box = QHBoxLayout()
        if self.has_program_update and not files:
            ok_text = tr("button.update_program")
        elif self.has_program_update:
            ok_text = "更新資料與程式" if update_mode != "local_only" else tr("button.delete_and_update")
        else:
            ok_text = "更新資料" if update_mode != "local_only" else tr("button.delete")

        ok_btn = QPushButton(ok_text)
        cancel_btn = QPushButton(tr("button.cancel"))

        ok_btn.clicked.connect(self.accept)
        cancel_btn.clicked.connect(self.reject)

        btn_box.addWidget(ok_btn)
        btn_box.addWidget(cancel_btn)
        layout.addLayout(btn_box)

    def get_selected_files(self):
        """回傳使用者勾選的檔案名稱 list"""
        return [
            filename
            for filename, cb in self.checkboxes
            if cb.isChecked()
        ]

    def want_program_update(self):
        return bool(self.update_program_checkbox and self.update_program_checkbox.isChecked())


# Stage 3 Desktop -> Core Lua parser wrapper
def parse_lua_effects_with_variables(
    block_text,
    refine_inputs,
    get_values,
    grade,
    unit_map,
    size_map,
    effect_map,
    hide_unrecognized=False,
    hide_physical=False,
    hide_magical=False,
    current_location_slot=None,
    context=None,
):
    if context is None:
        context = build_desktop_calculation_context()

    return core_parse_lua_effects_with_variables(
        block_text,
        refine_inputs,
        get_values,
        grade,
        unit_map,
        size_map,
        effect_map,
        hide_unrecognized=hide_unrecognized,
        hide_physical=hide_physical,
        hide_magical=hide_magical,
        current_location_slot=current_location_slot,
        context=context,
        dependencies=build_desktop_core_dependencies(),
    )


def convert_description_to_html(description_lines):#視覺化說明欄
    html_lines = []
    color_stack = []

    for line in description_lines:
        result = ""
        i = 0
        while i < len(line):
            if line[i] == "^" and i + 6 < len(line):
                color_code = line[i+1:i+7]
                if re.fullmatch(r"[0-9a-fA-F]{6}", color_code):
                    result += f'<span style="color:#{color_code}">'
                    color_stack.append("</span>")
                    i += 7
                    continue
            result += line[i]
            i += 1

        # 關閉所有尚未關閉的 <span>
        while color_stack:
            result += color_stack.pop()
        html_lines.append(result)

    return "<br>".join(html_lines)

def _run_grfcl_lub_decompile(lub_path, output_path, *, encoding=None):
    """使用 GrfCL.exe 將 LUB 反編譯成 LUA。

    encoding=None: 一般 LUB，直接使用 -lubDecompile。
    encoding="65001": iteminfo_new.lub 專用，先設定 UTF-8 code page。
    """
    if not os.path.exists(lub_path):
        QMessageBox.critical(None, tr("message.title.error"), tr("message.lub_file_not_found", path=lub_path))
        return False

    grfcl_exe = os.path.join(get_app_base_dir(), "APP", "GrfCL.exe")
    if not os.path.exists(grfcl_exe):
        QMessageBox.critical(None, tr("message.title.error"), f"找不到 GrfCL.exe：{grfcl_exe}")
        return False

    lub_path = os.path.abspath(lub_path)
    output_path = os.path.abspath(output_path)
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    args = [grfcl_exe]
    if encoding is not None:
        args += ["-encoding", str(encoding)]
    args += ["-lubDecompile", lub_path, output_path]

    try:
        # iteminfo_new 需要 -encoding 65001。GrfCL 的 -encoding 在 GUI 程式
        # 沒有 console 時可能報「控制代碼無效」，Windows 下給它獨立 console。
        creationflags = 0
        if encoding is not None and sys.platform == "win32":
            creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)

        result = subprocess.run(
            args,
            cwd=get_app_base_dir(),
            check=False,
            creationflags=creationflags,
        )

        if result.returncode != 0:
            mode = f"-encoding {encoding} " if encoding is not None else ""
            QMessageBox.critical(
                None,
                tr("message.title.decompile_failed"),
                f"GrfCL {mode}-lubDecompile 失敗，exit code: {result.returncode}\n{lub_path}",
            )
            return False

        if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
            QMessageBox.critical(
                None,
                tr("message.title.decompile_failed"),
                f"GrfCL 未產生有效的 LUA：{output_path}",
            )
            return False

        mode = f"(-encoding {encoding})" if encoding is not None else ""
        print(f"✨ LUB 已由 GrfCL{mode} 反編譯 -> {output_path}")
        return True

    except OSError as e:
        QMessageBox.critical(None, tr("message.title.decompile_failed"), str(e))
        return False


def decompile_lub(lub_path, output_path):
    """一般 LUB：只使用 GrfCL.exe -lubDecompile，不指定 encoding。"""
    return _run_grfcl_lub_decompile(lub_path, output_path, encoding=None)


def decompile_iteminfo_with_grfcl(lub_path, output_path):
    """iteminfo_new.lub：使用 GrfCL.exe -encoding 65001 -lubDecompile。"""
    return _run_grfcl_lub_decompile(lub_path, output_path, encoding="65001")


def parse_lub_file(filename, existing_items=None, duplicate_mode="skip"):  # Desktop 相容 wrapper
    try:
        return core_parse_lub_file(
            filename,
            existing_items=existing_items,
            duplicate_mode=duplicate_mode,
        )
    except FileNotFoundError:
        # UI 顯示責任留在 Desktop；ro_core.py 不依賴 PySide6。
        QMessageBox.critical(
            None,
            tr("message.title.error"),
            tr("message.file_not_found", filename=filename),
        )
        return existing_items if existing_items is not None else {}


def load_skill_delay_lua(filename) -> str:
    try:
        with open(filename, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        print("讀取 skilldelaylist.lua 失敗:", e)
        return ""


class PreferencesDialog(QDialog):
    def __init__(
        self,
        current_mode: str,
        current_api_key: str = "",
        current_load_kro_data: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(tr("window.preferences"))
        self.resize(360, 300)

        layout = QVBoxLayout(self)

        # 模式選單
        hl = QHBoxLayout()
        hl.addWidget(QLabel(tr("label.update_mode")))
        self.mode_combo = QComboBox()
        options = [
            ("線上來源", "online_only"),
            ("本機來源", "local_only"),
        ]
        for text, val in options:
            self.mode_combo.addItem(text, userData=val)

        idx = self.mode_combo.findData(current_mode or "online_only")
        self.mode_combo.setCurrentIndex(idx if idx >= 0 else 0)

        hl.addWidget(self.mode_combo)
        layout.addLayout(hl)
        
        # 說明
        tip = QLabel(tr("label.update_mode_tip"))
        tip.setWordWrap(True)
        layout.addWidget(tip)
        # KRO 裝備資料為選用來源；未勾選時不下載、不檢查也不載入兩個 KRO 檔案。
        self.load_kro_cb = QCheckBox(
            tr("checkbox.load_kro_equipment_data", "載入 KRO 裝備資料")
        )
        self.load_kro_cb.setChecked(bool(current_load_kro_data))
        self.load_kro_cb.setToolTip(
            tr(
                "tooltip.load_kro_equipment_data",
                "啟用後會下載並載入 KRO_itemInfo_true.lua 與 KRO_equipmentproperties.lua。",
            )
        )
        layout.addWidget(self.load_kro_cb)

        # ✅ 新增：API Key
        ak = QHBoxLayout()
        ak.addWidget(QLabel(tr("label.api_key")))
        self.api_edit = QLineEdit()
        self.api_edit.setPlaceholderText(tr("placeholder.api_key"))
        self.api_edit.setText(current_api_key or "")
        self.api_edit.setEchoMode(QLineEdit.EchoMode.Password)  # 預設隱藏
        ak.addWidget(self.api_edit)
        layout.addLayout(ak)

        self.show_key_cb = QCheckBox(tr("checkbox.show"))
        self.show_key_cb.toggled.connect(self._toggle_api_visible)
        layout.addWidget(self.show_key_cb)
        # 說明
        keytip = QLabel(tr("label.api_key_tip"))
        keytip.setWordWrap(True)
        layout.addWidget(keytip)


        # 按鈕
        btns = QHBoxLayout()
        ok_btn = QPushButton(tr("button.ok"))
        cancel_btn = QPushButton(tr("button.cancel"))
        ok_btn.clicked.connect(self.accept)
        cancel_btn.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(ok_btn)
        btns.addWidget(cancel_btn)
        layout.addLayout(btns)

    def _toggle_api_visible(self, checked: bool):
        self.api_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )

    def selected_mode(self) -> str:
        return self.mode_combo.currentData()

    def api_key(self) -> str:
        return self.api_edit.text().strip()

    def should_load_kro_data(self) -> bool:
        return self.load_kro_cb.isChecked()


# Next UI v62: External Skin editor; writes user-owned skins/*.json only.
SKIN_COLOR_FIELDS = (
    ("window", "視窗與主背景"),
    ("base", "輸入框／內容底色"),
    ("alternate", "交錯區塊／次要底色"),
    ("button", "按鈕／Box 底色"),
    ("text", "主要文字"),
    ("muted", "次要／停用文字"),
    ("border", "邊框與分隔線"),
    ("highlight", "選取／重點色"),
    ("highlighted", "選取文字"),
    ("tooltip", "提示框底色"),
    ("light", "高光／淺色邊緣"),
    ("shadow", "陰影／深色邊緣"),
)


class SkinEditorDialog(QDialog):
    """Edit both palette modes; non-destructive preview and save-as-new JSON."""

    def __init__(self, selected_skin=UI_SKIN_FLUENT, parent=None):
        super().__init__(parent)
        self.setWindowTitle("自訂 Skin 編輯器")
        self.resize(710, 660)
        self.saved_skin_id = None
        self.deleted_skin_ids = []
        self._available = available_ui_skins()
        self._colors = {mode: {} for mode in ("light", "dark")}
        self._color_buttons = {mode: {} for mode in ("light", "dark")}
        layout = QVBoxLayout(self)

        intro = QLabel("選擇範本後，可分別修改明亮與暗黑模式。預覽不影響主程式；可選擇覆寫已存檔的自訂 Skin，或另存為新 Skin。")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        top = QHBoxLayout()
        top.addWidget(QLabel("基礎 Skin"))
        self.source_combo = QComboBox()
        for skin_id, spec in self._available.items():
            self.source_combo.addItem(spec.get("name", skin_id), skin_id)
        top.addWidget(self.source_combo, 1)
        self.delete_button = QPushButton("刪除自訂 Skin")
        self.delete_button.clicked.connect(self._delete_skin)
        top.addWidget(self.delete_button)
        layout.addLayout(top)
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("自訂名稱"))
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("例如：我的藍灰色")
        name_row.addWidget(self.name_input, 1)
        layout.addLayout(name_row)

        self.tabs = QTabWidget()
        for mode, label in (("light", "明亮配色"), ("dark", "暗黑配色")):
            page = QWidget()
            page_layout = QVBoxLayout(page)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            content = QWidget()
            grid = QGridLayout(content)
            for row, (key, title) in enumerate(SKIN_COLOR_FIELDS):
                grid.addWidget(QLabel(title), row, 0)
                button = QPushButton()
                button.setMinimumWidth(190)
                button.clicked.connect(lambda checked=False, m=mode, k=key: self._choose_color(m, k))
                grid.addWidget(button, row, 1)
                self._color_buttons[mode][key] = button
            grid.setColumnStretch(1, 1)
            scroll.setWidget(content)
            page_layout.addWidget(scroll)
            self.tabs.addTab(page, label)
        layout.addWidget(self.tabs, 1)

        layout.addWidget(QLabel("即時預覽（會展示背景、外框、焦點、選取與停用狀態）："))
        self.preview = QFrame()
        self.preview.setObjectName("skinPreviewRoot")
        preview_layout = QVBoxLayout(self.preview)
        preview_layout.setSpacing(7)
        preview_layout.setContentsMargins(12, 10, 12, 10)
        header = QHBoxLayout()
        self.preview_title = QLabel("ROItemSearchApp  ·  裝備查詢")
        self.preview_muted = QLabel("次要文字 / 停用說明")
        header.addWidget(self.preview_title)
        header.addStretch()
        header.addWidget(self.preview_muted)
        preview_layout.addLayout(header)
        tab_row = QHBoxLayout()
        self.preview_tab_active = QLabel("角色能力值")
        self.preview_tab_inactive = QLabel("裝備設定")
        self.preview_tab_alt = QLabel("效果解析")
        for tab in (self.preview_tab_active, self.preview_tab_inactive, self.preview_tab_alt):
            tab_row.addWidget(tab)
        tab_row.addStretch()
        preview_layout.addLayout(tab_row)
        field_row = QHBoxLayout()
        self.preview_input = QLineEdit("示範輸入 / 背景顏色")
        self.preview_button = QPushButton("一般按鈕")
        self.preview_selected_button = QPushButton("選取狀態")
        field_row.addWidget(self.preview_input, 1)
        field_row.addWidget(self.preview_button)
        field_row.addWidget(self.preview_selected_button)
        preview_layout.addLayout(field_row)
        bottom_row = QHBoxLayout()
        self.preview_selected = QLabel("✓ 已選取的項目")
        self.preview_alternate = QLabel("次要背景 / Box")
        self.preview_disabled = QPushButton("停用按鈕")
        self.preview_disabled.setEnabled(False)
        bottom_row.addWidget(self.preview_selected)
        bottom_row.addWidget(self.preview_alternate)
        bottom_row.addWidget(self.preview_disabled)
        preview_layout.addLayout(bottom_row)
        self.preview_hint = QLabel("提示框色彩 · 高光和陰影邊緣也會反映在預覽中")
        preview_layout.addWidget(self.preview_hint)
        layout.addWidget(self.preview)

        controls = QHBoxLayout()
        reset_btn = QPushButton("重載範本")
        reset_btn.clicked.connect(self._load_source)
        controls.addWidget(reset_btn)
        controls.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        controls.addWidget(cancel_btn)
        self.overwrite_button = QPushButton("儲存目前 Skin")
        self.overwrite_button.setToolTip("覆寫目前選取的自訂 Skin；儲存前會再次確認")
        self.overwrite_button.clicked.connect(self._overwrite_skin)
        controls.addWidget(self.overwrite_button)
        save_btn = QPushButton("儲存為新 Skin 並套用")
        save_btn.clicked.connect(self._save_skin)
        controls.addWidget(save_btn)
        layout.addLayout(controls)

        self.source_combo.currentIndexChanged.connect(self._load_source)
        self.tabs.currentChanged.connect(lambda _index: self._update_preview())
        index = self.source_combo.findData(normalize_ui_skin(selected_skin))
        if index >= 0:
            self.source_combo.setCurrentIndex(index)
        self._load_source()

    def _load_source(self, *_args):
        source_id = self.source_combo.currentData()
        is_custom = self._is_custom_skin(source_id)
        self.delete_button.setEnabled(is_custom)
        self.overwrite_button.setEnabled(is_custom)
        spec = self._available.get(source_id)
        if not spec:
            return
        self.name_input.setText(spec.get("name", "") if is_custom else "")
        self._colors = {mode: dict(spec[mode]) for mode in ("light", "dark")}
        for mode in ("light", "dark"):
            for key, _label in SKIN_COLOR_FIELDS:
                self._refresh_swatch(mode, key)
        self._update_preview()

    def _refresh_swatch(self, mode, key):
        color = self._colors[mode][key]
        button = self._color_buttons[mode][key]
        luminance = QColor(color).lightness()
        fg = "#ffffff" if luminance < 130 else "#171717"
        button.setText(color.upper())
        button.setStyleSheet(
            f"QPushButton {{ background-color: {color}; color: {fg}; "
            "border: 1px solid palette(mid); border-radius: 5px; padding: 4px; }"
        )

    def _choose_color(self, mode, key):
        current = QColor(self._colors[mode][key])
        picked = QColorDialog.getColor(current, self, "選擇顏色")
        if not picked.isValid():
            return
        self._colors[mode][key] = picked.name(QColor.NameFormat.HexRgb)
        self._refresh_swatch(mode, key)
        self._update_preview()

    @staticmethod
    def _is_custom_skin(skin_id):
        return isinstance(skin_id, str) and bool(re.fullmatch(r"custom-[a-z0-9_-]{1,43}", skin_id))

    def _delete_skin(self):
        skin_id = self.source_combo.currentData()
        if not self._is_custom_skin(skin_id):
            QMessageBox.warning(self, "無法刪除", "僅允許刪除由編輯器建立的 custom-*.json；內建 Skin 不可刪除。")
            return
        folder = os.path.realpath(_skins_directory())
        target = os.path.join(folder, skin_id + ".json")
        # Only delete real, direct children of skins/, never symlinks or external files.
        if (os.path.dirname(os.path.abspath(target)) != folder
                or os.path.islink(target) or not os.path.isfile(target)):
            QMessageBox.warning(self, "無法刪除", "找不到安全且有效的自訂 Skin 檔案。")
            return
        if not confirm_action(
            self, "確認刪除自訂 Skin",
            f"確定永久刪除「{self._available.get(skin_id, {}).get('name', skin_id)}」？\n"
            "刪除後無法復原，其他內建 Skin 不會受到影響。",
            anchor=self.delete_button,
        ):
            return
        try:
            # Check contents match selected ID before deleting.
            with open(target, "r", encoding="utf-8-sig") as stream:
                payload = json.load(stream)
            if payload.get("id") != skin_id:
                raise ValueError("檔案 ID 與選取 Skin 不符，已停止刪除。")
            os.remove(target)
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            QMessageBox.critical(self, "刪除失敗", str(exc))
            return
        self.deleted_skin_ids.append(skin_id)
        self._available = available_ui_skins()
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        for name, spec in self._available.items():
            self.source_combo.addItem(spec.get("name", name), name)
        self.source_combo.blockSignals(False)
        fallback = self.source_combo.findData(UI_SKIN_FLUENT)
        if fallback >= 0:
            self.source_combo.setCurrentIndex(fallback)
        self._load_source()

    def _update_preview(self):
        mode = "light" if self.tabs.currentIndex() == 0 else "dark"
        c = self._colors.get(mode, {})
        if not all(key in c for key, _ in SKIN_COLOR_FIELDS):
            return
        # Explicit QSS rules make every editable field visible in the sample,
        # without touching the application's stylesheet or widget geometry.
        self.preview.setStyleSheet(f"""
            QFrame#skinPreviewRoot {{
                background-color: {c['window']};
                border: 2px solid {c['shadow']}; border-top: 2px solid {c['light']};
                border-left: 2px solid {c['light']}; border-radius: 7px;
            }}
            QFrame#skinPreviewRoot QLabel {{
                color: {c['text']}; background: transparent; border: none;
                padding: 5px 8px;
            }}
            QFrame#skinPreviewRoot QLabel#previewMuted {{ color: {c['muted']}; }}
            QFrame#skinPreviewRoot QLabel#previewTabActive {{
                background: {c['button']}; border: 2px solid {c['highlight']};
                border-bottom: 3px solid {c['highlight']}; border-radius: 4px;
            }}
            QFrame#skinPreviewRoot QLabel#previewTabInactive {{
                background: {c['alternate']}; border: 1px solid {c['border']};
                border-radius: 4px;
            }}
            QFrame#skinPreviewRoot QLabel#previewTabAlt {{
                background: {c['base']}; border: 1px solid {c['border']};
                border-radius: 4px;
            }}
            QFrame#skinPreviewRoot QLineEdit {{
                background: {c['base']}; color: {c['text']};
                selection-background-color: {c['highlight']};
                selection-color: {c['highlighted']};
                border: 2px solid {c['highlight']}; border-radius: 5px; padding: 6px;
            }}
            QFrame#skinPreviewRoot QPushButton {{
                background: {c['button']}; color: {c['text']};
                border: 1px solid {c['border']}; border-radius: 5px; padding: 6px 10px;
            }}
            QFrame#skinPreviewRoot QPushButton#previewSelectedButton {{
                background: {c['highlight']}; color: {c['highlighted']};
                border: 2px solid {c['light']};
            }}
            QFrame#skinPreviewRoot QPushButton:disabled {{
                background: {c['alternate']}; color: {c['muted']};
                border: 1px solid {c['shadow']};
            }}
            QFrame#skinPreviewRoot QLabel#previewSelected {{
                background: {c['highlight']}; color: {c['highlighted']};
                border: 1px solid {c['light']}; border-radius: 4px;
            }}
            QFrame#skinPreviewRoot QLabel#previewAlternate {{
                background: {c['alternate']}; color: {c['text']};
                border: 1px solid {c['border']}; border-radius: 4px;
            }}
            QFrame#skinPreviewRoot QLabel#previewHint {{
                background: {c['tooltip']}; color: {c['text']};
                border: 1px solid {c['shadow']}; border-top: 1px solid {c['light']};
                border-radius: 4px;
            }}
        """)
        self.preview_muted.setObjectName("previewMuted")
        self.preview_tab_active.setObjectName("previewTabActive")
        self.preview_tab_inactive.setObjectName("previewTabInactive")
        self.preview_tab_alt.setObjectName("previewTabAlt")
        self.preview_selected_button.setObjectName("previewSelectedButton")
        self.preview_selected.setObjectName("previewSelected")
        self.preview_alternate.setObjectName("previewAlternate")
        self.preview_hint.setObjectName("previewHint")
        # Force styles to update after setting object names on first render.
        for widget in (self.preview_muted, self.preview_tab_active, self.preview_tab_inactive,
                       self.preview_tab_alt, self.preview_selected_button, self.preview_selected,
                       self.preview_alternate, self.preview_hint):
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()

    def _overwrite_skin(self):
        """覆寫目前選取的自訂 Skin；內建檔案絕不允許覆寫。"""
        skin_id = self.source_combo.currentData()
        if not self._is_custom_skin(skin_id):
            QMessageBox.warning(self, "不可覆寫", "內建 Skin 不允許修改原檔，請使用「儲存為新 Skin」。")
            return
        display_name = self.name_input.text().strip()
        if not display_name or len(display_name) > 80:
            QMessageBox.warning(self, "名稱無效", "自訂 Skin 名稱須為 1～80 個字元。")
            return
        folder = os.path.realpath(_skins_directory())
        target = os.path.join(folder, skin_id + ".json")
        if (os.path.dirname(os.path.abspath(target)) != folder
                or os.path.islink(target) or not os.path.isfile(target)):
            QMessageBox.warning(self, "無法儲存", "目前 Skin 檔案不存在或路徑不安全，無法覆寫。")
            return
        try:
            with open(target, "r", encoding="utf-8-sig") as stream:
                original = json.load(stream)
            if not isinstance(original, dict) or original.get("id") != skin_id:
                raise ValueError("Skin ID 與檔案內容不相符，已取消覆寫。")
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            QMessageBox.critical(self, "無法讀取原 Skin", str(exc))
            return
        if not confirm_action(
            self, "確認修改已存檔的 Skin",
            f"你正在修改已儲存的自訂 Skin：\n「{original.get('name', skin_id)}」\n\n"
            f"將覆寫檔案：skins/{skin_id}.json\n"
            "原本的配色會被取代，無法從編輯器復原。\n\n確定要儲存修改嗎？",
            anchor=self.overwrite_button,
        ):
            return
        payload = {
            "id": skin_id, "name": display_name,
            "light": dict(self._colors["light"]),
            "dark": dict(self._colors["dark"]),
        }
        # 避免寫到一半破壞原檔：先建立同目錄暫存檔，再原子置換。
        import tempfile
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".tmp",
                                             prefix=".skin-", dir=folder, delete=False) as stream:
                temp_path = stream.name
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            os.replace(temp_path, target)
            temp_path = None
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.critical(self, "覆寫失敗", str(exc))
            return
        finally:
            if temp_path is not None:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
        self.saved_skin_id = skin_id
        self.accept()

    def _save_skin(self):
        display_name = self.name_input.text().strip()
        if not display_name:
            QMessageBox.warning(self, "需要名稱", "請輸入自訂 Skin 名稱。")
            return
        if len(display_name) > 80:
            QMessageBox.warning(self, "名稱太長", "Skin 名稱請控制在 80 個字元以內。")
            return
        # Derive an ASCII identifier and filename, compatible with v61 scanner.
        stem = re.sub(r"[^a-z0-9_-]+", "-", display_name.lower()).strip("-_")[:35]
        if not stem or not stem[0].isalpha():
            stem = "custom"
        if not stem.startswith("custom-"):
            stem = "custom-" + stem
        folder = _skins_directory()
        try:
            os.makedirs(folder, exist_ok=True)
            skin_id = stem
            index = 2
            while os.path.exists(os.path.join(folder, skin_id + ".json")) or skin_id in available_ui_skins():
                skin_id = f"{stem[:40]}-{index}"
                index += 1
            payload = {
                "id": skin_id,
                "name": display_name,
                "light": dict(self._colors["light"]),
                "dark": dict(self._colors["dark"]),
            }
            target = os.path.join(folder, skin_id + ".json")
            # Exclusive create ensures even pre-existing/invalid skins aren't overwritten.
            with open(target, "x", encoding="utf-8") as output:
                json.dump(payload, output, ensure_ascii=False, indent=2)
                output.write("\n")
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "無法儲存 Skin", str(exc))
            return
        self.saved_skin_id = skin_id
        self.accept()


class UISettingsDialog(QDialog):
    """獨立的 UI 設定：介面縮放、文字大小與主題，不混在偏好設定。"""
    def __init__(
        self,
        current_ui_scale: float = DEFAULT_UI_SCALE_FACTOR,
        current_font_point_size: float = DEFAULT_APP_FONT_POINT_SIZE,
        current_ui_theme: str = UI_THEME_AUTO,
        current_ui_skin: str = UI_SKIN_FLUENT,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(tr("window.ui_settings", "UI 設定"))
        self.resize(380, 230)

        layout = QVBoxLayout(self)

        scale_row = QHBoxLayout()
        scale_row.addWidget(QLabel(tr("label.ui_scale", "介面縮放")))
        self.ui_scale_combo = QComboBox()
        scale_options = [
            ("50%", 0.5),
            ("75%", 0.75),
            ("100%", 1.0),
            ("125%", 1.25),
            ("150%", 1.5),
            ("175%", 1.75),
            ("200%", 2.0),
        ]
        for text, value in scale_options:
            self.ui_scale_combo.addItem(text, userData=value)

        current_ui_scale = normalize_ui_scale_factor(current_ui_scale)
        scale_idx = self.ui_scale_combo.findData(current_ui_scale)
        if scale_idx < 0:
            self.ui_scale_combo.addItem(f"{current_ui_scale * 100:g}%", userData=current_ui_scale)
            scale_idx = self.ui_scale_combo.count() - 1
        self.ui_scale_combo.setCurrentIndex(scale_idx)
        scale_row.addWidget(self.ui_scale_combo)
        layout.addLayout(scale_row)

        scale_tip = QLabel(
            tr("label.ui_scale_tip", "變更縮放倍率後，重新啟動程式才會生效。")
        )
        scale_tip.setWordWrap(True)
        layout.addWidget(scale_tip)

        font_row = QHBoxLayout()
        font_row.addWidget(QLabel(tr("label.ui_font_size", "文字大小")))
        self.ui_font_size_spin = QDoubleSpinBox()
        self.ui_font_size_spin.setRange(APP_FONT_POINT_SIZE_MIN, APP_FONT_POINT_SIZE_MAX)
        self.ui_font_size_spin.setDecimals(1)
        self.ui_font_size_spin.setSingleStep(0.5)
        self.ui_font_size_spin.setSuffix(" pt")
        self.ui_font_size_spin.setValue(normalize_app_font_point_size(current_font_point_size))
        font_row.addWidget(self.ui_font_size_spin)
        layout.addLayout(font_row)

        font_tip = QLabel(
            tr(
                "label.ui_font_size_tip",
                "文字大小由程式自行控制，不跟隨 Windows『文字大小』設定；預設為 11 pt。",
            )
        )
        font_tip.setWordWrap(True)
        layout.addWidget(font_tip)

        theme_row = QHBoxLayout()
        theme_row.addWidget(QLabel(tr("label.ui_theme", "介面主題")))
        self.ui_theme_combo = QComboBox()
        self.ui_theme_combo.addItem(tr("theme.auto", "自動（跟隨系統）"), UI_THEME_AUTO)
        self.ui_theme_combo.addItem(tr("theme.light", "淺色"), UI_THEME_LIGHT)
        self.ui_theme_combo.addItem(tr("theme.dark", "深色"), UI_THEME_DARK)
        theme_idx = self.ui_theme_combo.findData(normalize_ui_theme(current_ui_theme))
        self.ui_theme_combo.setCurrentIndex(theme_idx if theme_idx >= 0 else 0)
        theme_row.addWidget(self.ui_theme_combo)
        layout.addLayout(theme_row)

        skin_row = QHBoxLayout()
        skin_row.addWidget(QLabel("介面 Skin"))
        self.ui_skin_combo = QComboBox()
        for skin_id, spec in available_ui_skins().items():
            self.ui_skin_combo.addItem(str(spec.get("name") or skin_id), skin_id)
        if self.ui_skin_combo.count() == 0:
            self.ui_skin_combo.addItem("預設 Qt（請安裝 skins/ 檔案）", UI_SKIN_FLUENT)
        skin_idx = self.ui_skin_combo.findData(normalize_ui_skin(current_ui_skin))
        self.ui_skin_combo.setCurrentIndex(skin_idx if skin_idx >= 0 else 0)
        skin_row.addWidget(self.ui_skin_combo)
        layout.addLayout(skin_row)
        skin_note = QLabel("建立新 Skin：請使用主畫面上方的 Skin 選單 → 自訂 Skin／另存新檔。")
        skin_note.setWordWrap(True)
        layout.addWidget(skin_note)

        btns = QHBoxLayout()
        ok_btn = QPushButton(tr("button.ok"))
        cancel_btn = QPushButton(tr("button.cancel"))
        ok_btn.clicked.connect(self.accept)
        cancel_btn.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(ok_btn)
        btns.addWidget(cancel_btn)
        layout.addLayout(btns)

    def selected_ui_scale(self) -> float:
        return normalize_ui_scale_factor(self.ui_scale_combo.currentData())

    def selected_font_point_size(self) -> float:
        return normalize_app_font_point_size(self.ui_font_size_spin.value())

    def selected_ui_theme(self) -> str:
        return normalize_ui_theme(self.ui_theme_combo.currentData())

    def selected_ui_skin(self) -> str:
        return normalize_ui_skin(self.ui_skin_combo.currentData())


class AdaptiveWorkspaceTabBar(QTabBar):
    """工作空間分頁固定字級；空間不足時左右捲動，不縮小專案名稱。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setElideMode(Qt.TextElideMode.ElideNone)
        self.setUsesScrollButtons(True)
        self.setExpanding(False)
        font = self.font()
        font.setPointSizeF(11.0)
        self.setFont(font)

    def setTabText(self, index, text):
        super().setTabText(index, text)
        self.setTabToolTip(index, text)


class MovableWorkspaceTabBar(QTabBar):
    """三欄共用的分頁列；支援跨欄拖放，並依欄寬自動調整字級。"""

    MIME_TYPE = "application/x-ro-workspace-tab"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._press_pos = None
        self._press_index = -1
        self._base_point_size = max(9.0, self.font().pointSizeF())
        self._fit_pending = False
        self._applying_fit_font = False
        self.setAcceptDrops(True)
        self.setAutoHide(False)
        self.setMovable(False)  # 跨欄與同欄都由同一套拖放邏輯處理。
        self.setExpanding(False)
        self.setUsesScrollButtons(False)
        self.setElideMode(Qt.TextElideMode.ElideRight)
        self.setMinimumHeight(30)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def schedule_fit(self):
        """合併同一輪的多次版面變動，避免拖曳時反覆重算字級。"""
        if self._fit_pending:
            return
        self._fit_pending = True
        QTimer.singleShot(0, self._fit_labels)

    def _fit_labels(self):
        self._fit_pending = False
        if self.count() == 0 or self.width() < 50:
            return


        # 預留外框與原生捲動按鈕的安全空間。先縮小整列字級；只有分頁
        # 數量真的過多、縮到原本下限仍放不下時，才使用尾端省略與捲動。
        available = max(0, self.width() - 10)
        upper = min(12.0, self._base_point_size)
        chosen = 6.0
        fits = False
        for half_points in range(round(upper * 2), 11, -1):
            points = half_points / 2.0
            candidate = self.font()
            candidate.setPointSizeF(points)
            metrics = QFontMetricsF(candidate)
            total = 0.0
            for index in range(self.count()):
                icon_width = self.iconSize().width() + 4 if not self.tabIcon(index).isNull() else 0
                # 對應工作區 QSS 的左右 padding、margin、border，另留少量 HiDPI 誤差。
                total += metrics.horizontalAdvance(self.tabText(index)) + icon_width + 23
            if total <= available:
                chosen = points
                fits = True
                break

        if abs(self.font().pointSizeF() - chosen) > 0.1:
            fitted_font = self.font()
            fitted_font.setPointSizeF(chosen)
            self._applying_fit_font = True
            try:
                self.setFont(fitted_font)
            finally:
                self._applying_fit_font = False

        self.setElideMode(
            Qt.TextElideMode.ElideNone if fits else Qt.TextElideMode.ElideRight
        )
        self.updateGeometry()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.schedule_fit()

    def tabInserted(self, index):
        super().tabInserted(index)
        self.schedule_fit()

    def tabRemoved(self, index):
        super().tabRemoved(index)
        self.schedule_fit()

    def setTabText(self, index, text):
        super().setTabText(index, text)
        self.schedule_fit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            if self._applying_fit_font:
                return
            self._base_point_size = max(9.0, self.font().pointSizeF())
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.schedule_fit()

    def _tab_widget(self):
        return getattr(self, "workspace_tabs", None)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
            self._press_index = self.tabAt(self._press_pos)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._press_pos is None or self._press_index < 0 or
                not (event.buttons() & Qt.MouseButton.LeftButton)):
            super().mouseMoveEvent(event)
            return
        if ((event.position().toPoint() - self._press_pos).manhattanLength() <
                QApplication.startDragDistance()):
            super().mouseMoveEvent(event)
            return

        tabs = self._tab_widget()
        index = self._press_index
        self._press_pos = None
        self._press_index = -1
        if tabs is None or not 0 <= index < tabs.count():
            return

        page = tabs.widget(index)
        tab_id = str(page.property("workspaceTabId") or "")
        if not tab_id:
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(self.MIME_TYPE, tab_id.encode("utf-8"))
        drag.setMimeData(mime)
        preview = self.grab(self.tabRect(index))
        if not preview.isNull():
            drag.setPixmap(preview)
            drag.setHotSpot(event.position().toPoint() - self.tabRect(index).topLeft())
        drag.exec(Qt.DropAction.MoveAction)

    def mouseReleaseEvent(self, event):
        self._press_pos = None
        self._press_index = -1
        super().mouseReleaseEvent(event)

    def _accepts_workspace_drag(self, event):
        source = event.source()
        return (isinstance(source, MovableWorkspaceTabBar) and
                event.mimeData().hasFormat(self.MIME_TYPE))

    def _insertion_index(self, position):
        index = self.tabAt(position)
        if index < 0:
            return self.count()
        if position.x() > self.tabRect(index).center().x():
            index += 1
        return index

    def dragEnterEvent(self, event):
        if self._accepts_workspace_drag(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._accepts_workspace_drag(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        if not self._accepts_workspace_drag(event):
            event.ignore()
            return
        source_tabs = event.source()._tab_widget()
        target_tabs = self._tab_widget()
        owner = getattr(target_tabs, "workspace_owner", None)
        tab_id = bytes(event.mimeData().data(self.MIME_TYPE)).decode("utf-8")
        if (owner is None or source_tabs is None or
                not owner._move_workspace_tab_by_id(
                    tab_id, target_tabs, self._insertion_index(event.position().toPoint())
                )):
            event.ignore()
            return
        event.acceptProposedAction()

    def contextMenuEvent(self, event):
        index = self.tabAt(event.pos())
        tabs = self._tab_widget()
        owner = getattr(tabs, "workspace_owner", None)
        if index < 0 or owner is None:
            super().contextMenuEvent(event)
            return
        page = tabs.widget(index)
        tab_id = str(page.property("workspaceTabId") or "")
        menu = QMenu(self)
        for key, label in (("left", "移到左欄"), ("center", "移到中欄"), ("right", "移到右欄")):
            target = owner._workspace_tab_columns.get(key)
            action = menu.addAction(label)
            action.setEnabled(target is not tabs)
            action.triggered.connect(
                lambda checked=False, tid=tab_id, destination=target:
                owner._move_workspace_tab_by_id(tid, destination, destination.count())
            )
        menu.addSeparator()
        menu.addAction("還原預設分頁配置", owner._reset_workspace_tab_layout)
        menu.exec(event.globalPos())


class MovableWorkspaceTabWidget(QTabWidget):
    """具有一致外觀與跨欄拖放能力的工作區分頁容器。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.workspace_owner = None
        bar = MovableWorkspaceTabBar(self)
        bar.workspace_tabs = self
        self.setTabBar(bar)


# V19: only the popup is widened; the form's QComboBox geometry remains unchanged.

class ComboPopupWidthFilter(QObject):
    """Fit a QComboBox popup to its item text without changing the parent layout."""
    def __init__(self, combo, parent=None):
        super().__init__(parent or combo)
        self.combo = combo
        self.popup = combo.view().window()
        self.popup.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self.popup and event.type() == QEvent.Show:
            # Resize during Show: deferring this to the next event-loop turn
            # makes Qt briefly display the unbounded popup first.
            self._resize_popup()
        return False

    def _resize_popup(self):
        combo = self.combo
        popup = self.popup
        if not popup.isVisible() or combo.count() == 0:
            return
        try:
            fm = combo.view().fontMetrics()
            # Limit work for very large search result lists; sample beginning/end.
            n = combo.count()
            indexes = range(n) if n <= 1200 else list(range(600)) + list(range(n - 600, n))
            label_width = max((fm.horizontalAdvance(combo.itemText(i)) for i in indexes), default=0)
            # Text padding, item decoration, list inset and possible scroll bar.
            desired = max(combo.width(), label_width + 64)
            screen = combo.screen()
            available = screen.availableGeometry() if screen else None
            if available is None:
                return
            desired = min(desired, max(combo.width(), available.width() - 24))
            pos = popup.pos()
            x = min(pos.x(), available.right() - desired + 1)
            x = max(available.left(), x)
            # QComboBox sizes its popup against the monitor's available area,
            # which can be much taller than the app window. Constrain it to
            # the owning window so long item lists scroll inside that window.
            owner_rect = combo.window().frameGeometry().intersected(available)
            if owner_rect.isEmpty():
                owner_rect = available
            window_margin = 12
            max_height = max(80, owner_rect.height() - window_margin * 2)
            height = min(popup.height(), max_height)
            top = owner_rect.top() + window_margin
            bottom = owner_rect.bottom() - window_margin
            y = min(max(pos.y(), top), bottom - height + 1)
            # Constrain the actual QListView as well as its popup container;
            # otherwise the container can clip a full-height view without
            # activating its scrollbar on some platform styles.
            view = combo.view()
            view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            view.setMaximumHeight(max(1, max_height - 8))
            popup.setMaximumHeight(max_height)
            if popup.width() < desired or popup.height() > max_height or popup.x() != x or popup.y() != y:
                popup.setGeometry(x, y, desired, height)
            # QListView should use the enlarged popup width for item painting.
            if combo.view().minimumWidth() < desired - 4:
                combo.view().setMinimumWidth(desired - 4)
        except RuntimeError:
            pass  # The combo may have been deleted during page switching.


class CalculationStatusLabel(QLabel):
    """Show calculation failures immediately in a floating, non-modal card."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.error_message = ""
        self.error_card = None
        self._card_owner = None

    def set_error_message(self, message):
        self.error_message = str(message or "").strip()
        self.setAccessibleDescription(self.error_message)
        self.setCursor(Qt.PointingHandCursor if self.error_message else Qt.ArrowCursor)
        if not self.error_message:
            if self.error_card is not None:
                self.error_card.hide()
            return
        self.show_error_card()

    def show_error_card(self):
        if not self.error_message or not self.isVisible():
            return
        if self.error_card is None:
            card = QFrame(self, Qt.Tool | Qt.FramelessWindowHint)
            card.setAttribute(Qt.WA_ShowWithoutActivating)
            card.setObjectName("calculationErrorCard")
            card.setStyleSheet(
                "QFrame#calculationErrorCard { background: palette(tool-tip-base);"
                " color: palette(tool-tip-text); border: 1px solid palette(mid); border-radius: 8px; }"
            )
            layout = QVBoxLayout(card)
            layout.setContentsMargins(12, 10, 12, 12)
            header = QHBoxLayout()
            title = QLabel("計算失敗原因", card)
            font = QFont(self.font())
            font.setBold(True)
            title.setFont(font)
            header.addWidget(title)
            header.addStretch()
            close = QToolButton(card)
            close.setText("×")
            close.setAccessibleName("關閉計算錯誤")
            close.setAutoRaise(True)
            close.clicked.connect(card.hide)
            header.addWidget(close)
            layout.addLayout(header)
            self.error_card_body = QTextEdit(card)
            self.error_card_body.setReadOnly(True)
            self.error_card_body.setFrameShape(QFrame.NoFrame)
            self.error_card_body.setStyleSheet("background: transparent; color: palette(tool-tip-text);")
            self.error_card_body.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            layout.addWidget(self.error_card_body)
            self.error_card = card
        screen = self.screen() or QApplication.primaryScreen()
        available = screen.availableGeometry()
        width = min(600, max(240, available.width() - 24))
        self.error_card.setFixedWidth(width)
        self.error_card.ensurePolished()
        self.error_card_body.ensurePolished()
        self.error_card_body.setPlainText(self.error_message)
        # A hidden QTextEdit initially lays out against its old, narrow viewport.
        # Measure independently so first opening and reopening have the same size.
        measurement = QTextDocument()
        measurement.setDefaultFont(self.error_card_body.font())
        measurement.setDocumentMargin(self.error_card_body.document().documentMargin())
        measurement.setPlainText(self.error_message)
        measurement.setTextWidth(width - 48)
        height = math.ceil(measurement.size().height()) + 16
        self.error_card_body.setFixedHeight(min(300, height))
        layout = self.error_card.layout()
        layout.invalidate()
        self.error_card.setFixedHeight(layout.totalSizeHint().height())
        layout.activate()
        owner = self.window()
        if owner is not self and owner is not self._card_owner:
            if self._card_owner is not None:
                self._card_owner.removeEventFilter(self)
            owner.installEventFilter(self)
            self._card_owner = owner
        self._position_error_card()
        self.error_card.show()
        self.error_card.raise_()

    def _position_error_card(self):
        available = self.screen().availableGeometry()
        anchor = self.mapToGlobal(QPoint(self.width(), self.height() + 6))
        card = self.error_card
        x = max(available.left(), min(anchor.x() - card.width(), available.right() - card.width() + 1))
        y = anchor.y()
        if y + card.height() > available.bottom() + 1:
            y = self.mapToGlobal(QPoint(0, 0)).y() - card.height() - 6
        y = max(available.top(), min(y, available.bottom() - card.height() + 1))
        card.move(x, y)

    def eventFilter(self, watched, event):
        if watched is self._card_owner and self.error_card is not None:
            if event.type() in (QEvent.Move, QEvent.Resize) and self.error_card.isVisible():
                self._position_error_card()
            elif event.type() == QEvent.Hide:
                self.error_card.hide()
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        if self.error_message:
            self.show_error_card()
        super().mousePressEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if self.error_message:
            QTimer.singleShot(0, self.show_error_card)

    def hideEvent(self, event):
        if self.error_card is not None:
            self.error_card.hide()
        super().hideEvent(event)


class TriggerCheckBox(QCheckBox):
    """Keep the full text available for accessibility while drawing one line."""

    missingClicked = Signal(str)

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setToolTipDuration(30000)
        self.missing_set = False
        self.unequipped = False
        self.missing_message = ""

    def event(self, event):
        # Disabled checkboxes skip mousePressEvent, but still receive the raw event.
        if (event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton
                and self.missing_message):
            self.missingClicked.emit(self.missing_message)
            option = QStyleOptionButton()
            self.initStyleOption(option)
            indicator = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, self)
            if not self.isChecked() or not indicator.contains(event.position().toPoint()):
                event.accept()
                return True
        return super().event(event)

    def update_trigger_status(self):
        self.reason = "已卸除" if self.unequipped else "未達成套裝" if self.missing_set else ""
        font = self.font()
        font.setStrikeOut(self.isChecked() and bool(self.reason))
        self.setFont(font)
        self.update()

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        rect = self.style().subElementRect(QStyle.SE_CheckBoxContents, option, self)
        suffix = f"（{self.reason}）" if self.reason and self.isChecked() else ""
        available = rect.width() - 4 - self.fontMetrics().horizontalAdvance(suffix)
        option.text = self.fontMetrics().elidedText(option.text, Qt.ElideRight, max(0, available)) + suffix
        painter = QStylePainter(self)
        painter.drawControl(QStyle.CE_CheckBox, option)
        painter.end()


class ItemSearchApp(QWidget):

    def _parse_buff_ids(self, raw_buff) -> set[str]:
        """把 buff 轉成 set[str]，支援 '244'、'10,12,244'、['1667','1668']"""
        if raw_buff is None:
            return set()

        if isinstance(raw_buff, (int, float)):
            return {str(int(raw_buff))}

        if isinstance(raw_buff, (list, tuple, set)):
            result = set()
            for x in raw_buff:
                if x is None:
                    continue
                s = str(x).strip()
                if s:
                    result.add(s)
            return result

        s = str(raw_buff).strip()
        if not s:
            return set()

        return {part.strip() for part in s.split(",") if part.strip()}

    def _build_part_nav_popup(self, visible_types):
        self.part_nav_popup = QFrame(
            None,
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        )
        self.part_nav_popup.hide()
        self.part_nav_popup.setObjectName("partNavPopup")
        self.part_nav_popup.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self._style_part_nav_popup()

        outer = QVBoxLayout(self.part_nav_popup)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(6)

        self.part_nav_buttons = []

        # 這裡排快速導航，依照遊戲順序
        custom_rows = [
            ["頭上", "頭中", "服飾頭上", "服飾頭中"],
            ["頭下", "鎧甲", "服飾頭下", "影子鎧甲"],
            ["右手(武器)", "左手(盾牌)", "影子手套", "影子盾牌"],
            [ "披肩", "鞋子", "服飾斗篷", "影子鞋子"],
            ["飾品右", "飾品左", "影子耳環右", "影子墬子左"],
            ["符文石碑", "寵物蛋", "技能", "投擲物品"],
        ]

        for row_parts in custom_rows:
            row_layout = QHBoxLayout()
            row_layout.setSpacing(6)
            row_layout.addStretch()

            for part_name in row_parts:
                if part_name not in refine_parts:
                    continue
                if refine_parts[part_name]["type"] not in visible_types:
                    continue

                btn = QPushButton(part_name)
                btn.setCursor(Qt.PointingHandCursor)
                btn.clicked.connect(lambda _, p=part_name: self.scroll_to_equip_part(p))
                btn.installEventFilter(self)

                self.part_nav_buttons.append(btn)
                row_layout.addWidget(btn)

            row_layout.addStretch()
            outer.addLayout(row_layout)

            used_parts = {p for row in custom_rows for p in row}

            remaining_parts = [
                part_name
                for part_name, info in refine_parts.items()
                if info["type"] in visible_types and part_name not in used_parts
            ]

            if remaining_parts:
                custom_rows.append(remaining_parts)

        self.part_nav_popup.installEventFilter(self)

    def _style_part_nav_popup(self):
        """使用目前 QApplication 主題調整快速定位彈出視窗。"""
        popup = getattr(self, "part_nav_popup", None)
        if popup is None:
            return
        palette = QApplication.palette()
        bg = palette.color(QPalette.ColorRole.Window)
        button_bg = palette.color(QPalette.ColorRole.Button)
        fg = palette.color(QPalette.ColorRole.WindowText)
        border = palette.color(QPalette.ColorRole.Mid)
        hover = palette.color(QPalette.ColorRole.Highlight)
        popup.setPalette(palette)
        popup.setStyleSheet(f"""
            QFrame#partNavPopup {{
                background-color: {bg.name()};
                color: {fg.name()};
                border: 1px solid {border.name()};
                border-radius: 8px;
            }}
            QFrame#partNavPopup QPushButton {{
                background-color: {button_bg.name()};
                color: {fg.name()};
                border: 1px solid {border.name()};
                border-radius: 5px;
                padding: 5px 7px;
                text-align: center;
                min-width: 90px;
            }}
            QFrame#partNavPopup QPushButton:hover {{
                border: 1px solid {hover.name()};
            }}
        """)

    def _show_part_nav_popup(self):
        if not getattr(self, "part_nav_button", None):
            return
        if not getattr(self, "part_nav_popup", None):
            return

        self.part_nav_hide_timer.stop()
        self._style_part_nav_popup()
        self.part_nav_popup.adjustSize()

        pos = self.part_nav_button.mapToGlobal(
            QPoint(0, self.part_nav_button.height() + 2)
        )

        self.part_nav_popup.move(pos)
        self.part_nav_popup.show()
        self.part_nav_popup.raise_()

    def _hide_part_nav_popup(self):
        if getattr(self, "part_nav_button", None) and self.part_nav_button.underMouse():
            return

        if getattr(self, "part_nav_popup", None):
            if self.part_nav_popup.underMouse():
                return

            for btn in getattr(self, "part_nav_buttons", []):
                if btn.underMouse():
                    return

            self.part_nav_popup.hide()

    def scroll_to_equip_part(self, part_name):
        part_ui = self.refine_inputs_ui.get(part_name)
        if not part_ui:
            return

        target = part_ui["container"]
        content_widget = self.equip_scroll.widget()

        y = target.mapTo(content_widget, QPoint(0, 0)).y()

        # 稍微留一點上邊距，避免貼太死
        target_y = max(0, y - 8)

        duration = self._animate_scroll_to(target_y)
        # 捲動動畫結束後才顯示外框，否則目標移入視野前提示就消失。
        self._part_nav_flash_serial = getattr(self, "_part_nav_flash_serial", 0) + 1
        serial = self._part_nav_flash_serial
        def show_after_scroll():
            if serial == getattr(self, "_part_nav_flash_serial", None):
                self._flash_part_target(target)
        QTimer.singleShot(duration + 50, show_after_scroll)

        self.part_nav_popup.hide()

    def event(self, event):
        """視窗離開焦點時暫停四條倒數，重新聚焦才恢復。"""
        if event.type() in (QEvent.WindowDeactivate, QEvent.WindowActivate):
            inactive = event.type() == QEvent.WindowDeactivate
            bar = getattr(self, "cast_bar", None)
            if bar is not None:
                bar.set_paused(inactive)
            viewer = getattr(self, "damage_visualizer", None)
            tabs = getattr(self, "center_tabs", None)
            if viewer is not None:
                if inactive:
                    viewer.deactivate()
                elif tabs is not None and tabs.currentWidget() is getattr(self, "damage_visualizer_scroll", None):
                    viewer.activate()
        return super().event(event)

    def eventFilter(self, obj, event):
        if (event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat()
                and isinstance(obj, QWidget) and obj.window() is self):
            modifiers = event.modifiers()
            control = Qt.KeyboardModifier.ControlModifier
            shift = Qt.KeyboardModifier.ShiftModifier
            key = event.key()
            if modifiers == control and key == Qt.Key.Key_Z:
                shortcut_action = ("Ctrl+Z", "復原")
            elif modifiers == control and key == Qt.Key.Key_Y:
                shortcut_action = ("Ctrl+Y", "重做")
            elif modifiers == (control | shift) and key == Qt.Key.Key_Z:
                shortcut_action = ("Ctrl+Shift+Z", "重做")
            else:
                shortcut_action = None
            focused = QApplication.focusWidget()
            if shortcut_action and isinstance(focused, (QLineEdit, QTextEdit, QPlainTextEdit)) and not focused.isReadOnly():
                sequence, action_name = shortcut_action
                available = (focused.isUndoAvailable() if action_name == "復原" else focused.isRedoAvailable()) if isinstance(focused, QLineEdit) else (
                    focused.document().isUndoAvailable() if action_name == "復原" else focused.document().isRedoAvailable()
                )
                notice = f"文字欄位{action_name}" if available else f"文字欄位沒有可{action_name}的動作"
                self._show_shortcut_notice(sequence, notice)
        if event.type() == QEvent.Type.Shortcut and not event.isAmbiguous():
            shortcut_notice = getattr(self, "_shortcut_notice_actions", {}).get(obj)
            if shortcut_notice:
                self._show_shortcut_notice(*shortcut_notice)
        watched = {getattr(self, "part_nav_button", None), getattr(self, "part_nav_popup", None)}
        for btn in getattr(self, "part_nav_buttons", []):
            watched.add(btn)

        if obj in watched:
            if event.type() == QEvent.Enter:
                self.part_nav_hide_timer.stop()
                if obj == self.part_nav_button:
                    self._show_part_nav_popup()

            elif event.type() == QEvent.Leave:
                self.part_nav_hide_timer.start(150)

        return super().eventFilter(obj, event)


    def _animate_scroll_to(self, target_value):
        scroll_bar = self.equip_scroll.verticalScrollBar()

        start_value = scroll_bar.value()
        end_value = max(scroll_bar.minimum(), min(target_value, scroll_bar.maximum()))
        distance = abs(end_value - start_value)

        if self.part_scroll_anim:
            self.part_scroll_anim.stop()

        self.part_scroll_anim = QPropertyAnimation(scroll_bar, b"value", self)
        self.part_scroll_anim.setStartValue(start_value)
        self.part_scroll_anim.setEndValue(end_value)

        duration = max(180, min(520, int(distance * 0.6)))
        self.part_scroll_anim.setDuration(duration)
        self.part_scroll_anim.setEasingCurve(QEasingCurve.OutCubic)
        self.part_scroll_anim.start()
        return duration


    def _flash_part_target(self, widget):
        """以半透明藍色覆蓋層標示唯一的指定部位，不透過 QSS 影響其他元件。"""
        previous = getattr(self, "_part_flash_overlay", None)
        if previous is not None:
            try:
                previous.hide()
                previous.deleteLater()
            except RuntimeError:
                pass
        if widget is None or not widget.isVisible():
            return

        class PartHighlightOverlay(QWidget):
            def __init__(self, parent):
                super().__init__(parent)
                self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                self.setAttribute(Qt.WA_NoSystemBackground, True)
                self.setAttribute(Qt.WA_TranslucentBackground, True)

            def paintEvent(self, event):
                painter = QPainter(self)
                painter.setRenderHint(QPainter.Antialiasing, True)
                # 只在快速定位選定的部位，疊加淡藍色半透明遮罩。
                # 使用固定藍色色相，確保深色與淺色主題都有一致的定位提示。
                fill_color = QColor(48, 140, 245, 65)  # 約 25% 不透明度
                border_color = QColor(65, 155, 255, 190)
                painter.setPen(QPen(border_color, 2))
                painter.setBrush(fill_color)
                painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 6, 6)
                painter.end()

        outline = PartHighlightOverlay(widget)
        outline.setGeometry(widget.rect())
        outline.raise_()
        outline.show()
        outline.update()
        self._part_flash_overlay = outline

        def clear_outline():
            try:
                if getattr(self, "_part_flash_overlay", None) is outline:
                    self._part_flash_overlay = None
                outline.hide()
                outline.deleteLater()
            except RuntimeError:
                pass

        QTimer.singleShot(1700, clear_outline)


    def apply_buff_to_skill_checkboxes(self, raw_buff, combat_state=None):
        target_buff_ids = self._parse_buff_ids(raw_buff)

        matched_names = []
        used_exclusive_groups = set()

        for name, data in all_skill_entries.items():
            skill_buff_ids = self._parse_buff_ids(data.get("buff"))

            # ✅ 只要有任一個 buff id 重疊，就算符合
            if not (skill_buff_ids & target_buff_ids):
                continue

            # exclusive 處理
            raw_exclusive = data.get("exclusive")
            groups = []
            if raw_exclusive:
                if isinstance(raw_exclusive, str):
                    groups = [g.strip() for g in raw_exclusive.split(",") if g.strip()]
                else:
                    groups = [str(g).strip() for g in raw_exclusive if str(g).strip()]

            if any(g in used_exclusive_groups for g in groups):
                continue

            matched_names.append(name)
            used_exclusive_groups.update(groups)

        matched_set = set(matched_names)
        # 舊存檔沿用 buff ID。裝備限定技能及沒有 buff ID 的項目另存於 combat_state。
        # 讀檔時裝備可能還沒計算完，先還原勾選，等本次計算完成再檢查裝備條件。
        matched_set.update(self._skill_buffs.restore(combat_state or {}))

        for name, checkbox in self.skill_checkboxes.items():
            checkbox.blockSignals(True)
            checkbox.setChecked(name in matched_set)
            checkbox.blockSignals(False)

        # 批次勾選時 signals 被暫停，需手動刷新分頁上的已勾選數量。
        self.update_skill_food_tab_checked_count()

# 附魔選擇後自動轉移至主視窗的相關欄位。 內容參考 https://github.com/z2911902/ROItemSearchApp/pull/3 

    def _load_enchant_tool_data(self):
        """載入並快取附魔工具資料，供按鈕顯示與工具視窗共用。"""
        if (
            self._enchant_data_cache is not None
            and self._enchant_itemdb_cache is not None
            and self._enchant_target_map_cache is not None
        ):
            return (
                self._enchant_data_cache,
                self._enchant_itemdb_cache,
                self._enchant_target_map_cache,
            )

        data_dir = os.path.join(get_app_base_dir(), "data")
        itemdb_path = os.path.join(data_dir, "ItemDBNameTbl.lua")
        enchant_path = os.path.join(data_dir, "EnchantList.lua")

        itemdb = enchant.parse_itemdb_name_tbl(itemdb_path)
        enchant_data = enchant.parse_enchant_list(enchant_path)
        target_map = enchant.build_enchant_target_map(
            enchant_data,
            self.parsed_items,
            itemdb,
            require_content=True,
        )

        self._enchant_itemdb_cache = itemdb
        self._enchant_data_cache = enchant_data
        self._enchant_target_map_cache = target_map
        return enchant_data, itemdb, target_map

    def _get_equipment_enchant_slots(self, equipment_name):
        """取得指定裝備實際可附魔的洞位 ID。"""
        equipment_name = str(equipment_name or "").strip()
        if not equipment_name:
            return set()

        try:
            enchant_data, _, target_map = self._load_enchant_tool_data()
        except Exception as exc:
            print(f"⚠️ 載入附魔資料失敗：{exc}")
            return set()

        table_id = target_map.get(equipment_name)
        if table_id is None:
            return set()

        return enchant.get_enchant_slot_ids(enchant_data.get(table_id, {}))

    def _equipment_has_enchant_content(self, equipment_name):
        return bool(self._get_equipment_enchant_slots(equipment_name))

    def _update_enchant_button_for_part(self, part_name, equipment_name=None):
        """只在該裝備實際可附魔的洞位旁顯示附魔按鈕。"""
        ui = getattr(self, "refine_inputs_ui", {}).get(part_name)
        if not ui:
            return

        equip_input = ui.get("equip")
        buttons = ui.get("enchant_buttons", [])
        if equip_input is None:
            return

        if equipment_name is None:
            equipment_name = equip_input.text()

        enchant_slots = self._get_equipment_enchant_slots(equipment_name)
        for slot_id, button in enumerate(buttons):
            visible = slot_id in enchant_slots
            button.setVisible(visible)
            button.setEnabled(visible)

    def _activate_equipment_edit_for_enchant(self, part_name):
        """由裝備列的附魔按鈕鎖定套用目標，效果等同點選該裝備欄。"""
        ui = getattr(self, "refine_inputs_ui", {}).get(part_name)
        if not ui:
            return False

        equipment_name = ui["equip"].text().strip()
        if not self._equipment_has_enchant_content(equipment_name):
            self._update_enchant_button_for_part(part_name, equipment_name)
            return False

        self.clear_current_edit()
        self.current_edit_part = f"{part_name} - 裝備"
        self.current_edit_label.setText(
            tr("label.current_part_detail", part=part_name, label="裝備")
        )
        self.unsync_button.setVisible(True)
        self.unsync_button2.setVisible(True)
        self.apply_to_note_button.setVisible(True)
        self.clear_field_button2.setVisible(True)
        self.apply_equip_button.setVisible(True)
        self.clear_field_button.setVisible(True)
        self.set_edit_lock(part_name, "裝備")
        ui["equip"].setStyleSheet(
            "background-color: palette(highlight); color: palette(highlighted-text);"
        )
        self._set_enchant_tool_target(part_name, "裝備", equipment_name)
        return True

    def open_part_enchant_tool(self, part_name, slot_id=None):
        """從指定裝備洞位開啟附魔工具，並切到對應洞位分頁。"""
        if not self._activate_equipment_edit_for_enchant(part_name):
            return

        equipment_name = self.refine_inputs_ui[part_name]["equip"].text().strip()
        self.open_enchant_tool(
            target_part=part_name,
            initial_equipment=equipment_name,
            initial_slot_id=slot_id,
        )

    def _get_part_enchant_values(self, part_name):
        """取得主畫面指定部位四個附魔／卡片欄位目前文字。"""
        ui = getattr(self, "refine_inputs_ui", {}).get(part_name)
        if not ui:
            return ["", "", "", ""]
        values = [str(card.text() or "").strip() for card in ui.get("cards", [])[:4]]
        return values + [""] * (4 - len(values))

    def _sync_open_enchant_tool_context(self, part_name):
        """主畫面裝備或附魔欄變更時，同步已開啟附魔工具的隨機升階來源。"""
        window = getattr(self, "enchant_window", None)
        if window is None:
            return

        try:
            if getattr(window, "target_part_name", "") != part_name:
                return
            ui = getattr(self, "refine_inputs_ui", {}).get(part_name)
            if not ui:
                return
            window.set_target_context(
                part_name,
                ui["equip"].text().strip(),
                self._get_part_enchant_values(part_name),
            )
        except RuntimeError:
            self.enchant_window = None

    def _set_enchant_tool_target(self, part_name="", field_type="", equipment_name=""):
        """把主畫面目前紅底欄位同步到已開啟的附魔工具。"""
        window = getattr(self, "enchant_window", None)
        if window is None:
            return

        try:
            if field_type == "裝備" and part_name:
                window.set_target_context(
                    part_name,
                    equipment_name,
                    self._get_part_enchant_values(part_name),
                )
                if equipment_name:
                    window.select_item_by_name(equipment_name)
            else:
                window.set_target_context("", "", ["", "", "", ""])
        except RuntimeError:
            # Qt 物件已被關閉／刪除時不影響主程式。
            self.enchant_window = None

    def apply_enchant_from_tool(self, equipment_name, slot_id, enchant_name):
        """將附魔工具選到的附魔寫入紅底裝備之對應洞位。"""
        window = getattr(self, "enchant_window", None)

        def report(message, success=False):
            if window is not None:
                try:
                    window.set_apply_status(message, success)
                except RuntimeError:
                    pass

        current_edit = getattr(self, "current_edit_part", None)
        if not current_edit:
            report("請先在主畫面點選要套用的裝備名稱欄，使其顯示紅底。")
            return

        try:
            part_name, field_type = current_edit.rsplit(" - ", 1)
        except ValueError:
            report(f"無法解析目前編輯欄位：{current_edit}")
            return

        if field_type != "裝備":
            report("目前紅底欄位不是裝備名稱欄；請改點該部位的裝備欄。")
            return

        ui = self.refine_inputs_ui.get(part_name)
        if not ui:
            report(f"找不到主畫面部位：{part_name}")
            return

        try:
            slot_id = int(slot_id)
        except (TypeError, ValueError):
            report(f"無法辨識附魔洞位：{slot_id}")
            return

        cards = ui.get("cards", [])
        if not 0 <= slot_id < len(cards):
            report(f"{part_name} 沒有可寫入的第{slot_id + 1}洞。")
            return

        equipment_name = str(equipment_name or "").strip()
        enchant_name = str(enchant_name or "").strip()
        if not equipment_name or not enchant_name:
            report("裝備名稱或附魔名稱為空，無法套用。")
            return

        error = self._iteminfo_selection_error(part_name, "裝備", equipment_name, strict=True)
        if error:
            report(error)
            return

        self.clear_global_state()
        self._last_calc_state = None

        # 選附魔清單中的裝備時，也同步更新主畫面的裝備名稱。
        ui["equip"].setText(equipment_name)
        cards[slot_id].setText(enchant_name)

        # 保留紅底目標，讓使用者可連續設定其他洞位。
        ui["equip"].setStyleSheet(
            "background-color: palette(highlight); color: palette(highlighted-text);"
        )
        self.current_edit_label.setText(
            tr("label.current_part_detail", part=part_name, label="裝備")
        )

        self.trigger_total_effect_update()
        self._set_enchant_tool_target(part_name, "裝備", equipment_name)
        report(f"已加入「{part_name}」第{slot_id + 1}洞：{enchant_name}", True)

    def open_enchant_tool(self, checked=False, target_part=None, initial_equipment=None, initial_slot_id=None):#附魔工具
        # QAction.triggered 會傳入 checked；只有明確字串才視為指定部位。
        if target_part is None:
            target_part = ""
        if initial_equipment is None:
            initial_equipment = ""

        if not target_part:
            current_edit = getattr(self, "current_edit_part", None)
            if current_edit:
                try:
                    part_name, field_type = current_edit.rsplit(" - ", 1)
                    if field_type == "裝備" and part_name in self.refine_inputs_ui:
                        target_part = part_name
                        initial_equipment = self.refine_inputs_ui[part_name]["equip"].text().strip()
                except ValueError:
                    pass

        # 已開啟時直接切換套用目標，不重複建立視窗。
        window = getattr(self, "enchant_window", None)
        if window is not None:
            try:
                window.set_target_context(
                    target_part,
                    initial_equipment,
                    self._get_part_enchant_values(target_part) if target_part else ["", "", "", ""],
                )
                if initial_equipment:
                    window.select_item_by_name(initial_equipment)
                if initial_slot_id is not None:
                    window.select_slot_by_id(initial_slot_id)
                window.show()
                window.raise_()
                window.activateWindow()
                return
            except RuntimeError:
                self.enchant_window = None

        enchant_data, itemdb, _ = self._load_enchant_tool_data()

        self.enchant_window = enchant.EnchantUI(
            enchant_data,
            self.parsed_items,
            itemdb,
            initial_equipment_name=initial_equipment,
            target_part_name=target_part,
            initial_slot_id=initial_slot_id,
            initial_slot_enchants=(
                self._get_part_enchant_values(target_part)
                if target_part else ["", "", "", ""]
            ),
        )
        self.enchant_window.enchantApplyRequested.connect(self.apply_enchant_from_tool)
        self.enchant_window.setWindowTitle(tr("window.enchant_tool"))
        self.enchant_window.resize(1300, 600)
        #self.enchant_window.move(300, 200)出現視窗可能會超出畫面外，預留移動。
        self.enchant_window.show()


    # ------------------------------------------------------------------
    # LapineUpgradeBox：以 TargetItems 的 ItemID 對應主程式裝備 ItemID
    # ------------------------------------------------------------------
    def _load_lapine_upgrade_tool_data(self):
        """載入並快取 lapineupgradebox.lub 與裝備名稱索引。"""
        if self._lapine_upgrade_data_cache is None or self._lapine_target_map_cache is None:
            lapine_path = lapine_upgrade.find_lapine_upgrade_file(get_app_base_dir())
            if not lapine_path:
                raise FileNotFoundError(
                    "找不到 lapineupgradebox.lub；請放在程式根目錄或 data 資料夾。"
                )

            lapine_data = lapine_upgrade.parse_lapine_upgrade_box(lapine_path)
            target_map = lapine_upgrade.build_target_item_map(lapine_data)
            self._lapine_upgrade_data_cache = lapine_data
            self._lapine_target_map_cache = target_map

        item_count = len(getattr(self, "parsed_items", {}) or {})
        if (
            self._lapine_item_name_index_cache is None
            or self._lapine_item_index_size != item_count
        ):
            self._lapine_item_name_index_cache = lapine_upgrade.build_item_name_index(
                self.parsed_items
            )
            self._lapine_item_index_size = item_count

        return (
            self._lapine_upgrade_data_cache,
            self._lapine_target_map_cache,
            self._lapine_item_name_index_cache,
        )

    def _get_equipment_lapine_context(self, equipment_name):
        """回傳 (裝備 ItemID, 可用 Lapine 附魔箱清單)。"""
        equipment_name = str(equipment_name or "").strip()
        if not equipment_name:
            return None, []

        try:
            _, target_map, name_index = self._load_lapine_upgrade_tool_data()
        except Exception as exc:
            print(f"⚠️ 載入 LapineUpgradeBox 資料失敗：{exc}")
            return None, []

        item_id = lapine_upgrade.resolve_item_id_by_display_name(
            equipment_name,
            self.parsed_items,
            name_index,
        )
        if item_id is None:
            return None, []

        return item_id, list(target_map.get(item_id, []))

    def _update_lapine_upgrade_button_for_part(self, part_name, equipment_name=None):
        """TargetItems 包含目前裝備時，在詞條 box 右側上方顯示 Lapine 附魔按鈕。"""
        ui = getattr(self, "refine_inputs_ui", {}).get(part_name)
        if not ui:
            return

        equip_input = ui.get("equip")
        button = ui.get("lapine_upgrade_button")
        note_ui = ui.get("note_ui")
        if equip_input is None or button is None:
            return

        if equipment_name is None:
            equipment_name = equip_input.text()

        _, entries = self._get_equipment_lapine_context(equipment_name)
        visible = bool(entries)

        button.setVisible(visible)
        button.setEnabled(visible)

        # 詞條輸入框寬度交由水平 Layout 分配，與上方卡片輸入列一致。
        # 附魔按鈕的顯示與隱藏只改變操作入口，不再強制修改詞條寬度。

    def _activate_equipment_edit_for_lapine(self, part_name):
        """由詞條列按鈕鎖定目前裝備，並準備開啟 Lapine 檢視器。"""
        ui = getattr(self, "refine_inputs_ui", {}).get(part_name)
        if not ui:
            return False

        equipment_name = ui["equip"].text().strip()
        _, entries = self._get_equipment_lapine_context(equipment_name)
        if not entries:
            self._update_lapine_upgrade_button_for_part(part_name, equipment_name)
            return False

        self.clear_current_edit()
        self.current_edit_part = f"{part_name} - 裝備"
        self.current_edit_label.setText(
            tr("label.current_part_detail", part=part_name, label="裝備")
        )
        self.unsync_button.setVisible(True)
        self.unsync_button2.setVisible(True)
        self.apply_to_note_button.setVisible(True)
        self.clear_field_button2.setVisible(True)
        self.apply_equip_button.setVisible(True)
        self.clear_field_button.setVisible(True)
        self.set_edit_lock(part_name, "裝備")
        ui["equip"].setStyleSheet(
            "background-color: palette(highlight); color: palette(highlighted-text);"
        )
        self._set_lapine_upgrade_tool_target(part_name, "裝備", equipment_name)
        return True

    def _set_lapine_upgrade_tool_target(self, part_name="", field_type="", equipment_name=""):
        """同步主畫面目前紅底裝備到已開啟的 Lapine 工具。"""
        window = getattr(self, "lapine_upgrade_window", None)
        if window is None:
            return

        try:
            if field_type == "裝備" and part_name:
                item_id, _ = self._get_equipment_lapine_context(equipment_name)
                window.set_target_context(part_name, item_id, equipment_name)
            else:
                window.set_target_context("", None, "")
        except RuntimeError:
            self.lapine_upgrade_window = None

    def _sync_open_lapine_upgrade_tool_context(self, part_name):
        """裝備名稱變更時，同步已開啟的 Lapine 工具。"""
        window = getattr(self, "lapine_upgrade_window", None)
        if window is None:
            return

        try:
            if getattr(window, "target_part_name", "") != part_name:
                return
            ui = getattr(self, "refine_inputs_ui", {}).get(part_name)
            if not ui:
                return
            equipment_name = ui["equip"].text().strip()
            item_id, _ = self._get_equipment_lapine_context(equipment_name)
            window.set_target_context(part_name, item_id, equipment_name)
        except RuntimeError:
            self.lapine_upgrade_window = None

    def _refresh_lapine_note_display(self, part_name):
        """立即依詞條 Lua 更新主畫面可見的詞條 box。"""
        ui = getattr(self, "refine_inputs_ui", {}).get(part_name)
        if not ui:
            return
        note_widget = ui.get("note")
        note_ui = ui.get("note_ui")
        if note_widget is None or note_ui is None:
            return
        try:
            parsed_results = parse_lua_effects_with_variables(
                block_text=note_widget.toPlainText(),
                refine_inputs={},
                get_values={},
                grade=0,
                unit_map=unit_map,
                size_map=size_map,
                effect_map=effect_map,
                hide_unrecognized=False,
            )
            output = "\n".join(parsed_results)
        except Exception as exc:
            output = f"⚠️ 錯誤：{exc}"
        note_ui.setPlainText(output)
        QTimer.singleShot(0, lambda w=note_ui: self.adjust_textedit_height(w))

    def apply_lapine_random_options_from_tool(self, part_name, random_results):
        """只寫入本次隨機附魔的詞條函式本體，不建立任何相容包裝。"""
        part_name = str(part_name or "").strip()
        ui = getattr(self, "refine_inputs_ui", {}).get(part_name)
        if not ui:
            return
        note_widget = ui.get("note")
        if note_widget is None:
            return

        if isinstance(random_results, dict):
            random_results = [random_results]
        if not isinstance(random_results, (list, tuple)):
            return

        valid_results = []
        effect_lines = []
        for result in random_results:
            if not isinstance(result, dict):
                continue
            lua_effect = str(result.get("lua_effect") or "").strip()
            if not lua_effect:
                continue
            lines = [
                line.strip()
                for line in lua_effect.splitlines()
                if line.strip()
            ]
            if not lines:
                continue
            valid_results.append(dict(result, lua_effect="\n".join(lines)))
            effect_lines.extend(lines)
        if not valid_results:
            return

        # 不在詞條中寫入 BEGIN/END、EnumVAR 註解或 LapineRandomOption 包裝。
        # 上一次由本工具加入的內容只存在 QWidget property；重新附魔時，僅在它仍位於
        # 詞條尾端且完整相符時移除，避免誤刪使用者手動建立的相同函式。
        previous_lines = note_widget.property("lapine_random_effect_lines") or []
        previous_lines = [str(line).strip() for line in previous_lines if str(line).strip()]
        current_lines = note_widget.toPlainText().splitlines()

        while current_lines and not current_lines[-1].strip():
            current_lines.pop()

        if previous_lines and len(current_lines) >= len(previous_lines):
            tail = [line.strip() for line in current_lines[-len(previous_lines):]]
            if tail == previous_lines:
                del current_lines[-len(previous_lines):]
                while current_lines and not current_lines[-1].strip():
                    current_lines.pop()

        if current_lines:
            current_lines.append("")
        current_lines.extend(effect_lines)

        note_widget.setProperty("lapine_random_effect_lines", list(effect_lines))
        note_widget.setPlainText("\n".join(current_lines))

        # textChanged 通常會刷新；再直接刷新一次，確保可見詞條立即更新。
        self._refresh_lapine_note_display(part_name)
        self.clear_global_state()
        self._last_calc_state = None
        self.trigger_total_effect_update()
        self._refresh_lapine_note_display(part_name)
        self._set_lapine_upgrade_tool_target(
            part_name, "裝備", ui.get("equip").text().strip() if ui.get("equip") else ""
        )
        summary = "、".join(
            str(result.get("display_text") or result.get("option_code") or "")
            for result in valid_results
        )
        print(f"✅ 已將 Lapine 隨機附魔套用至「{part_name}」詞條：{summary}")

    def open_part_lapine_upgrade_tool(self, part_name):
        """從指定部位詞條 box 右側上方的附魔按鈕開啟 Lapine 工具。"""
        if not self._activate_equipment_edit_for_lapine(part_name):
            return

        equipment_name = self.refine_inputs_ui[part_name]["equip"].text().strip()
        item_id, _ = self._get_equipment_lapine_context(equipment_name)
        self.open_lapine_upgrade_tool(
            target_part=part_name,
            initial_equipment=equipment_name,
            initial_item_id=item_id,
        )

    def open_lapine_upgrade_tool(
        self,
        checked=False,
        target_part=None,
        initial_equipment=None,
        initial_item_id=None,
    ):
        """開啟 LapineUpgradeBox 檢視器；介面採 EnchantUI 的左右欄／分頁配置。"""
        target_part = target_part or ""
        initial_equipment = initial_equipment or ""

        if not target_part:
            current_edit = getattr(self, "current_edit_part", None)
            if current_edit:
                try:
                    part_name, field_type = current_edit.rsplit(" - ", 1)
                    if field_type == "裝備" and part_name in self.refine_inputs_ui:
                        target_part = part_name
                        initial_equipment = self.refine_inputs_ui[part_name]["equip"].text().strip()
                except ValueError:
                    pass

        if initial_item_id is None and initial_equipment:
            initial_item_id, _ = self._get_equipment_lapine_context(initial_equipment)

        window = getattr(self, "lapine_upgrade_window", None)
        if window is not None:
            try:
                window.set_target_context(
                    target_part,
                    initial_item_id,
                    initial_equipment,
                )
                window.show()
                window.raise_()
                window.activateWindow()
                return
            except RuntimeError:
                self.lapine_upgrade_window = None

        try:
            lapine_data, _, _ = self._load_lapine_upgrade_tool_data()
        except Exception as exc:
            QMessageBox.warning(
                self,
                tr("message.title.notice", "提示"),
                f"無法開啟 附加功能附魔工具：\n{exc}",
            )
            return

        self.lapine_upgrade_window = lapine_upgrade.LapineUpgradeUI(
            lapine_data,
            self.parsed_items,
            initial_target_item_id=initial_item_id,
            initial_equipment_name=initial_equipment,
            target_part_name=target_part,
            base_dir=get_app_base_dir(),
        )
        self.lapine_upgrade_window.randomEnchantApplyRequested.connect(
            self.apply_lapine_random_options_from_tool
        )
        self.lapine_upgrade_window.setWindowTitle("附加功能附魔工具")
        # 最右側新增固定寬度的隨機附魔 LOG，視窗同步加寬，避免壓縮中間分頁。
        self.lapine_upgrade_window.resize(1480, 700)
        self.lapine_upgrade_window.show()

    def open_rune_material_tool(self):
        from rune_material_dialog import RuneMaterialDialog
        try:
            self.rune_material_window = RuneMaterialDialog(
                os.path.join(get_app_base_dir(), "data"), self.parsed_items, self)
            self.rune_material_window.show()
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "符文材料資料尚未就緒", str(exc))

    def open_reform_tool(self):#改造工具
        # 載入所需資料
        item_data = self.parsed_items
        reform = reform_viewer.parse_reform_info("data/ItemReformSystem.lua")
        reform_item_list = reform_viewer.parse_reform_item_list("data/ItemReformSystem.lua")
        itemdb = reform_viewer.parse_itemdb_name_tbl("data/ItemDBNameTbl.lua")

        # 建立 UI
        self.reform_viewer_window = reform_viewer.ReformUI(reform, item_data, itemdb, reform_item_list)
        self.reform_viewer_window.setWindowTitle(tr("window.reform_tool"))
        self.reform_viewer_window.resize(700, 600)
        self.reform_viewer_window.show()

    def _set_combo_by_key(self, combo, key: int):
        idx = combo.findData(key)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _update_monster_lookup_buttons(self) -> None:
        """傷害／減傷兩個查詢按鈕同步顯示目前專案已套用的怪物名稱。"""
        monster = getattr(self, "_monster_lookup_data", None) or {}
        name = str(monster.get("name") or "").strip() if isinstance(monster, dict) else ""
        base_label = tr("button.lookup_monster", "查詢怪物")
        label = f"{base_label} ({name})" if name else base_label
        for attr in ("btn_open_monster_lookup", "btn_open_monster_lookup_2"):
            button = getattr(self, attr, None)
            if button is not None:
                button.setText(label)
                button.setToolTip(label if name else "")

    def apply_monster_to_main_ui(self, m: dict):
        # 保留已解析的 API 怪物資料。專案只保存可 JSON 化的怪物欄位，
        # 不保存 API Key / 網路回應 / 本機快取路徑。
        self._monster_lookup_data = dict(m)
        self._update_monster_lookup_buttons()
        self._set_combo_by_key(self.size_box, m["size_id"])
        self._set_combo_by_key(self.element_box, m["element_id"])
        self.element_lv_input.setText(str(m["element_lv"]))
        self._set_combo_by_key(self.race_box, m["race_id"])
        self._set_combo_by_key(self.class_box, m["class_id"])

        self.defc_input.setText(f'{m["def_before"]}')
        self.mdefc_input.setText(f'{m["mdef_before"]}')
        self.def_input.setText(str(m["def_after"]))
        self.mdef_input.setText(str(m["mdef_after"]))

        self.res_input.setText(str(m["res"]))
        self.mres_input.setText(str(m["mres"]))

        self.monster_f_atk = str(m["monster_f_atk"])
        self.monster_c_atk = str(m["monster_c_atk"])
        self.monster_f_matk = str(m["monster_f_matk"])
        self.monster_c_matk = str(m["monster_c_matk"])

        self.monster_LUK = (m["monster_LUK"])/10#luk計算過來前先*10跳過來再/10以保持int數值。
        self.monster_luk_input.setText(f"{self.monster_LUK:g}")


    def _on_monster_luk_changed(self):
        self.monster_LUK = int(self.monster_luk_input.text() or 0)
        self.trigger_total_effect_update()

    def open_monster_lookup(self):
        dlg = MonsterLookupDialog(self)
        dlg.monsterSelected.connect(self.apply_monster_to_main_ui)

        # Apply exactly the ID entered in the Monster Lookup dialog, not a
        # sprite filename or monster name.  The visualizer also remembers the
        # ID when GRFs are still being indexed / the tab has not been opened.
        def _sync_visualizer_monster(_monster):
            visualizer = getattr(self, "damage_visualizer", None)
            if visualizer is not None:
                visualizer.select_monster_by_id(dlg.id_input.text().strip())

        dlg.monsterSelected.connect(_sync_visualizer_monster)
        dlg.monsterSelected.connect(lambda: (setattr(self, "_last_calc_state", None), self.trigger_total_effect_update()))
        dlg.exec()

    def open_rrfdamage_view(self):
        if self.rrfdamage_window is None:
            from RRF_compile_damage_view_raw_v4 import MainUI
            self.rrfdamage_window = MainUI()

        self.rrfdamage_window.show()
        self.rrfdamage_window.raise_()
        self.rrfdamage_window.activateWindow()


    def open_damage_calculator(self):
        atktype = getattr(self, "atktype", "physical")
        if atktype == "physical":
            atk = getattr(self, "ATK_ALL", 0)
        elif atktype == "d_b":
            atk = 100
        else:
            atk = getattr(self, "MATK_ALL", 0)

        # 空白專案尚未跑過技能計算，尚未建立這些計算結果屬性。
        steps = getattr(self, "steps", [])

        if self._damage_win is None:
            from Damage_view import DamageCalculator
            self._damage_win = DamageCalculator(matk=atk, steps=steps, atktype=atktype)
            self._damage_win.setAttribute(Qt.WA_DeleteOnClose, True)
            self._damage_win.destroyed.connect(lambda: setattr(self, "_damage_win", None))
        else:
            self._damage_win.set_data(atk, steps)

        # ✅ 以主視窗左上角(全域座標)為基準偏移
        offset = QPoint(430, 45)  # 偏移量
        base = self.mapToGlobal(QPoint(0, 0))  # 主視窗客戶區左上角的全域座標
        self._damage_win.move(base + offset)

        self._damage_win.show()
        self._damage_win.raise_()
        self._damage_win.activateWindow()


    def open_skill_tree(self):

        skill_tree.job_dict = job_dict
        skill_tree.load_skill_tree("data/SkillInfoList.lub")
        skill_tree.load_skill_treeview("data/skilltreeview.lub")

        self.skill_tree_window = skill_tree.SkillTreeWindow()

        # ★ 新增：把主視窗傳給技能樹視窗（這一行是關鍵）
        self.skill_tree_window.attach_main_window(self)

        job_id = self.input_fields["JOB"].currentData()
        job_key = job_dict[job_id]["id_jobneme"]

        # ★ 設定 callback
        self.skill_tree_window.on_close_callback = self.receive_skill_tree_result

        # ★ 設定職業（這會觸發 on_job_changed，但需要等 event-loop）
        idx = self.skill_tree_window.job_combo.findData(job_key)
        self.skill_tree_window.job_combo.setCurrentIndex(idx)

        # ---------------------------------------------------
        # ★ 在下一輪事件（Qt）再執行 restore → 此時 on_job_changed 已初始化完成
        # ---------------------------------------------------
        def do_restore():
            self.restore_skill_tree_levels()

            # ★ 套用技能等級
            self.skill_tree_window.tree_widget.refresh_levels(
                self.skill_tree_window.current_skill_map_job,
                self.skill_tree_window.current_levels
            )

            # ★ 重算點數
            self.skill_tree_window.recalc_region_used()
            self.skill_tree_window.update_points_label()

        QTimer.singleShot(0, do_restore)
        self.input_fields["JOB"].setEnabled(False)
        self.skill_btn.setEnabled(False)
        self.skill_tree_window.show()


    def receive_skill_tree_result(self, text):
        # ★ 將 SkillTree 回傳結果寫入 技能 note 欄位
        self.refine_inputs_ui["技能"]["note"].setPlainText(text)
        #self.refine_inputs_ui["技能"]["note_ui"].setPlainText(text)
        self.input_fields["JOB"].setEnabled(True)
        self.skill_btn.setEnabled(True)
        self.trigger_total_effect_update()


    def restore_skill_tree_levels(self):
        import re
        from skill_tree import skill_code_to_id

        note_widget = self.refine_inputs_ui["技能"]["note"]
        note = note_widget.toPlainText().strip()
        if not note:
            return

        matches = re.findall(r"EnableSkill\((\d+),\s*(\d+)\)", note)
        if not matches:
            return

        restored = {}

        # skill_code_to_id = { "SKIDNAME" : 1234 }
        for code, sid in skill_code_to_id.items():
            for sid2, lv in matches:
                if sid == int(sid2):
                    restored[code] = int(lv)

        if hasattr(self, "skill_tree_window"):
            self.skill_tree_window.current_levels = restored


    def update_window_title(self):
        filename = os.path.basename(self.current_file) if self.current_file else "未命名"
        self.setWindowTitle(tr("window.main_with_file", version=Version, filename=filename, Server_area=Server_area))
        self._sync_current_workspace_tab()

    def _include_job_stat_bonus(self) -> bool:
        """Return whether the current character calculation includes job stats."""
        checkbox = getattr(self, "include_job_bonus_checkbox", None)
        return True if checkbox is None else bool(checkbox.isChecked())

    def _configure_calculation_context(self, context):
        """Apply UI-only calculation switches to a shared Core context."""
        context.include_job_bonus = self._include_job_stat_bonus()
        return context
    
    def replace_custom_calc_content(self, *_args, render_output=True, force_recalc=False,
                                  prepare_status_only=False):
        # 特殊 CheckBox 狀態
        special_state = "|".join(
            f"{key}:{checkbox.isChecked()}"
            for key, checkbox in self.special_checkboxes.items()
        )
                        #轉成全域變數
        def get_effect_multiplier(category, index):
            return getattr(self, f"{category}_{index}", 0)
        
        result = []
        stat_names = ["STR", "AGI", "VIT", "INT", "DEX", "LUK",
                      "POW", "STA", "WIS", "SPL", "CON", "CRT"]

        # === 從 UI 中取 BaseLv 與 JobLv ===
        try:
            base_lv = int(self.input_fields["BaseLv"].text())
        except:
            base_lv = 0

        try:
            job_lv = int(self.input_fields["JobLv"].text())
        except:
            job_lv = 0

        globals()["BaseLv"] = base_lv
        globals()["JobLv"] = job_lv

        # === 從 UI 輸入 + 職業 + 裝備效果取各項能力加成 ===
        job_id = self.input_fields["JOB"].currentData()
        job_bonus = job_dict.get(job_id, {}).get("TJobMaxPoint", [])
        if not self._include_job_stat_bonus():
            job_bonus = []
        globals()["job_idcore"] = job_dict[job_id]["id"]#取得職業ID代號
        raw_effects = getattr(self, "effect_dict_raw", {})
        base_values = {}
        for stat in stat_names:
            try:
                base_values[stat] = self.input_fields[stat].text()
            except Exception:
                base_values[stat] = 0
        base_equipment_stats = {
            stat: globals().get(f"base_equip_{stat}", 0)
            for stat in stat_names
        }
        stat_breakdown = core_calculate_stat_breakdown(
            base_values=base_values,
            job_bonus=job_bonus,
            effect_dict=raw_effects,
            base_equipment_stats=base_equipment_stats,
        )
        for stat in stat_names:
            values = stat_breakdown[stat]
            globals()[f"base_{stat}"] = values["base"]
            globals()[f"job_{stat}"] = values["job"]
            globals()[f"equip_{stat}"] = values["equip"]
            globals()[f"base_equip_{stat}"] = values["base_equip"]
            globals()[f"total_{stat}"] = values["total"]

        #current_text = self.custom_calc_box.toPlainText()
        # 減傷計算分頁的目標欄位維持與傷害計算同步；初始化/讀檔/查怪時也能自動補齊。
        self._sync_damage_to_body_target_fields()

        skill_key = self.skill_box.currentData()
        skill_lv = int(self.skill_LV_input.text()) if self.skill_LV_input.text().isdigit() else 0

        
        # 計算狀態使用完整效果，不使用會被「隱藏物理/魔法」改變的 UI 文字。
        equip_state = "\n".join(getattr(self, "total_combined_raw", []) or [])
        # 目標設定選項
        size_key = self.size_box.currentData()
        element_key = self.element_box.currentData()
        race_key = self.race_box.currentData()
        class_key = self.class_box.currentData()
        element_lv_key = self.element_lv_input.text() or 1
        user_element_key = self.attack_element_box.currentData()
        damage_reduction_key = self.damage_reduction_combobox.currentIndex()
        MD_BETELGEUSE_data = int(self.MD_BETELGEUSE_total)
        #monsterDamage_key = self.monsterDamage_input.text() or "0"#指定魔物增傷UI
        # 整數輸入值（注意空字串要預設為 0）
        d_ef = self.def_input.text() or "0"
        defc = self.defc_input.text() or "0"
        res = self.res_input.text() or "0"
        mdef = self.mdef_input.text() or "0"
        mdefc = self.mdefc_input.text() or "0"
        mres = self.mres_input.text() or "0"
        skill_formula = self.skill_formula_input.text()
        weapon_class = global_weapon_type_map.get(4, 0)
        # 組合新的 state_key
        weight_state = tuple(widget.text() for widget in self.skill_weight_inputs.values())
        state_key = f"{weight_state}|{weapon_class}|{MHP_NOW}|{MSP_NOW}|{BaseLv}|{Use_skill_levels}|{skill_formula}|{skill_key}|{skill_lv}|{equip_state}|{special_state}|{size_key}|{element_key}|{race_key}|{class_key}|{d_ef}|{defc}|{res}|{mdef}|{mdefc}|{mres}|{element_lv_key}|{user_element_key}|{total_STR}|{total_AGI}|{total_VIT}|{total_INT}|{total_DEX}|{total_LUK}|{total_POW}|{total_STA}|{total_WIS}|{total_SPL}|{total_CON}|{total_CRT}|{MD_BETELGEUSE_data}|{damage_reduction_key}"
        MD_BETELGEUSE_state_key = f"{size_key}|{element_key}|{race_key}|{class_key}|{element_lv_key}|{d_ef}|{defc}|{res}|{mdef}|{mdefc}|{mres}|{damage_reduction_key}"
        #print(f"{MD_BETELGEUSE_state_key}")

        MD_BETELGEUSE_set_key = "2|0|9|1|2|346|191|500|102|105|500|2"

        if MD_BETELGEUSE_state_key == MD_BETELGEUSE_set_key:
            self.MD_BETELGEUSE_label_def.setVisible(True)
            self.MD_BETELGEUSE_combo_def.setVisible(True)
            self.MD_BETELGEUSE_label_soul.setVisible(True)
            self.MD_BETELGEUSE_combo_soul.setVisible(True)
            self.MD_BETELGEUSE_label_total_title.setVisible(True)
            self.MD_BETELGEUSE_label_total.setVisible(True)
        else:
            self.MD_BETELGEUSE_label_def.setVisible(False)
            self.MD_BETELGEUSE_combo_def.setVisible(False)
            self.MD_BETELGEUSE_label_soul.setVisible(False)
            self.MD_BETELGEUSE_combo_soul.setVisible(False)
            self.MD_BETELGEUSE_label_total_title.setVisible(False)
            self.MD_BETELGEUSE_label_total.setVisible(False)
            # 計算流程內部重設 ComboBox 時不要再觸發另一輪計算。
            self.MD_BETELGEUSE_combo_def.blockSignals(True)
            self.MD_BETELGEUSE_combo_soul.blockSignals(True)
            try:
                self.MD_BETELGEUSE_combo_def.setCurrentIndex(0)
                self.MD_BETELGEUSE_combo_soul.setCurrentIndex(0)
            finally:
                self.MD_BETELGEUSE_combo_def.blockSignals(False)
                self.MD_BETELGEUSE_combo_soul.blockSignals(False)
            MD_BETELGEUSE_data = 0


        if not force_recalc and getattr(self, "_last_calc_state", None) == state_key:
            print("【⛔ 裝備效果沒有更動，跳過運算。】")
            return  # ⛔ 跳過重複運算

        # 預覽計算（render_output=False）不更新快取；
        # 最終真正輸出時才記錄狀態，避免第一輪把第二輪擋掉。
        if render_output:
            self._last_calc_state = state_key

        print("【🧠 執行 replace_custom_calc_content()】")
        # 原本你的公式解析邏輯

        #心神凝聚計算
        #print(f"base_equip_AGI{base_equip_AGI} base_AGI{base_AGI} job_AGI{job_AGI}")
        #print(f"base_equip_DEX{base_equip_DEX} base_DEX{base_DEX} job_DEX{job_DEX}")
        globals()["skill_focus_AGI"] = stat_breakdown["AGI"]["focus"]
        globals()["skill_focus_DEX"] = stat_breakdown["DEX"]["focus"]
        #======================取所有增傷資料到變數區=====================
        effect_dict = getattr(self, "effect_dict_raw", {})
        globals()["HP"] = sum(val for val, _ in effect_dict.get(("MHP", ""), []))
        globals()["HPPercent"] = sum(val for val, _ in effect_dict.get(("MHP%", "%"), []))
        globals()["SP"] = sum(val for val, _ in effect_dict.get(("MSP", ""), []))
        globals()["SPPercent"] = sum(val for val, _ in effect_dict.get(("MSP%", "%"), []))
        globals()["HPRegenPercent"] = sum(val for val, _ in effect_dict.get(("HP自然恢復%", "%"), []))
        globals()["SPRegenPercent"] = sum(val for val, _ in effect_dict.get(("SP自然恢復%", "%"), []))

        # The preliminary pass only supplies stats and HP/SP bonuses to the
        # status display. Damage formulas and presentation run once, afterwards.
        if prepare_status_only:
            return

        #print(f"hp:{HP} hp%:{HPPercent}sp:{SP} sp%:{SPPercent} h恢復{HPRegenPercent}s恢復 {SPRegenPercent}")
        #呼叫處理物理,魔法增傷,無視防禦 例:(對"小型"敵人的魔法傷害 +5%)
        self.apply_all_damage_effects(effect_dict)
        #主手武器類型(數字)
        weapon_class = global_weapon_type_map.get(4, 0)
        #副手武器類型(數字)
        Subweapon_class = global_weapon_type_map.get(3, 0)        
        #主手武器類型(代號)
        globals()["weapon_codes"] = weapon_class_codes.get(weapon_class, "?")
        #副手武器類型(數字)
        globals()["Subweapon_codes"] = 0 if Subweapon_class == 0 else 2
        #print(f"副手武器類型代號 {Subweapon_codes}")
        #裝備ATK(不含武器)
        globals()["ATK_armor"] = sum(val for val, _ in effect_dict.get(("ATK", ""), []))
        #修煉ATK
        globals()["WeaponMasteryATK"] = sum(val for val, _ in effect_dict.get(("修煉ATK", ""), []))
        #修煉ATK
        globals()["KamuiATK"] = sum(val for val, _ in effect_dict.get(("神威ATK", ""), []))
        #裝備MATK(不含武器)
        globals()["MATK_armor"] = sum(val for val, _ in effect_dict.get(("MATK", ""), []))
        #裝備ATK%
        globals()["ATK_percent"] = sum(val for val, _ in effect_dict.get(("ATK%", "%"), []))
        #裝備MATK%
        globals()["MATK_percent"] = sum(val for val, _ in effect_dict.get(("MATK%", "%"), []))
        #武器ATK
        #globals()["ATK_Mweapon"] = sum(val for val, _ in effect_dict.get(("武器ATK", ""), []))#捨棄ui資料，改成map資料
        globals()["ATK_Mweapon"] = global_weapon_atk_map.get(4, 0)#主手
        globals()["ATK_MweaponL"] = global_weapon_atk_map.get(3, 0)#副手
        #武器MATK
        #globals()["MATK_Mweapon"] = sum(val for val, _ in effect_dict.get(("武器MATK", ""), []))#捨棄ui資料，改成map資料
        globals()["MATK_Mweapon"] = global_weapon_matk_map.get(4, 0)#主手
        globals()["MATK_MweaponL"] = global_weapon_matk_map.get(3, 0)#副手
        #武器等級
        #globals()["weapon_Level"] = sum(val for val, _ in effect_dict.get(("武器等級", ""), []))#捨棄ui資料，改成map資料
        globals()["weaponR_Level"] = global_weapon_level_map.get(4, 0)#主手
        globals()["weaponL_Level"] = global_weapon_level_map.get(3, 0)#副手
        #print(f"武器等級R{weaponR_Level} L{weaponL_Level}")
        #箭矢彈藥ATK
        globals()["ammoATK"] = sum(val for val, _ in effect_dict.get(("箭矢/彈藥ATK", ""), []))
        #砲彈ATK
        globals()["CannonballATK"] = sum(val for val, _ in effect_dict.get(("砲彈ATK", ""), []))
        #武器精煉R右L左
        globals()["weaponRefineR"] = int(self.refine_inputs_ui["右手(武器)"]["refine"].text().strip() or 0)
        globals()["weaponRefineL"] = int(self.refine_inputs_ui["左手(盾牌)"]["refine"].text().strip() or 0)
        #武器階級R右L左
        globals()["weaponGradeR"] = int(self.refine_inputs_ui["右手(武器)"]["grade"].currentIndex())
        globals()["weaponGradeL"] = int(self.refine_inputs_ui["左手(盾牌)"]["grade"].currentIndex())
        #print(f"{weaponRefineR} {weaponRefineL} {weaponGradeR} {weaponGradeL}")
        globals()["PATK"] = sum(val for val, _ in effect_dict.get(("P.ATK", ""), []))
        globals()["SMATK"] = sum(val for val, _ in effect_dict.get(("S.MATK", ""), []))
        #print(f"S.MATK{SMATK}")
        #公式用
        #260920高階拳刃修煉需跟公式相乘去掉小數點。
        SKILL_ASC_KATAR = (enabled_skill_levels.get(376,0) * 2) + 10 if weapon_class == 16 else 0#高階拳刃修煉
        #print(f"高階拳刃修煉 {SKILL_ASC_KATAR}")


        # 從下拉選單與欄位取得目標資訊
        target_size    = self.size_box.currentData()
        target_element = self.element_box.currentData()#複製到trigger_total_effect_update先取得
        monster_attack_element = self.monster_body_element_box.currentData()
        target_race    = self.race_box.currentData()
        target_class   = self.class_box.currentData()
        User_attack_element = self.attack_element_box.currentData()

        #輸出ROCalculator全域變數區 globals()[""] = 
        globals()["RaceMatkPercent"] = get_effect_multiplier('MD_Race', target_race) + get_effect_multiplier('MD_Race', 9999)#魔法種族
        globals()["SizeMatkPercent"] = get_effect_multiplier('MD_size', target_size)#魔法體型
        globals()["LevelMatkPercent"] = get_effect_multiplier('MD_class', target_class)#魔法階級
        globals()["ElementalMatkPercent"] = get_effect_multiplier('MD_element', target_element) + get_effect_multiplier('MD_element', 10)#魔法屬性對象
        globals()["ElementalMagicPercent"] = get_effect_multiplier('MD_Damage', User_attack_element) + get_effect_multiplier('MD_Damage', 10)#屬性魔法
        globals()["RaceAtkPercent"] = get_effect_multiplier('D_Race', target_race) + get_effect_multiplier('D_Race', 9999)#物理種族
        globals()["SizeAtkPercent"] = get_effect_multiplier('D_size', target_size)#物理體型
        globals()["LevelAtkPercent"] = get_effect_multiplier('D_class', target_class)#物理階級
        globals()["ElementalAtkPercent"] = get_effect_multiplier('D_element', target_element) + get_effect_multiplier('D_element', 10)#物理屬性對象
        globals()["target_monsterDamage"] = sum(val for val, _ in effect_dict.get((f"特定魔物物理增傷", "%"), []))
        globals()["target_monsterMDamage"] = sum(val for val, _ in effect_dict.get((f"特定魔物魔法增傷", "%"), []))

        
        #========================以上魔法增傷===================
        

        try:
            target_element_lv = int(self.element_lv_input.text() or 1)#目標屬性等級
        except ValueError:
            target_element_lv = 1
        try:
            target_def = int(self.def_input.text() or 0)
        except ValueError:
            target_def = 0
        try:
            target_defc = int(self.defc_input.text() or 0)
        except ValueError:
            target_defc = 0
        try:
            target_res = int(self.res_input.text() or 0)
        except ValueError:
            target_res = 0
        try:
            target_mdef = int(self.mdef_input.text() or 0)
        except ValueError:
            target_mdef = 0
        try:
            target_mdefc = int(self.mdefc_input.text() or 0)
        except ValueError:
            target_mdefc = 0
        try:
            target_mres = int(self.mres_input.text() or 0)
        except ValueError:
            target_mres = 0

        #=======取得目前有的技能等級如果沒有回傳0        
        def GSklv(skill_id):
            return enabled_skill_levels.get(skill_id, 0)  # 若沒有這個技能，預設回傳 0
        def GUSklv(skill_id):
            v = Use_skill_levels.get(skill_id, 0)  # 沒有就 0
            if isinstance(v, bool):
                return int(v)  # True->1, False->0
            return v

        #處理公式中的動態變數========================
        def replace_gusklv_calls(formula: str) -> str:
            return _core_stage17_replace_gusklv_calls(formula, Use_skill_levels)


        def replace_custom_calls(formula):
            global global_weapon_type_map
            return _core_stage17_replace_custom_calls(formula, global_weapon_type_map.get(4, 0))
        


        #=================== 特殊增傷ui取得/處理區===================
        #萬紫/震裂4
        skill_wanzih4_buff = 100/100 if self.special_checkboxes["wanzih_checkbox"].isChecked() and 2 <= User_attack_element <= 3 else 0
        #毒耐性弱化
        skill_poison_weak_buff = 50/100 if self.special_checkboxes["poison_weak_checkbox"].isChecked() and User_attack_element == 5 else 0
        #魔力中毒
        magic_poison_buff = 50/100 if self.special_checkboxes["magic_poison_checkbox"].isChecked() else 0
        #屬性紋章
        attribute_seal_buff = 1+50/100 if self.special_checkboxes["attribute_seal_checkbox"].isChecked() and 1 <= User_attack_element <= 4 else 1
        #潛擊
        is_sneak_checked = self.special_checkboxes["sneak_attack_checkbox"].isChecked()
        sneak_attack_buff = 1+30/100 if is_sneak_checked and target_class == 0 else 1+15/100 if is_sneak_checked else 0
        sneak_MDattack_buff = 30 if is_sneak_checked and target_class == 0 else 15 if is_sneak_checked else 0
        #致命塗毒
        EDP_attack = 300 if int(GUSklv(378)) == 1 else 0 #378
        #爪痕
        is_DARKCROW_checked = self.special_checkboxes["DARKCROW_attack_checkbox"].isChecked()
        DARKCROW_attack_buff = 1+150/100 if is_DARKCROW_checked and target_class == 0 else 1+75/100 if is_DARKCROW_checked else 0
        #撼動
        RUSH_attack_buff = 1+50/100 if self.special_checkboxes["RUSH_attack_checkbox"].isChecked() else 0
        #孢子
        SPORE_attack_buff = 1+5/100 if self.special_checkboxes["SPORE_attack_checkbox"].isChecked() else 0
        #聖油
        OLEUM_attack_buff = 1+15/100 if self.special_checkboxes["OLEUM_attack_checkbox"].isChecked() else 0
        #魔力增幅
        SKILL_HW_MAGICPOWER = 10 if int(GUSklv(366)) == 1 else 0  # 366
        #天怒
        PR_LEXAETERNA_buff = 100 if self.special_checkboxes["PR_LEXAETERNA_checkbox"].isChecked() else 0
        #鐵虎咆嘯
        #Use_skill_levels[5436] = True if self.special_checkboxes["SH_HOWLING_OF_CHUL_HO_checkbox"].isChecked() else 0
        #太陽和月亮和星星的融合 全部吃爆擊
        sg_mix = 0.5 if int(GUSklv(444)) == 1 else 0  # 444
        #溫暖風判段
        SEVENWIND = 1 if int(GUSklv(425)) == 1 else 0  # 425
        #加油
        tk_power = int(GSklv(424))*20  # 424
        #奇蹟/憎惡段
        SG_HATE = 1 if int(GUSklv(434)) == 1 else 0  # 434
        #靈氣劍
        LK_AURABLADE = base_lv * (3 + int(GSklv(355))) if int(GUSklv(355)) == 1 else 0  # 355
        """
        target_size       # 來自 體型 的數值
        target_element    # 屬性編號
        target_element_lv # 目標屬性等級
        target_race       # 種族代碼C
        target_class      # 階級代碼
        target_mdef       # 數字輸入 MDEF前
        target_mdefc      # 數字輸入 MDEF後
        target_mres       # 數字輸入 MRES
        User_attack_element #施展屬性
        """
        #=============參考動態變數自動抓技能%=(裝備段)==============
        # 從 skill_box 取得目前選中的技能名稱（顯示文字）
        selected_skill_name = self.skill_box.currentText()
        globals()["Use_Skills"] = sum(val for val, _ in effect_dict.get((f"技能【{selected_skill_name}】傷害(裝備段)", "%"), []))
        #=============參考動態變數自動抓技能%=(技能段)==============      
        passive_skill_buff = sum(val for val, _ in effect_dict.get((f"技能【{selected_skill_name}】傷害(技能段)", "%"), []))
        #=====================其他物理增傷/抗性========================
        globals()["MeleeAttackDamage"] = sum(val for val, _ in effect_dict.get((f"近距離物理傷害", "%"), []))
        globals()["RangeAttackDamage"] = sum(val for val, _ in effect_dict.get((f"遠距離物理傷害", "%"), []))
        globals()["body_MeleeAttackDamage"] = sum(val for val, _ in effect_dict.get((f"受到近距離物理傷害", "%"), []))
        globals()["body_RangeAttackDamage"] = sum(val for val, _ in effect_dict.get((f"受到遠距離物理傷害", "%"), []))
        globals()["Damage_CRI"] = sum(val for val, _ in effect_dict.get((f"爆擊傷害", "%"), []))
        globals()["Damage_HIT"] = sum(val for val, _ in effect_dict.get((f"物理命中傷害", "%"), []))
        globals()["BowAtk"] = sum(val for val, _ in effect_dict.get((f"弓攻擊力", "%"), []))
        globals()["CRATE"] = sum(val for val, _ in effect_dict.get((f"C.RATE", ""), []))   
        Ignore_size = sum(val for val, _ in effect_dict.get((f"武器體型修正", "%"), []))   
        if any("武器浸透勁效果" in key for (key, unit) in effect_dict.keys()):
            print("有武器浸透勁效果")
            Use_skill_levels[266] = True
        # === Stage 21.24: skill timing modifiers are aggregated in ro_core.py ===
        #ASPD計算
        atkaspd = -sum(val for val, _ in effect_dict.get(("(2轉以下)攻擊後延遲", "%"), []))
        #print(f"(2轉以下)攻擊後延遲減少：{atkaspd}%")
        aspdno = sum(val for val, _ in effect_dict.get(("(2轉以下)ASPD", ""), []))
        #print(f"(2轉以下)最終ASPD：{aspdno}")   
        atkaspd_2 = -sum(val for val, _ in effect_dict.get(("攻擊後延遲", "%"), []))        
        #print(f"攻擊後延遲減少：{atkaspd_2}%")
        aspdno_2 = sum(val for val, _ in effect_dict.get(("ASPD", ""), []))
        #print(f"最終ASPD：{aspdno_2}")        
        has_shield = True if global_armor_weapon_map.get(3, 0) == "armor" else False
        #print(f"副手拿盾：{has_shield}")
       
        if global_armor_weapon_map.get(3, 0) in ("Mweapon","Rweapon"):
            # 雙刀（右手/左手）
            #print("雙手模式")
            aspd = self.calc_aspd(
                WPASPDdata, job_id=job_id, agi=total_AGI, dex=total_DEX,
                dual_wield=True,
                right_weapon_type=global_weapon_type_map.get(4, 0),
                left_weapon_type=global_weapon_type_map.get(3, 0),
                cat1_rate=atkaspd, cat1_flat=aspdno,
                cat2_rate=atkaspd_2, cat2_flat=aspdno_2
            )
        else:
            #print("單手模式")
            # 一般（可持盾）
            aspd = self.calc_aspd(
                WPASPDdata, job_id=job_id, agi=total_AGI, dex=total_DEX,
                weapon_type=global_weapon_type_map.get(4, 0), has_shield=has_shield,
                cat1_rate=atkaspd, cat1_flat=aspdno,    # 15% + 2 點（也可用 0.15）
                cat2_rate=atkaspd_2, cat2_flat=aspdno_2
            )        

        
        gcdtotal_raw_s = update_skill_delay_labels(#更新固定變動冷卻後延數值
                skill_name=selected_skill_name,
                skill_map_all=skill_map_all,
                lua_text=self.lua_text,
                fix_label=self.fix_label,
                delay_label=self.Delay_label,
                cast_bar=self.cast_bar,
                skill_level=skill_lv,
                effect_dict=effect_dict,
                total_dex=total_DEX,
                total_int=total_INT,
            )
        

        if isinstance(aspd, (int, float)):
            # ASPD 對應每次攻擊的理論間隔，於第四軌持續循環顯示剩餘秒數。
            self.cast_bar.set_aspd(aspd)
            aspds = 50/(200-min(193,int(aspd)))
            if gcdtotal_raw_s <= 0:
                ASPD_GCD = 0
            else:
                ASPD_GCD = max(0,math.ceil((1 - ((1 / (50 / (200 - min(193,int(aspd))))) / gcdtotal_raw_s)) / 0.01))
            if render_output:
                self.ASPD_label.setText(tr("label.aspd_info", aspd=aspd, aspds=f"{aspds:.2f}", gcd=ASPD_GCD))
        else:
            self.cast_bar.set_aspd(None)
            if render_output:
                self.ASPD_label.setText(tr("label.aspd_weapon_not_supported"))

        #=======================技能欄公式====================
        #====================DEF計算==================
        #====================MRES,MDEF計算===================
        #====================MDEF計算==================
        #====================RES/MRES計算==================
            
        # === [1] 取得技能 row
        skill_row = skill_df[skill_df["Name"] == selected_skill_name]
        if skill_row.empty:
            # 給一個「空內容但欄位齊全」的 Series
            skill_row = pd.Series({col: None for col in skill_df.columns})
        else:
            skill_row = skill_row.iloc[0]

        # 半無視 / DEF / MDEF / RES / MRES 已集中到 ro_core，Desktop 只保留變數相容層。
        half_bypass_def = int(skill_row["half_bypass_def"]) if pd.notna(skill_row.get("half_bypass_def")) else 0
        half_bypass_res = int(skill_row["half_bypass_res"]) if pd.notna(skill_row.get("half_bypass_res")) else 0
        defense_factors = _core_stage17_calculate_target_defense_factors(
            effect_dict=effect_dict,
            target_race=target_race,
            target_class=target_class,
            target_def=target_def,
            target_defc=target_defc,
            target_res=target_res,
            target_mdef=target_mdef,
            target_mres=target_mres,
            half_bypass_def=half_bypass_def,
            half_bypass_res=half_bypass_res,
        )
        def_reduction = defense_factors["def_reduction"]
        mdef_reduction = defense_factors["mdef_reduction"]
        res_reduction = defense_factors["res_reduction"]
        mres_reduction = defense_factors["mres_reduction"]
        damage_nodef = defense_factors["def_multiplier"]
        Mdamage_nomdef = defense_factors["mdef_multiplier"]
        damage_nores = defense_factors["res_multiplier"]
        Mdamage_nomres = defense_factors["mres_multiplier"]
        target_defc = defense_factors["target_defc"]

        # 查詢屬性倍率函數
        def get_damage_multiplier(attacker_element: int, defender_element: int, level: int) -> int:
            return _core_stage17_get_damage_multiplier(attacker_element, defender_element, level)

        
        # 武器體型懲罰(物理)
        def get_size_penalty(weapon_class: int, target_size: int) -> float:
            return _core_stage17_get_size_penalty(weapon_class, target_size)


        #==========================精煉計算=========================
        #武器ATK精煉計算
        patk_refine_total = 0
        atk_refine_total, patk_refine_total, refineoveratk ,refineoveratk_min = self.calc_weapon_refine_atk(weaponR_Level, weaponRefineR, weaponGradeR)
        atk_refine_total_L, patk_refine_total_L, refineoveratk_L, refineoveratk_L_min = self.calc_weapon_refine_atk(weaponL_Level, weaponRefineL, weaponGradeL)#atk_refine_total_L 副手不計算ATK 只計算PATK
        #PATK(裝備+精煉+特性素質)
        globals()["total_PATK"] = PATK + int(total_POW/3) + int(total_CON/5) + patk_refine_total + patk_refine_total_L
        #武器MATK精煉計算
        smatk_refine_total = 0
        matk_refine_total, smatk_refine_total, refineovermatk, refineovermatk_min = self.calc_weapon_refine_matk(weaponR_Level, weaponRefineR, weaponGradeR)
        matk_refine_total_L, smatk_refine_total_L, refineovermatk_L ,refineovermatk_L_min = self.calc_weapon_refine_matk(weaponL_Level, weaponRefineL, weaponGradeL)
        #SMATK(裝備+精煉+特性素質)
        total_SMATK = SMATK + int(total_SPL/3) + int(total_CON/5) + smatk_refine_total + smatk_refine_total_L
        #============================魔法各增傷計算區============================


        def visual_length(s: str) -> int:
            """計算視覺寬度：全形字算2，半形算1"""
            width = 0
            for c in s:
                width += 2 if ord(c) > 255 else 1
            return width

        def pad_label(label: str, total_width: int = 22) -> str:
            """依據視覺寬度補空格，讓冒號後對齊"""
            space_count = total_width - visual_length(label)
            return label + " " * max(space_count, 0)
        

        #物理===================     
        #浸透勁效果
        def_reduction_temp = int(100-def_reduction) #總階級種族破防-浸透勁破防100% 
        WPINVESTIGATEATK = max(0,int((target_def/2) + (target_def/2)*(def_reduction_temp/100))) if GUSklv(266) == 1 else 0 
        target_defc = 0 if GUSklv(266) == 1 else target_defc
        #print(f"浸透勁效果後atk+{WPINVESTIGATEATK}")
        #近傷ATK
        #NATK = int(BaseLv/4) + int(total_STR) + int(total_DEX/5) + int(total_LUK/3) + int(total_POW*5)
        NATK = int((BaseLv/4) + (total_STR) + (total_DEX/5) + (total_LUK/3) + (total_POW*5))
        #遠傷ATK(弓槍樂器鞭子)
        #FATK = int(BaseLv/4) + int(total_STR/5) + int(total_DEX) + int(total_LUK/3) + int(total_POW*5)
        FATK = int((BaseLv/4) + (total_STR/5) + (total_DEX) + (total_LUK/3) + (total_POW*5))
        #後ATK (只給面板顯示不參與計算)
        AKTC = ATK_Mweapon + ATK_armor + atk_refine_total + WPINVESTIGATEATK
        #C.RATE
        total_CRATE = CRATE + int(total_CRT/3)

        if weapon_class in (11,13,14,17,18,19,20,21):#DEX系
            #武器基礎ATK(dex)
            if int(GUSklv(114)) == 1:
                BasicsWeaponATK_min = ATK_Mweapon * (1+ (total_DEX/200) + (weaponR_Level*0.05))
            else:
                BasicsWeaponATK_min = ATK_Mweapon * (1+ (total_DEX/200) - (weaponR_Level*0.05))

            BasicsWeaponATK = ATK_Mweapon * (1+ (total_DEX/200) + (weaponR_Level*0.05))
            
        else:#STR系
            #武器基礎ATK(STR)
            if int(GUSklv(114)) == 1:
                BasicsWeaponATK_min = ATK_Mweapon * (1+ (total_STR/200) + (weaponR_Level*0.05))
            else:
                BasicsWeaponATK_min = ATK_Mweapon * (1+ (total_STR/200) - (weaponR_Level*0.05))

            BasicsWeaponATK = ATK_Mweapon * (1+ (total_STR/200) + (weaponR_Level*0.05))
        
        #print(f"BasicsWeaponATK:{BasicsWeaponATK}")
        #精煉武器ATK
        if weapon_class in (11,13,14,17,18,19,20,21):#DEX系
            refineWeaponATK_min = int(BasicsWeaponATK_min + atk_refine_total - refineoveratk )
            refineWeaponATK = int(BasicsWeaponATK + atk_refine_total - refineoveratk)  
        else:#STR系
            refineWeaponATK_min = int(BasicsWeaponATK_min + atk_refine_total + refineoveratk_min - refineoveratk )
            refineWeaponATK = int(BasicsWeaponATK + atk_refine_total)  
        #print(f"refineWeaponATK:{refineWeaponATK}")

        #武器體型修正
        Weaponpunish = 1 if Ignore_size >= 100 else get_size_penalty(weapon_class, target_size)
        #取得武器小中大體型懲罰
        globals()["weapon_weapon_size0"] = get_size_penalty(weapon_class, 0)*100
        globals()["weapon_weapon_size1"] = get_size_penalty(weapon_class, 1)*100
        globals()["weapon_weapon_size2"] = get_size_penalty(weapon_class, 2)*100
        #奇蹟憎惡增傷處理 最大總和增傷75%
        if SG_HATE == 1:            
            if target_size == 2:
                SG_HATE_EXCEL = min(int((total_STR + total_DEX + total_LUK + base_lv) / 3), 75)
            else:
                SG_HATE_EXCEL = min(int((total_DEX + total_LUK + base_lv) / 3), 75)
        else:
            SG_HATE_EXCEL = 0

        #print(f"Ignore_size:{Ignore_size}") 
        #print(f"武器體型修正:{Weaponpunish}")   
        #(精煉武器ATK*體型懲罰)+箭矢彈藥ATK
        refineammoATK_min = int(refineWeaponATK_min * Weaponpunish) + ammoATK
        refineammoATK = int(refineWeaponATK * Weaponpunish) + ammoATK
        
        #怒爆或致命塗毒 1+(怒爆20%/致命塗毒25%)*屬性倍率 
        #致命塗毒
        EDP = 1 + 0.25 * (get_damage_multiplier(5, target_element, target_element_lv)/100) if int(GUSklv(378)) == 1 else 1
        #怒爆
        MAGNUM = 1 + 0.2 * (get_damage_multiplier(3, target_element, target_element_lv)/100) if int(GUSklv(7)) == 1 else 1
        #print(f"EDP:{EDP},MAGNUM:{MAGNUM}")
        # specialATK_min = int(refineammoATK_min * EDP * MAGNUM) 
        # specialATK = int(refineammoATK * EDP * MAGNUM)
        if int(GUSklv(378)) == 2 and int(GUSklv(7)) == 2:#測試用 應該是不會有
            specialATK_min = int(refineammoATK_min * EDP * MAGNUM) 
            specialATK = int(refineammoATK * EDP * MAGNUM) 
        elif int(GUSklv(378)) == 1:
            specialATK_min = int(refineammoATK_min * EDP) 
            specialATK = int(refineammoATK * EDP) 
        elif int(GUSklv(7)) == 1:
            specialATK_min = int(refineammoATK_min * MAGNUM)
            specialATK = int(refineammoATK * MAGNUM)
        else:
            specialATK_min = int(refineammoATK_min)
            specialATK = int(refineammoATK)

        #前素質總ATK
        if weapon_class in (11,13,14,17,18,19,20,21):#DEX系
            #ATKF = int((FATK*2) * (get_damage_multiplier(User_attack_element, target_element, target_element_lv)/100))
            if SEVENWIND == 1:#判斷暖風轉屬
                ATKF = int((FATK*2) * (get_damage_multiplier(User_attack_element, target_element, target_element_lv)/100)) #溫暖風轉屬
            else:
                ATKF = int((FATK*2) * (get_damage_multiplier(0, target_element, target_element_lv)/100)) #前段強制無屬 除非溫暖風轉屬
        else:#STR系
            if SEVENWIND == 1:#判斷暖風轉屬
                ATKF = int((NATK*2) * (get_damage_multiplier(User_attack_element, target_element, target_element_lv)/100)) #溫暖風轉屬
            else:
                ATKF = int((NATK*2) * (get_damage_multiplier(0, target_element, target_element_lv)/100)) #前段強制無屬 除非溫暖風轉屬
        
        #後武器總ATK
        ATKC_Mweapon_ALL_min = (specialATK_min + ATK_armor + WPINVESTIGATEATK) 
        ATKC_Mweapon_ALL = (specialATK + ATK_armor + WPINVESTIGATEATK) 
        self.ATK_ALL = ATKC_Mweapon_ALL
        #print(f"ATKC_Mweapon_ALL:{ATKC_Mweapon_ALL}")

        
        #魔法===================
        #前MATK
        MATKF = int(BaseLv/4) + int(total_INT*1.5) + int(total_DEX/5) + int(total_LUK/3) + int(total_SPL*5)
        #後MATK
        MATKC = MATK_armor + MATK_Mweapon + MATK_MweaponL + matk_refine_total + matk_refine_total_L
        #武器MATK
        if int(GUSklv(2206)) == 1:
            MATK_Mweapon_ALL_min = MATKF + ((matk_refine_total + matk_refine_total_L + MATK_Mweapon + MATK_MweaponL + refineovermatk_min + refineovermatk_L_min - refineovermatk - refineovermatk_L) * (1+(weaponR_Level*0.1)))
        else:
            MATK_Mweapon_ALL_min = MATKF + ((matk_refine_total + matk_refine_total_L + MATK_Mweapon + MATK_MweaponL + refineovermatk_min + refineovermatk_L_min - refineovermatk - refineovermatk_L) * (1-(weaponR_Level*0.1)))
        
        MATK_Mweapon_ALL = MATKF + ((matk_refine_total + matk_refine_total_L + MATK_Mweapon + MATK_MweaponL) * (1+(weaponR_Level*0.1)))
        #print(f"武器MATK:{MATK_Mweapon_ALL}")
        #裝備MATK+魔力增幅+武器MATK
        armorMATK_MAGICPOWER_min = int(MATK_Mweapon_ALL_min * (1+(SKILL_HW_MAGICPOWER*0.05)) + MATK_armor)
        armorMATK_MAGICPOWER = int(MATK_Mweapon_ALL * (1+(SKILL_HW_MAGICPOWER*0.05)) + MATK_armor)
        self.MATK_ALL = armorMATK_MAGICPOWER
        #print(f"裝備MATK+魔力增幅:{armorMATK_MAGICPOWER}")
        
        
        #======================取得技能欄公式======================    
        # === 取得技能等級輸入並設為全域
        text = self.skill_LV_input.text()
        globals()["Sklv"] = int(text) if text.lstrip('-').isdigit() else 0
        
        # === 取得使用者從 UI 下拉選單選擇的技能名稱
        #selected_skill_name = self.skill_box.currentText()#上面已經做過了
        #武器次數依照武器類型判斷
        skill_hits = self.skill_hits_input.text()#攻擊次數
        
        skill_hits = (replace_gusklv_calls(skill_hits))#替換使用技能參數
        expr = (replace_custom_calls(skill_hits))#替換武器類型

        def eval_hits(expr: str) -> int:
            # 某些技能 / 載入切換瞬間可能沒有 hits；預設視為 1 段，
            # 避免 eval("") 直接丟 SyntaxError，讓整個 JSON 比對/還原流程中斷。
            expr = str(expr or "").strip()
            if not expr:
                return 1


            # 先把 Sklv 替換成目前技能等級
            try:
                sklv = int(globals().get("Sklv", 0))
            except (TypeError, ValueError):
                sklv = 0

            expr = re.sub(r"\bSklv\b", str(sklv), expr)

            # Sklv 已經轉成數字，所以後面仍然只允許數字與運算符
            if not re.fullmatch(r"[0-9+\-*/().\s%]+", expr):
                print(f"⚠️ 技能攻擊次數公式含不允許字元：{expr!r}，改用 1")
                return 1

            try:
                val = eval(expr, {"__builtins__": None}, {})  # 關掉 builtins
            except (SyntaxError, TypeError, ValueError, ZeroDivisionError) as exc:
                print(f"⚠️ 技能攻擊次數公式無法計算：{expr!r}，改用 1。原因：{exc}")
                return 1

            try:
                return int(val)  # 需要整數就轉 int（會截掉小數）
            except (TypeError, ValueError):
                return 1

       
        skill_hits = eval_hits(expr)#計算最終次數

        #print(f"技能攻擊次數: {skill_hits}")


        # [2] 根據種族選擇正確的公式，並同步 UI
        default_formula = str(skill_row["Calculation"]).strip()
        final_formula = default_formula
        globals()["SkillCode"] = str(skill_row["Code"]).strip()

        special_formula_ok = pd.notna(skill_row.get("Special_Calculation"))
        trigger_special = False
        trigger_skillbuff = False  # ✅ 新增：獨立記 skill_buff 是否命中

        # 先：種族判斷
        if special_formula_ok and pd.notna(skill_row.get("monster_race")):
            allowed_races = {r.strip() for r in str(skill_row["monster_race"]).split(",") if r.strip()}
            if str(target_race).strip() in allowed_races:
                trigger_special = True

        # 再：skill_buff 判斷
        if pd.notna(skill_row.get("skill_buff")):
            buff_ids = []
            for x in str(skill_row["skill_buff"]).split(","):
                x = x.strip()
                if x.isdigit():
                    buff_ids.append(int(x))

            if any(Use_skill_levels.get(bid, False) for bid in buff_ids):
                trigger_skillbuff = True
                # ✅ 原本特殊公式觸發規則照留：只有在 Special_Calculation 有資料時才會影響 trigger_special
                if special_formula_ok and (not trigger_special):
                    trigger_special = True   

        # 套用特殊公式
        if trigger_special and special_formula_ok:
            final_formula = str(skill_row["Special_Calculation"]).strip()

        # 爆擊傷害
        Critical_hit = float(replace_custom_calls(str(skill_row.get("Critical_hit")))) if pd.notna(skill_row.get("Critical_hit")) else 0.0

        # ✅ 新增：Special_Critical_hit 有資料 + skill_buff 命中 -> 取代 Critical_hit
        if trigger_skillbuff and pd.notna(skill_row.get("Special_Critical_hit")):
            Critical_hit = float(skill_row["Special_Critical_hit"])
        
        #天帝融合狀態
        if sg_mix == 0.5:
            Critical_hit = 0.5

        print(f"技能爆傷率：{Critical_hit}")


        # 同步更新 UI
        self.skill_formula_input.setText(final_formula)

        # [3] 最終使用使用者輸入
        user_input_formula = self.skill_formula_input.text().strip()
        if user_input_formula and user_input_formula != final_formula:
            formula_str = user_input_formula
        else:
            formula_str = final_formula

        def parse_hits(value, sklv):
            """
            解析 hits 或 combo_hits 欄位，支援負數與公式。
            範例： (Sklv/3)+4 會以整數除法處理為 (Sklv // 3) + 4
            """
            try:
                # 若為 int 或 float，直接轉
                if isinstance(value, (int, float)):
                    return int(value)

                # 去除空白後判斷是否為整數字串（包含負數）
                stripped = str(value).strip()
                if stripped.lstrip("-").isdigit():
                    return int(stripped)

                # 將 '/' 換成 '//' 確保整數除法
                safe_expr = stripped.replace("/", "//")

                # 建立 Symbol 並解析表達式
                Sklv = Symbol("Sklv")
                expr = sympify(safe_expr)
                result = expr.evalf(subs={Sklv: sklv}, chop=True)  # chop=True 可去除浮點誤差

                return int(result)
            except Exception as e:
                print(f"[⚠️ hits 解析錯誤] 原始值: {value}, 錯誤: {e}")
                return 1  # 預設安全值


        # === [4] 主段傷害計算（含多段與 bonus 加值設定）
        repeat_count = self.skill_hits_input.text()
        #武器次數依照武器類型判斷
        #repeat_count = int(replace_custom_calls(repeat_count))
        #print(f"repeat_count技能攻擊次數: {repeat_count}")
        bonus_add_raw = skill_row.get("bonus_add", "")
        if pd.isna(bonus_add_raw) or str(bonus_add_raw).strip() == "":
            bonus_add = 0
        else:
            bonus_add = str(bonus_add_raw).strip()

        bonus_step = float(skill_row["bonus_step"]) if pd.notna(skill_row.get("bonus_step")) else 0
        decay_hits = int(skill_row["decay_hits"]) if pd.notna(skill_row.get("decay_hits")) else 0 
        combo_element = int(skill_row["combo_elementg"]) if pd.notna(skill_row.get("combo_elementg")) else 0
        attack_type = str(skill_row.get("attack_type", "")).lower() if pd.notna(skill_row.get("attack_type")) else "physical"
        self.atktype = attack_type
        #技能遠傷判斷
        skill_Rangedamage = int(skill_row["Rangedamage"]) if pd.notna(skill_row.get("Rangedamage")) else 0 
        #技能遠傷判斷
        skill_delayed_Rangedamage = int(skill_row["Delayed_Rangedamage"]) if pd.notna(skill_row.get("Delayed_Rangedamage")) else 0 
        #技能砲彈ATK開關
        skill_cannon = int(skill_row["skill_cannon"]) if pd.notna(skill_row.get("skill_cannon")) else 0 
        #print(f"技能遠傷判斷: {skill_Rangedamage}")

        wpclass_skill_Rangedamage = skill_row.get("special_wprange", 0)

        # None / 空字串 / "nan" → 0
        if wpclass_skill_Rangedamage is None:
            wpclass_skill_Rangedamage = 0
        elif isinstance(wpclass_skill_Rangedamage, str):
            s = wpclass_skill_Rangedamage.strip()
            if s == "" or s.lower() == "nan":
                wpclass_skill_Rangedamage = 0
        else:
            # 數字型（含 numpy.float64）遇到 NaN → 0
            try:
                if math.isnan(float(wpclass_skill_Rangedamage)):
                    wpclass_skill_Rangedamage = 0
            except (TypeError, ValueError):
                pass

        #print(f"武器類型遠傷判斷代號: {wpclass_skill_Rangedamage}")

        allow = set()

        # 1) 單一數字：int / float（此時 NaN 已經被清成 0）
        if isinstance(wpclass_skill_Rangedamage, (int, float)):
            n = int(float(wpclass_skill_Rangedamage))
            if n != 0:
                allow.add(n)
        else:
            # 2) 多個數字字串： "1,5,6" / "8.0"
            for part in str(wpclass_skill_Rangedamage).split(","):
                part = part.strip()
                if not part:
                    continue
                try:
                    f = float(part)
                except ValueError:
                    continue
                if math.isnan(f):
                    continue
                if f.is_integer():
                    n = int(f)
                    if n != 0:
                        allow.add(n)


        # 最終判斷
        if weapon_class != 0 and weapon_class in allow:
            skill_Rangedamage = 1


        
        #print(f"攻擊模式：{attack_type}")
        

        
        # === CORE DEDUP PHASE 11: CORE-ONLY STAGE17 DAMAGE SEGMENTS ===
        # Core is now the only source for Stage17 damage/formula segment values.
        # Desktop keeps the existing legacy presenter below so text order/spacing stays unchanged.
        core_snapshot = self.refresh_core_stage17_snapshot()
        if core_snapshot is None:
            if render_output:
                self.skill_formula_result_input.setText("0%")
                error_text = self.last_core_damage_error or "Core Stage17 計算失敗"
                self.custom_calc_box.setPlainText(f"錯誤：{error_text}")
                viewer = getattr(self, "damage_visualizer", None)
                if viewer is not None:
                    viewer.clear_calculation(error_text)
            return

        core_payload = core_snapshot.to_dict() if hasattr(core_snapshot, "to_dict") else dict(core_snapshot or {})
        results = [
            dict(item)
            for item in (core_payload.get("segments", []) or [])
            if isinstance(item, dict)
        ]
        raw_core_segments = [
            dict(item)
            for item in (core_payload.get("raw_segments", []) or [])
            if isinstance(item, dict)
        ]
        if not raw_core_segments:
            raw_core_segments = list(results)

        # Keep the original bottom formula section contract. raw_segments preserves
        # repeated/negative-hit formula rows even when display segments are normalized.
        bottom_result = []
        label_counts = {}
        for item in raw_core_segments:
            label_key = str(item.get("label", "main") or "main")
            label_counts[label_key] = label_counts.get(label_key, 0) + 1
        for item in raw_core_segments:
            label_key = str(item.get("label", "main") or "main")
            total_rounds = max(1, int(label_counts.get(label_key, 1) or 1))
            try:
                round_no = int(item.get("round", 1) or 1)
            except (TypeError, ValueError):
                round_no = 1
            formula_show = item.get("formula_expanded") or item.get("formula") or ""
            bottom_result.append(
                f"{pad_label('技能公式:')}[{round_no}/{total_rounds}] {formula_show}"
            )

        # Damage_view historically used the final legacy step list. Rebuild that list
        # from the final Core raw segment instead of recalculating damage in Desktop.
        self.steps = []
        step_source = raw_core_segments[-1] if raw_core_segments else (results[-1] if results else {})
        for step in (step_source.get("steps", []) or []):
            if not isinstance(step, dict):
                continue
            name = str(step.get("name", "") or "")
            value = step.get("value", 0)
            mode = step.get("mode")
            try:
                if mode == 1.4:
                    value = 40 + float(value)
            except (TypeError, ValueError):
                pass
            self.steps.append([name, value])

        core_monster = dict(core_payload.get("monster", {}) or {})
        try:
            self.steps.append(["綠光減傷%", float(core_monster.get("damage_multiplier_percent", 100) or 100)])
        except (TypeError, ValueError):
            pass
        try:
            betel_reduction = float(core_monster.get("betelgeuse_reduction_percent", 0) or 0)
            self.steps.append(["星座塔減傷%", 100 - betel_reduction])
        except (TypeError, ValueError):
            pass

        if results:
            if render_output:
                self.skill_formula_result_input.setText(f"{results[0]['skill_result']} %")
        else:
            if render_output:
                self.skill_formula_result_input.setText("0%")
                self.custom_calc_box.setPlainText("錯誤：無選擇職業、無技能公式、公式錯誤計算結果為0！")


         
        #=========================魔法各增傷計算顯示區=======================
        #print(f"前MATK: {MATKF} 後MATK:{MATKC} 武器MATK:{MATK_Mweapon} S.MATK:{total_SMATK}")  
        #print(f"打擊次數：{len(results)}")        
        result.append(f"{pad_label('使用技能:')}{selected_skill_name}")
        if not results:
            result.append("❌ 無法計算技能傷害，請檢查公式與變數")
            if render_output:
                self._project_image_damage_lines = list(result)
            return

        # 預備總傷害合計
        all_total_damage_min = 0
        all_total_damage = 0

        if attack_type == "shield":            
            result.append(f"")
            result.append(f"{pad_label('護盾可抵擋傷害:')}{results[0]['skill_result']:,}")
            result.append(f"")
        else:
            # 判斷是否存在 combo 均分段（技能 times > 1 且每段是均分）
            combo_split_results = [r for r in results[1:] if r["times"] > 1 and r["damage_by_hit"] * r["times"] == r["total_damage"]]
            # === 情境：主技能 + combo 均分段 ===
            if len(results) > 1 and combo_split_results:
                # 顯示主技能段
                r = results[0]
                main_element_name = element_map.get(r["user_attack_element"], f"未知({r['user_attack_element']})")
                result.append(f"【{main_element_name}】==================主技能總傷害===========================")
                if Critical_hit > 0:#吃爆擊顯示最大值
                    result.append(f"單次傷害:     {r['damage_by_hit']:,}")
                    result.append(f"打擊次數:     {r['times']} 次")
                    result.append(f"主技能總傷害: {r['total_damage']:,}")
                else:
                    result.append(f"單次傷害:     {r['damage_by_hit_min']:,} ~ {r['damage_by_hit']:,}")
                    result.append(f"打擊次數:     {r['times']} 次")
                    result.append(f"主技能總傷害: {r['total_damage_min']:,} ~ {r['total_damage']:,}")
                all_total_damage_min += r['total_damage_min']
                all_total_damage += r['total_damage']

                # 顯示 combo 均分段（只取第一段為代表）
                r = combo_split_results[0]
                combo_main_element_name = element_map.get(r["user_attack_element"], f"未知({r['user_attack_element']})")
                combo_total_min = r["damage_by_hit_min"] * r["times"]
                combo_total = r["damage_by_hit"] * r["times"]
                result.append(f"【{combo_main_element_name}】===============COMBO 技能（均分）========================")
                if Critical_hit > 0:#吃爆擊顯示最大值
                    result.append(f"單次傷害(COMBO): {r['damage_by_hit']:,}")
                    result.append(f"打擊次數(COMBO): {r['times']} 次")
                    result.append(f"總傷害(COMBO):   {combo_total:,}")
                else:
                    result.append(f"單次傷害(COMBO): {r['damage_by_hit_min']:,} ~ {r['damage_by_hit']:,}")
                    result.append(f"打擊次數(COMBO): {r['times']} 次")
                    result.append(f"總傷害(COMBO):   {combo_total_min:,} ~ {combo_total:,}")
                all_total_damage_min += combo_total_min
                all_total_damage += combo_total

                # 顯示合計
                result.append(f" ")
                #result.append(f"============================總傷害合計=============================")
                if Critical_hit > 0:#吃爆擊顯示最大值
                    result.append(f"總傷害:  {all_total_damage:,}")
                else:
                    result.append(f"總傷害:  {all_total_damage_min:,} ~ {all_total_damage:,}")

            # === 正常多段技能（非均分）===
            elif len(results) > 1:
                result.append(f"【{element_map.get(User_attack_element, User_attack_element)}】===========以下總傷害數值（共 {len(results)} 次）====================")
                for idx, r in enumerate(results, start=1):
                    if Critical_hit > 0:#吃爆擊顯示最大值
                        result.append(f"第 {idx}/{len(results)} 次傷害: {r['total_damage']:,}")
                    else:
                        result.append(f"第 {idx}/{len(results)} 次傷害: {r['total_damage_min']:,} ~ {r['total_damage']:,}")
                    all_total_damage_min += r['total_damage_min']
                    all_total_damage += r['total_damage']
                    # result.append(f"------------------------------------------------------------------")
                if Critical_hit > 0:#吃爆擊顯示最大值
                    result.append(f"總傷害:  {all_total_damage:,}")
                else:
                    result.append(f"總傷害:  {all_total_damage_min:,} ~ {all_total_damage:,}")

            # === 單段技能 ===
            else:
                r = results[0]
                result.append(f"【{element_map.get(User_attack_element, User_attack_element)}】=================以下總傷害數值===========================")
                if Critical_hit > 0:#吃爆擊顯示最大值
                    result.append(f"單次傷害: {r['damage_by_hit']:,}")
                    result.append(f"打擊次數: {r['times']} 次")
                    result.append(f"總傷害:   {r['total_damage']:,}")
                else:
                    result.append(f"單次傷害: {r['damage_by_hit_min']:,} ~ {r['damage_by_hit']:,}")
                    result.append(f"打擊次數: {r['times']} 次")
                    result.append(f"總傷害:   {r['total_damage_min']:,} ~ {r['total_damage']:,}")

            # ✅ 加上 decay_hits 顯示處理
            decay_hits = int(skill_row["decay_hits"]) if pd.notna(skill_row.get("decay_hits")) else 0
            #print(f"遞增/減次數：{decay_hits}")
            if decay_hits > 1:
                avg_damage = int(all_total_damage / decay_hits)
                result.append(f"遞增/減段數: {decay_hits} 段")
                result.append(f"平均每段傷害: {avg_damage:,}")
                #result.append(f"總傷害:   {avg_damage * decay_hits:,}")

            if attack_type == "magic":
                self.def_label.setVisible(False)
                self.def_input.setVisible(False)
                self.defc_label.setVisible(False)
                self.defc_input.setVisible(False)
                self.res_label.setVisible(False)
                self.res_input.setVisible(False)
                self.mdef_label.setVisible(True)
                self.mdef_input.setVisible(True)
                self.mdefc_label.setVisible(True)
                self.mdefc_input.setVisible(True)
                self.mres_label.setVisible(True)
                self.mres_input.setVisible(True)
                result.append(f"=========================以下各增傷數值===========================")
                result.append(f"{pad_label('前MATK:')}{MATKF:,}")
                result.append(f"{pad_label('後MATK:')}{MATKC - refineovermatk - refineovermatk_L:,}")
                result.append(f"{pad_label('武器MATK:')}{MATK_Mweapon:,}")
                result.append(f"{pad_label('裝備MATK+魔力:')}{armorMATK_MAGICPOWER}")
                result.append(f"{pad_label('MATK%:')}{round(MATK_percent)}%")
                result.append(f"{pad_label('魔法體型:')}{round(get_effect_multiplier('MD_size', target_size))}%")
                result.append(f"{pad_label('魔法屬性敵人:')}{round(get_effect_multiplier('MD_element', target_element) + get_effect_multiplier('MD_element', 10))}%")
                result.append(f"{pad_label('屬性耐受性:')}{round((skill_wanzih4_buff + skill_poison_weak_buff + magic_poison_buff)*100)}%")
                result.append(f"{pad_label('屬性魔法:')}{round(get_effect_multiplier('MD_Damage', User_attack_element) + get_effect_multiplier('MD_Damage', 10))}%")
                result.append(f"{pad_label('魔法種族:')}{round(get_effect_multiplier('MD_Race', target_race) + get_effect_multiplier('MD_Race', 9999))}%")
                result.append(f"{pad_label('魔法階級:')}{round(get_effect_multiplier('MD_class', target_class))}%")
                result.append(f"{pad_label('魔物增傷:')}{round(target_monsterMDamage)}%")
                result.append(f"{pad_label('S.MATK:')}{round(total_SMATK)}")
                result.append(f"{pad_label('技能倍率:')}{results[0]['skill_result']}%")
                result.append(f"{pad_label('屬性倍率:')}{get_damage_multiplier(User_attack_element, target_element, target_element_lv)}%")
                result.append(f"{pad_label('後MDEF:')}{target_mdef}")
                result.append(f"{pad_label('無視魔法階級防禦:')}{round(get_effect_multiplier('MD_class_def', target_class))}%")
                result.append(f"{pad_label('無視魔法種族防禦:')}{round(get_effect_multiplier('MD_Race_def', target_race) + get_effect_multiplier('MD_Race_def', 9999))}%")
                result.append(f"{pad_label('魔法破防後傷害:')}{Mdamage_nomdef * 100:.2f}%")
                result.append(f"{pad_label('前MDEF:')}{target_mdefc}")
                result.append(f"{pad_label('MRES:')}{target_mres}")
                result.append(f"{pad_label('無視魔法抗性%:')}{mres_reduction}%")
                result.append(f"{pad_label('魔法破抗性後傷害:')}{Mdamage_nomres * 100:.2f}%")

            elif attack_type == "physical":
                self.def_label.setVisible(True)
                self.def_input.setVisible(True)
                self.defc_label.setVisible(True)
                self.defc_input.setVisible(True)
                self.res_label.setVisible(True)
                self.res_input.setVisible(True)
                self.mdef_label.setVisible(False)
                self.mdef_input.setVisible(False)
                self.mdefc_label.setVisible(False)
                self.mdefc_input.setVisible(False)
                self.mres_label.setVisible(False)
                self.mres_input.setVisible(False)
                result.append(f"=========================以下各增傷數值===========================")
                if weapon_class in (11,13,14,17,18,19,20,21):#DEX系
                    result.append(f"{pad_label('前ATK (DEX系):')}{FATK:,}")
                    result.append(f"{pad_label('後ATK (DEX系):')}{AKTC + KamuiATK + atk_refine_total_L + ATK_MweaponL:,}")
                else:#STR系
                    result.append(f"{pad_label('前ATK(STR系):')}{NATK:,}")
                    result.append(f"{pad_label('後ATK(STR系):')}{AKTC + KamuiATK + atk_refine_total_L + ATK_MweaponL - refineoveratk:,}")
                result.append(f"{pad_label('武器ATK:')}{ATK_Mweapon:,}")
                result.append(f"{pad_label('修煉ATK:')}{WeaponMasteryATK:,}")
                result.append(f"{pad_label('物理ATK%:')}{round(ATK_percent)}%")
                result.append(f"{pad_label('物理體型:')}{round(get_effect_multiplier('D_size', target_size))}%")
                result.append(f"{pad_label('物理種族:')}{round(get_effect_multiplier('D_Race', target_race) + get_effect_multiplier('D_Race', 9999))}%")
                result.append(f"{pad_label('物理階級:')}{round(get_effect_multiplier('D_class', target_class))}%")
                result.append(f"{pad_label('魔物增傷:')}{round(target_monsterDamage)}%")
                result.append(f"{pad_label('P.ATK:')}{round(total_PATK)}")
                result.append(f"{pad_label('物理屬性敵人:')}{round(get_effect_multiplier('D_element', target_element) + get_effect_multiplier('D_element', 10))}%")
                result.append(f"{pad_label('物理命中:')}{round(Damage_HIT)}%")
                result.append(f"{pad_label('爆傷:')}{round(Damage_CRI)}%")
                effective_cri = next(
                    (row["value"] for row in core_payload["breakdown"]["rows"] if row.get("key") == "cri"),
                    0,
                )
                result.append(f"{pad_label('CRI:')}{effective_cri}")

                if skill_Rangedamage == 1:#遠傷判斷
                    if weapon_class == 11:
                        result.append(f"{pad_label('遠傷:')}{round(RangeAttackDamage + BowAtk)}%")
                    else:
                        result.append(f"{pad_label('遠傷:')}{round(RangeAttackDamage)}%")
                
                else:
                    result.append(f"{pad_label('近傷:')}{round(MeleeAttackDamage)}%")

                result.append(f"{pad_label('CRATE:')}{round(total_CRATE)}")
                result.append(f"{pad_label('技能倍率:')}{results[0]['skill_result']}%")
                result.append(f"{pad_label('屬性倍率:')}{get_damage_multiplier(User_attack_element, target_element, target_element_lv)}%")
                result.append(f"{pad_label('武器體型修正:')}{Weaponpunish*100}%")
                result.append(f"{pad_label('後DEF:')}{target_def}")
                result.append(f"{pad_label('無視階級防禦:')}{round(get_effect_multiplier('D_class_def', target_class))}%")
                result.append(f"{pad_label('無視種族防禦:')}{round(get_effect_multiplier('D_Race_def', target_race) + get_effect_multiplier('D_Race_def', 9999))}%")
                result.append(f"{pad_label('物理破防後傷害:')}{damage_nodef * 100:.2f}%")
                result.append(f"{pad_label('前DEF:')}{target_defc}")
                result.append(f"{pad_label('RES:')}{target_res}")
                result.append(f"{pad_label('無視物理抗性%:')}{res_reduction}%")
                result.append(f"{pad_label('物理破抗性後傷害:')}{damage_nores * 100:.2f}%")

            elif attack_type == "d_b":
                self.def_label.setVisible(True)
                self.def_input.setVisible(True)
                self.defc_label.setVisible(True)
                self.defc_input.setVisible(True)
                self.res_label.setVisible(True)
                self.res_input.setVisible(True)
                self.mdef_label.setVisible(False)
                self.mdef_input.setVisible(False)
                self.mdefc_label.setVisible(False)
                self.mdefc_input.setVisible(False)
                self.mres_label.setVisible(False)
                self.mres_input.setVisible(False)
                result.append(f"=========================以下各增傷數值===========================")

                if weapon_class == 11:
                    result.append(f"{pad_label('遠傷:')}{round(RangeAttackDamage + BowAtk)}%")
                else:
                    result.append(f"{pad_label('遠傷:')}{round(RangeAttackDamage)}%")
                #屬性耐性 龍之氣息 預設屬性火，可使用盧恩石轉屬，轉屬後一樣看火屬耐性(屬性*火耐性)
                #屬性耐性 龍之氣息-水 預設屬性水，可使用盧恩石轉屬，轉屬後一樣看水屬耐性(屬性*水耐性)
                result.append(f"{pad_label('技能倍率:')}{results[0]['skill_result']}%")
                result.append(f"{pad_label('屬性倍率:')}{get_damage_multiplier(User_attack_element, target_element, target_element_lv)}%")

            else:
                raise ValueError(f"未知的攻擊類型: {attack_type}")
            
                        
            result.append(f"{pad_label('技能增傷(裝備段):')}{round(Use_Skills)}%")
            result.append(f"{pad_label('技能增傷(技能段):')}{round(passive_skill_buff)}%")
            result.append(f"==================================================================")
            result.append(f"{pad_label('技能等級:')}{Sklv}")
            #result.append(f"{pad_label('技能公式:')}{results[0]['formula']}")
        
            if len(results) > 1 and combo_split_results:
                self.steps.append(["打擊虛數", (1/r["times"])*100])
                self.steps.append(["總傷害", r["times"]*100])
            elif len(results) > 1:
                #self.steps.append(("總傷害", r["times"]))
                pass
            else:
                self.steps.append(["打擊虛數", (1/r["times"])*100])
                self.steps.append(["總傷害", r["times"]*100])

        self._project_image_damage_lines = list(result)
        result.extend(bottom_result)#顯示前面儲存的公式
        if render_output:
            # 連續比較時先在記憶體產生比較結果，最後只更新 custom_calc_box 一次。
            final_output = result
            if self.auto_compare_checkbox.isChecked():
                compared_output = self.compare_with_base(
                    current_lines=result,
                    render=False,
                )
                if compared_output is not None:
                    final_output = compared_output

            self.custom_calc_box.setHtml(
                self.generate_highlighted_html(final_output)
            )

        # 減傷顯示：Qt 只負責取得防具精煉輸入，角色防禦/減傷公式集中到 Core。
        if Subweapon_class == 0:
            armor_result = self.get_total_armor_bonus(
                global_armor_level_map,
                exclude_slots={4,110,30,31,32,33,34,35,41,42,43,44,100,101,102},
            )
        else:
            armor_result = self.get_total_armor_bonus(
                global_armor_level_map,
                exclude_slots={4,3,110,30,31,32,33,34,35,41,42,43,44,100,101,102},
            )

        body_profile = core_calculate_character_defense_profile(
            effect_dict=effect_dict,
            base_level=base_lv,
            total_agi=total_AGI,
            total_vit=total_VIT,
            total_dex=total_DEX,
            total_int=total_INT,
            total_sta=total_STA,
            total_wis=total_WIS,
            armor_def=armor_result["DEF"],
            armor_res=armor_result["RES"],
            target_size=target_size,
            target_element=target_element,
            target_race=target_race,
            target_class=target_class,
            monster_attack_element=monster_attack_element,
        )
        self.last_core_character_defense = body_profile
        body_size_phys = body_profile["body_size_phys"]
        body_size_phys_m = body_profile["body_size_magic"]
        body_element_phys = body_profile["body_element_phys"]
        body_element_phys_m = body_profile["body_element_magic"]
        body_race_phys = body_profile["body_race_phys"]
        body_class_phys = body_profile["body_class_phys"]
        body_class_phys_m = body_profile["body_class_magic"]
        body_attr_resist = body_profile["body_attr_resist"]
        body_melee_phys = body_profile["body_melee_phys"]
        body_range_phys = body_profile["body_range_phys"]
        body_DEF = body_profile["body_def"]
        body_MDEF = body_profile["body_mdef"]
        body_RES = body_profile["body_res"]
        body_MRES = body_profile["body_mres"]
        f_def = body_profile["front_def"]
        c_def = body_profile["after_def"]
        f_mdef = body_profile["front_mdef"]
        stat_res = body_profile["stat_res"]
        stat_mres = body_profile["stat_mres"]
        total_res = body_profile["total_res"]
        total_mres = body_profile["total_mres"]
        c_atktotal = body_profile["back_physical_multiplier"]
        fc_melee_akttotal = body_profile["full_melee_multiplier"]
        fc_range_akttotal = body_profile["full_range_multiplier"]
        fc_magic_akttotal = body_profile["full_magic_multiplier"]

        body_results = []
        # body_results.append(f"===========================減傷顯示===========================")
        # body_results.append(f"{pad_label('體型:')}{size_map.get(target_size, target_size)}")
        # body_results.append(f"{pad_label('屬性:')}{element_map.get(target_element, target_element)} Lv{target_element_lv}")
        # body_results.append(f"{pad_label('種族:')}{race_map.get(target_race, target_race)}")
        # body_results.append(f"{pad_label('階級:')}{class_map.get(target_class, target_class)}")
        # body_results.append(f"==================================================================")
        body_results.append(f"===========================怪物能力===========================")
        body_results.append(f"{pad_label('ATK:')}{self.monster_f_atk} + {self.monster_c_atk}")
        body_results.append(f"{pad_label('MATK:')}{self.monster_f_matk} + {self.monster_c_matk}")
        body_results.append(f"{pad_label('LUK:')}{self.monster_LUK} (CRI-{self.monster_LUK * 0.2})")
        # body_results.append(f"===========================計算===========================")
        # excelmfatk = (int(self.monster_f_atk) * (fc_melee_akttotal))
        # excelrfatk = (int(self.monster_f_atk) * (fc_range_akttotal))
        # excelcatk = (int(self.monster_c_atk) * (c_atktotal))
        # body_results.append(f"前ATK(近) = {self.monster_f_atk} * {fc_melee_akttotal*100:.0f} = {excelmfatk:.0f}")
        # body_results.append(f"前ATK(遠) = {self.monster_f_atk} * {fc_range_akttotal*100:.0f} = {excelrfatk:.0f}")
        # body_results.append(f"後ATK     = {self.monster_c_atk} * {c_atktotal*100:.0f} = {excelcatk:.0f}")
        body_results.append(f"===========================角色防禦===========================")
        body_results.append(f"{pad_label('DEF:')}{f_def} + {c_def}")
        body_results.append(f"{pad_label('MDEF:')}{f_mdef} + {body_MDEF}")
        body_results.append(f"{pad_label('RES:')}{total_res}")
        body_results.append(f"{pad_label('MRES:')}{total_mres}")
        body_results.append(f"=========================後段物理減傷=========================")
        body_results.append(f"{pad_label('受到體型物理傷害:')}{body_size_phys:.0f}%")
        body_results.append(f"{pad_label('受到屬性對象物理傷害:')}{body_element_phys:.0f}%")
        body_results.append(f"{pad_label('受到階級物理傷害:')}{body_class_phys:.0f}%")
        body_results.append(f"{pad_label('屬性物理攻擊傷害抗性:')}{body_attr_resist:.0f}%")
        body_results.append(f"總計：")
        body_results.append(f"{pad_label('　後段物理減免後傷害:')}{c_atktotal*100:.0f}% (數字越少傷害越低。)")
        body_results.append(f"=========================全段物理減傷=========================")
        body_results.append(f"{pad_label('受到種族物理傷害:')}{body_race_phys:.0f}%")
        body_results.append(f"{pad_label('受到近距離物理傷害:')}{body_melee_phys:.0f}%")
        body_results.append(f"{pad_label('受到遠距離物理傷害:')}{body_range_phys:.0f}%")        
        body_results.append(f"{pad_label('RES計算倍率:')}{body_profile['res_multiplier']*100:.2f}%")
        body_results.append(f"{pad_label('DEF計算倍率:')}{body_profile['def_multiplier']*100:.2f}%")
        body_results.append(f"總計：")
        body_results.append(f"{pad_label('　全段(近)減免後傷害:')}{fc_melee_akttotal*100:.0f}% (數字越少傷害越低。)")
        body_results.append(f"{pad_label('　全段(遠)減免後傷害:')}{fc_range_akttotal*100:.0f}% (數字越少傷害越低。)")
        body_results.append(f"=========================全段魔法減傷=========================")        
        body_results.append(f"{pad_label('受到種族魔法傷害:')}{body_race_phys:.0f}%")
        body_results.append(f"{pad_label('受到體型魔法傷害:')}{body_size_phys_m:.0f}%")
        body_results.append(f"{pad_label('受到屬性對象魔法傷害:')}{body_element_phys_m:.0f}%")
        body_results.append(f"{pad_label('受到階級魔法傷害:')}{body_class_phys_m:.0f}%")
        body_results.append(f"{pad_label('屬性魔法攻擊傷害抗性:')}{body_attr_resist:.0f}%")
        body_results.append(f"{pad_label('MRES計算倍率:')}{body_profile['mres_multiplier']*100:.2f}%")
        body_results.append(f"{pad_label('MDEF計算倍率:')}{body_profile['mdef_multiplier']*100:.2f}%")    
        body_results.append(f"總計：")    
        body_results.append(f"{pad_label('　魔法減免後傷害:')}{fc_magic_akttotal*100:.0f}% (數字越少傷害越低。)")


        if render_output:
            self.body_custom_calc_box.setHtml(
                self.generate_highlighted_html(body_results)
            )

        # Phase 11: Stage17 damage is Core-only; Desktop still owns text presentation.
        if render_output:
            self.last_core_damage_parity = {
                "ok": True,
                "mode": "core-only",
                "mismatches": [],
                "core_count": len(results),
                "core_total_damage_min": core_payload.get("total_damage_min", 0),
                "core_total_damage": core_payload.get("total_damage", 0),
            }
            self.stage17_core_parity_ok = True
            # Compatibility flag: Core owns values, not Desktop text rendering.
            self.stage17_core_render_active = False
            self.last_core_damage_error = None
            # 同步給中間的傷害動畫；詠唱/共延/冷卻/ASPD 都讀取
            # 本次 update_skill_delay_labels 更新完成的 cast_bar 結果。
            viewer = getattr(self, "damage_visualizer", None)
            if viewer is not None:
                try:
                    viewer.set_calculation(core_snapshot, self.cast_bar, selected_skill_name, skill_level=skill_lv)
                except Exception as exc:
                    print(f"[RO 傷害視覺化] 更新失敗：{exc}")

    def _set_combo_data_blocked(self, combo, data):
        idx = combo.findData(data)
        if idx < 0:
            return
        old_state = combo.blockSignals(True)
        try:
            combo.setCurrentIndex(idx)
        finally:
            combo.blockSignals(old_state)

    def _set_line_text_blocked(self, line_edit, text):
        old_state = line_edit.blockSignals(True)
        try:
            line_edit.setText(str(text))
        finally:
            line_edit.blockSignals(old_state)

    def _sync_target_fields(self, source_prefix: str, target_prefix: str):
        if getattr(self, "_syncing_target_fields", False):
            return

        combo_pairs = [
            (f"{source_prefix}size_box", f"{target_prefix}size_box"),
            (f"{source_prefix}element_box", f"{target_prefix}element_box"),
            (f"{source_prefix}race_box", f"{target_prefix}race_box"),
            (f"{source_prefix}class_box", f"{target_prefix}class_box"),
        ]
        line_pairs = [
            (f"{source_prefix}element_lv_input", f"{target_prefix}element_lv_input"),
        ]

        names = [name for pair in combo_pairs + line_pairs for name in pair]
        if not all(hasattr(self, name) for name in names):
            return

        self._syncing_target_fields = True
        try:
            for src_name, dst_name in combo_pairs:
                self._set_combo_data_blocked(getattr(self, dst_name), getattr(self, src_name).currentData())
            for src_name, dst_name in line_pairs:
                self._set_line_text_blocked(getattr(self, dst_name), getattr(self, src_name).text())
        finally:
            self._syncing_target_fields = False

    def _sync_damage_to_body_target_fields(self):
        self._sync_target_fields("", "body_")

    def _sync_body_to_damage_target_fields(self):
        self._sync_target_fields("body_", "")

    def _on_damage_target_fields_changed(self):
        self._sync_damage_to_body_target_fields()
        setattr(self, "_last_calc_state", None)
        self.trigger_total_effect_update()

    def _on_body_target_fields_changed(self):
        self._sync_body_to_damage_target_fields()
        setattr(self, "_last_calc_state", None)
        self.trigger_total_effect_update()


    def _config_path(self):
        return get_config_path()

    def load_config(self):
        self.update_mode = "online_only"
        self.api_key = ""
        self.ui_scale_factor = DEFAULT_UI_SCALE_FACTOR
        self.ui_font_point_size = DEFAULT_APP_FONT_POINT_SIZE
        self.ui_theme = UI_THEME_AUTO
        self.ui_skin = UI_SKIN_FLUENT
        self.cast_bar_display_mode = "bar"
        self.load_kro_equipment_data = False

        cfg = load_config_data()
        self.update_mode = cfg.get("update_mode", self.update_mode)
        self.api_key = cfg.get("api_key", self.api_key)
        self.ui_scale_factor = normalize_ui_scale_factor(
            cfg.get("ui_scale_factor", self.ui_scale_factor)
        )
        self.ui_font_point_size = normalize_app_font_point_size(
            cfg.get("ui_font_point_size", self.ui_font_point_size)
        )
        self.ui_theme = normalize_ui_theme(cfg.get("ui_theme", self.ui_theme))
        self.ui_skin = normalize_ui_skin(cfg.get("ui_skin", self.ui_skin))
        mode = cfg.get("cast_bar_display_mode", "bar")
        self.cast_bar_display_mode = mode if mode in ("bar", "text") else "bar"
        self.workspace_splitter_sizes = cfg.get("workspace_splitter_sizes", [330, 577, 715])
        self.workspace_tab_layout = cfg.get("workspace_tab_layout", {})
        self.workspace_tab_focus = cfg.get("workspace_tab_focus", {})

        kro_setting = cfg.get(
            "load_kro_equipment_data", self.load_kro_equipment_data
        )
        if isinstance(kro_setting, str):
            self.load_kro_equipment_data = kro_setting.strip().lower() in (
                "1", "true", "yes", "on"
            )
        else:
            self.load_kro_equipment_data = bool(kro_setting)

    def save_config(self):
        # 保留其它功能或未來版本寫入的設定欄位。
        cfg = load_config_data()
        cfg.update({
            "update_mode": getattr(self, "update_mode", "online_only"),
            "api_key": getattr(self, "api_key", ""),
            "ui_scale_factor": normalize_ui_scale_factor(
                getattr(self, "ui_scale_factor", DEFAULT_UI_SCALE_FACTOR)
            ),
            "ui_font_point_size": normalize_app_font_point_size(
                getattr(self, "ui_font_point_size", DEFAULT_APP_FONT_POINT_SIZE)
            ),
            "ui_theme": normalize_ui_theme(getattr(self, "ui_theme", UI_THEME_AUTO)),
            "ui_skin": normalize_ui_skin(getattr(self, "ui_skin", UI_SKIN_FLUENT)),
            "cast_bar_display_mode": (
                "text" if getattr(self, "cast_bar_display_mode", "bar") == "text" else "bar"
            ),
            "load_kro_equipment_data": bool(
                getattr(self, "load_kro_equipment_data", False)
            ),
        })
        sizes = self._current_workspace_sizes()
        if sizes:
            cfg["workspace_splitter_sizes"] = sizes
        tab_layout = self._current_workspace_tab_layout()
        if tab_layout:
            cfg["workspace_tab_layout"] = tab_layout
        tab_focus = self._current_workspace_tab_focus()
        if tab_focus:
            cfg["workspace_tab_focus"] = tab_focus
        try:
            with open(self._config_path(), "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"儲存設定失敗：{e}")


    def _update_cast_info_visibility(self):
        """素質無詠固定顯示；其餘三項文字與四軌長條互斥。"""
        if not hasattr(self, "cast_status_text") or not hasattr(self, "cast_bar"):
            return
        use_text = self.cast_bar_display_mode == "text"
        self.cast_status_text.setVisible(use_text)
        self.cast_bar.setVisible(not use_text and bool(self.cast_bar._visible_rows()))

    def _on_cast_bar_mode_changed(self, mode):
        """點按長條／文字按鈕，不改變計時與技能計算。"""
        if mode not in ("bar", "text"):
            return
        self.cast_bar_display_mode = mode
        self.cast_bar_mode_bar_button.setChecked(mode == "bar")
        self.cast_bar_mode_text_button.setChecked(mode == "text")
        self._update_cast_info_visibility()
        self.save_config()

    def _current_workspace_sizes(self):
        splitter = getattr(self, "workspace_splitter", None)
        if splitter is None:
            return None
        sizes = splitter.sizes()
        return sizes if len(sizes) == 3 and all(x > 0 for x in sizes) else None

    def _current_workspace_tab_layout(self):
        columns = getattr(self, "_workspace_tab_columns", None)
        if not columns:
            return None
        layout = {}
        for name, tabs in columns.items():
            layout[name] = [
                str(tabs.widget(index).property("workspaceTabId"))
                for index in range(tabs.count())
                if tabs.widget(index).property("workspaceTabId")
            ]
        return layout

    def _current_workspace_tab_focus(self):
        """以穩定分頁 ID 記錄三欄目前顯示的頁面，不依賴可變索引。"""
        columns = getattr(self, "_workspace_tab_columns", None)
        if not columns:
            return None
        focus = {}
        for name, tabs in columns.items():
            page = tabs.currentWidget()
            tab_id = page.property("workspaceTabId") if page is not None else None
            if tab_id:
                focus[name] = str(tab_id)
        return focus

    def _restore_workspace_tab_focus(self):
        saved = getattr(self, "workspace_tab_focus", {})
        if not isinstance(saved, dict):
            return
        restored = set()
        for column in ("left", "center", "right"):
            tab_id = saved.get(column)
            if not isinstance(tab_id, str) or not tab_id or tab_id in restored:
                continue
            tabs, index, _page = self._find_workspace_tab(tab_id)
            if tabs is not None and index >= 0:
                tabs.setCurrentIndex(index)
                restored.add(tab_id)

    def _find_workspace_tab(self, tab_id):
        for tabs in getattr(self, "_workspace_tab_columns", {}).values():
            for index in range(tabs.count()):
                page = tabs.widget(index)
                if str(page.property("workspaceTabId") or "") == str(tab_id):
                    return tabs, index, page
        return None, -1, None

    def _workspace_tabs_for_page(self, page):
        for tabs in getattr(self, "_workspace_tab_columns", {}).values():
            index = tabs.indexOf(page)
            if index >= 0:
                return tabs, index
        return None, -1

    def _activate_workspace_page(self, page):
        tabs, index = self._workspace_tabs_for_page(page)
        if tabs is None:
            return False
        tabs.setCurrentIndex(index)
        return True

    def _move_workspace_tab_by_id(self, tab_id, target_tabs, target_index):
        source_tabs, source_index, page = self._find_workspace_tab(tab_id)
        if source_tabs is None or target_tabs is None or page is None:
            return False
        target_index = max(0, min(int(target_index), target_tabs.count()))
        if source_tabs is target_tabs and target_index > source_index:
            target_index -= 1
        if source_tabs is target_tabs and target_index == source_index:
            source_tabs.setCurrentIndex(source_index)
            return True

        text = source_tabs.tabText(source_index)
        icon = source_tabs.tabIcon(source_index)
        tooltip = source_tabs.tabToolTip(source_index)
        whats_this = source_tabs.tabWhatsThis(source_index)
        enabled = source_tabs.isTabEnabled(source_index)
        data = source_tabs.tabBar().tabData(source_index)
        source_tabs.removeTab(source_index)
        new_index = target_tabs.insertTab(target_index, page, icon, text)
        target_tabs.setTabToolTip(new_index, tooltip)
        target_tabs.setTabWhatsThis(new_index, whats_this)
        target_tabs.setTabEnabled(new_index, enabled)
        target_tabs.tabBar().setTabData(new_index, data)
        target_tabs.setCurrentIndex(new_index)

        if not getattr(self, "_restoring_workspace_tabs", False):
            self.workspace_tab_layout = self._current_workspace_tab_layout()
            self.save_config()
        return True

    def _reset_workspace_tab_layout(self):
        defaults = {
            "left": ("character", "equipment", "buff"),
            "center": ("search", "function", "triggers"),
            "right": ("current_effect", "set_effect", "total_effect", "damage", "defense"),
        }
        self._restoring_workspace_tabs = True
        try:
            for column, tab_ids in defaults.items():
                target = self._workspace_tab_columns[column]
                for index, tab_id in enumerate(tab_ids):
                    self._move_workspace_tab_by_id(tab_id, target, index)
        finally:
            self._restoring_workspace_tabs = False
        self.workspace_tab_layout = self._current_workspace_tab_layout()
        self.save_config()

    def _initialize_workspace_tabs(self, pages):
        self._workspace_tab_columns = {
            "left": self.left_tabs,
            "center": self.center_tabs,
            "right": self.sim_tabs,
        }
        self._workspace_tab_pages = dict(pages)
        for tabs in self._workspace_tab_columns.values():
            tabs.workspace_owner = self
            tabs.currentChanged.connect(
                lambda index, source=tabs: self.on_tab_changed(index, source)
            )
        for tab_id, page in self._workspace_tab_pages.items():
            page.setProperty("workspaceTabId", tab_id)

        saved = getattr(self, "workspace_tab_layout", {})
        if not isinstance(saved, dict):
            return
        known_ids = set(self._workspace_tab_pages)
        saved_columns = {}
        for column in ("left", "center", "right"):
            value = saved.get(column, [])
            saved_columns[column] = value if isinstance(value, list) else []
        requested_ids = [
            tab_id
            for column in ("left", "center", "right")
            for tab_id in saved_columns[column]
            if tab_id in known_ids
        ]
        if not requested_ids or len(requested_ids) != len(set(requested_ids)):
            return
        self._restoring_workspace_tabs = True
        try:
            for column in ("left", "center", "right"):
                target = self._workspace_tab_columns[column]
                for target_index, tab_id in enumerate(saved_columns[column]):
                    if tab_id in known_ids:
                        self._move_workspace_tab_by_id(tab_id, target, target_index)
        finally:
            self._restoring_workspace_tabs = False

    def _restore_workspace_sizes(self):
        splitter = getattr(self, "workspace_splitter", None)
        if splitter is None:
            return
        saved = getattr(self, "workspace_splitter_sizes", None)
        if (isinstance(saved, list) and len(saved) == 3
                and all(type(value) is int and value >= 100 for value in saved)):
            splitter.setSizes(saved)
        else:
            # 以 1650px 工作視窗為基準；不受使用者 DPI 比例直接約束。
            splitter.setSizes([330, 577, 715])

    def _refresh_next_ui_icons(self):
        """Apply theme-aware outline icons to existing tabs and quick tools."""
        palette = self.palette()
        color = palette.color(QPalette.WindowText).name()
        tab_icons = {
            "character": "character", "equipment": "equipment", "buff": "buff", "triggers": "damage",
            "search": "search", "function": "function",
            "current_effect": "effect", "set_effect": "combo", "total_effect": "total",
            "damage": "damage", "defense": "defense",
        }
        for tab_id, key in tab_icons.items():
            tabs, index, _page = self._find_workspace_tab(tab_id)
            if tabs is not None:
                tabs.setTabIcon(index, _next_vector_icon(key, color))
        for tabs in getattr(self, "_workspace_tab_columns", {}).values():
            tabs.setIconSize(QSize(15, 15))
            tabs.tabBar().schedule_fit()
        for key, button in getattr(self, "_next_quick_buttons", {}).items():
            button.setIcon(_next_vector_icon(key, color))

    def _reset_next_workspace_layout(self):
        """Restore practical three-column proportions without changing content."""
        splitter = getattr(self, "workspace_splitter", None)
        if splitter is None:
            return
        total = max(sum(splitter.sizes()), splitter.width(), 900)
        splitter.setSizes([round(total * 330 / 1622), round(total * 577 / 1622), round(total * 715 / 1622)])
        self.workspace_splitter_sizes = splitter.sizes()
        self.save_config()

    def _create_next_quick_toolbar(self):
        """V5: one compact utility strip; navigation remains on original tab bars."""
        toolbar = QFrame(self)
        toolbar.setObjectName("nextQuickToolbar")
        toolbar.setFixedHeight(42)  # avoid vertically expanding into a large empty band
        toolbar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(11, 3, 9, 3)
        row.setSpacing(8)
        self._next_quick_buttons = {}

        title = QLabel("清單", toolbar)
        title.setObjectName("nextQuickTitle")
        row.addWidget(title)

        # 這是工作空間的「標籤列」，不是 QTabWidget；原本三欄仍只有一套。
        # 切換時序列化／還原不同人物配置，不重建既有 GUI 與 signal。
        self.project_tabs = AdaptiveWorkspaceTabBar(toolbar)
        self.project_tabs.setObjectName("projectWorkspaceTabs")
        self.project_tabs.setExpanding(False)
        self.project_tabs.setUsesScrollButtons(True)
        self.project_tabs.setTabsClosable(True)
        self.project_tabs.setMovable(False)
        self._project_switching = False
        self._project_records = []
        self._history_lock = False
        row.addWidget(self.project_tabs, 1)
        self.project_tabs.currentChanged.connect(self._switch_workspace_project)
        self.project_tabs.tabCloseRequested.connect(self._close_workspace_project)
        self.project_tabs.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.project_tabs.customContextMenuRequested.connect(self._show_project_tab_context_menu)

        new_button = QToolButton(toolbar)
        new_button.setObjectName("nextWorkspaceNewButton")
        new_button.setText("＋")
        new_button.setToolTip("新增初始化的空白專案（保留預設等級與素質）")
        new_button.clicked.connect(self._new_workspace_project)
        row.addWidget(new_button)

        duplicate_button = QToolButton(toolbar)
        duplicate_button.setObjectName("nextWorkspaceDuplicateButton")
        duplicate_button.setText("複製")
        duplicate_button.setToolTip("複製目前選定的工作空間到獨立的新分頁，不修改原專案")
        duplicate_button.clicked.connect(self._duplicate_workspace_project)
        row.addWidget(duplicate_button)
        self._initialize_workspace_projects()

        # 復原／重做已移至上方主選單列右側，不佔用專案清單空間。

        reset_button = QToolButton(toolbar)
        reset_button.setObjectName("nextLayoutResetButton")
        reset_button.setText("重設欄寬")
        reset_button.setToolTip("還原預設三欄寬度：330／577／715")
        reset_button.clicked.connect(self._reset_next_workspace_layout)
        row.addWidget(reset_button)

        toolbar.setStyleSheet("""
            QFrame#nextQuickToolbar {
                background: palette(window);
                border: 1px solid palette(mid);
                border-radius: 6px;
            }
            QLabel#nextQuickTitle {
                border: none; font-weight: 600;
                color: palette(window-text);
            }
            QTabBar#projectWorkspaceTabs { background: transparent; border: none; }
            QTabBar#projectWorkspaceTabs::tab {
                background: palette(base); color: palette(window-text);
                border: 1px solid palette(mid); border-radius: 5px;
                padding: 5px 6px; margin-right: 3px; min-width: 45px;
            }
            QTabBar#projectWorkspaceTabs::tab:selected {
                background: palette(alternate-base);
                border-color: palette(highlight); font-weight: 600;
            }
            QTabBar#projectWorkspaceTabs::tab:hover:!selected {
                background: palette(alternate-base);
            }
            QToolButton#nextWorkspaceNewButton,
            QToolButton#nextWorkspaceDuplicateButton,
            QToolButton#nextLayoutResetButton {
                background: palette(base);
                color: palette(button-text);
                border: 1px solid palette(mid);
                border-radius: 5px;
                padding: 4px 9px;
                min-height: 22px;
            }
            QToolButton#nextWorkspaceNewButton:hover,
            QToolButton#nextWorkspaceDuplicateButton:hover,
            QToolButton#nextLayoutResetButton:hover {
                border-color: palette(highlight);
                background: palette(alternate-base);
            }
        """)
        self.layout().insertWidget(0, toolbar)
        self._refresh_next_ui_icons()
        # 等資料綁定完成後，再由 DesktopStartupController 還原配置。
        self._workspace_startup_ready = False
        # 復原歷史採「成功完成一次計算」為交易邊界，不使用時間輪詢。
        # 編輯中的配置仍由工作階段保存，但尚未計算成功前不增加復原步數。
        self._update_history_controls()

    # --- 多專案工作空間：每個分頁有獨立的角色配置與儲存路徑 ---
    def _project_label(self, record):
        return (record.get("custom_name") or os.path.basename(record.get("file") or "")
                or record.get("name") or "未命名")

    def _build_storage(self):
        return BuildStorage(self.parsed_items, job_dict, skill_map)

    @staticmethod
    def _field_reference(field):
        # An explicit selection disambiguates identical item names. Manual edits win.
        text = field.text()
        if text and text == field.property("saved_item_name"):
            return field.property("saved_item_id") or text
        return text

    @staticmethod
    def _set_item_field(field, text, item_id):
        field.setProperty("saved_item_name", text if type(item_id) is int else None)
        field.setProperty("saved_item_id", item_id if type(item_id) is int else None)
        field.setText(text)

    def _project_snapshot(self, build=None):
        data = (build or self.collect_character_build()).to_dict()
        if getattr(self, "_native_v3", None):
            data["_native_v3"] = self._native_v3
        if data["_roitemsearch_combat"].get("skill_id") is not None:
            data.pop("skill_name", None)
        for part, ui in self.refine_inputs_ui.items():
            data[f"{part}_equip"] = self._field_reference(ui["equip"])
            for index, card in enumerate(ui["cards"], 1):
                data[f"{part}_card{index}"] = self._field_reference(card)
        return data

    @staticmethod
    def _workspace_fingerprint(data):
        """Compare snapshots consistently, independently of dict key ordering."""
        if data is None:
            return None
        return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                         separators=(",", ":"), default=str).encode("utf-8")).hexdigest()

    def _refresh_workspace_tab_label(self, index):
        if not (0 <= index < len(self._project_records)):
            return
        record = self._project_records[index]
        title = self._project_label(record)
        if self._workspace_fingerprint(record.get("data")) != record.get("saved_hash"):
            title += " *"
        self.project_tabs.setTabText(index, title.replace("&", "&&"))
        if record.get("custom_name") and record.get("file"):
            title += "\n" + record["file"]
        self.project_tabs.setTabToolTip(index, title)

    def _show_project_tab_context_menu(self, pos):
        index = self.project_tabs.tabAt(pos)
        if not (0 <= index < len(self._project_records)):
            return
        menu = QMenu(self)
        rename = menu.addAction("重新命名")
        rename.triggered.connect(lambda: self._rename_workspace_project(index))
        action = menu.addAction("預覽專案圖片")
        action.triggered.connect(lambda: self._preview_workspace_project_image(index))
        menu.exec(self.project_tabs.mapToGlobal(pos))

    def _rename_workspace_project(self, index):
        if not 0 <= index < len(self._project_records):
            return
        record = self._project_records[index]
        current = self._project_label(record)
        name, accepted = QInputDialog.getText(
            self, "重新命名分頁", "分頁名稱（不會變更原始檔名）", text=current)
        name = name.strip()
        if not accepted or name == current:
            return
        if not name:
            QMessageBox.information(self, "重新命名分頁", "請輸入分頁名稱。")
            return
        if any(self._project_label(other) == name for other in self._project_records if other is not record):
            QMessageBox.information(self, "重新命名分頁", "清單中已有同名分頁，請使用其他名稱。")
            return
        record["custom_name"] = name
        self._refresh_workspace_tab_label(index)
        compare = getattr(self, "multi_compare_window", None)
        if compare is not None:
            compare.rename_workspace_project(record.get("_compare_id"), name, index == self._active_project_index)
        if getattr(self, "_workspace_startup_ready", False):
            try:
                self._persist_workspace_session()
            except Exception as exc:
                QMessageBox.warning(self, "暫存工作空間失敗", str(exc))

    def _preview_workspace_project_image(self, index):
        try:
            self.project_tabs.setCurrentIndex(index)
            if getattr(self, "_active_project_index", None) != index:
                self._switch_workspace_project(index)
            self._project_image_damage_lines = None
            self._calc_timer.stop()
            if not self._perform_total_effect_update() or self._project_image_damage_lines is None:
                raise ValueError("傷害計算未完成，無法產生預覽圖片")
            record = self._project_records[index]
            title = record.get("custom_name") or os.path.splitext(self._project_label(record))[0]
            notes = {}
            request = self.last_core_effect_request
            for slot in request.slots:
                if not slot.note.strip():
                    continue
                try:
                    parsed = parse_lua_effects_with_variables(
                        slot.note, request.refine_inputs, request.get_values, slot.grade,
                        unit_map, size_map, effect_map, hide_unrecognized=False,
                        current_location_slot=slot.slot_id,
                    )
                    notes[slot.part_name] = "\n".join(str(line) for line in parsed if str(line).strip()) or slot.note
                except Exception:
                    notes[slot.part_name] = slot.note
            report = project_image.build_report(self, title, self._project_image_damage_lines, notes,
                                                app_version=Version, region=Server_area)
            image = project_image.render_report(report)
            dialog = QDialog(self)
            dialog.setWindowTitle("專案圖片預覽 — " + title)
            dialog.resize(1100, 850)
            layout = QVBoxLayout(dialog)
            class PreviewScrollArea(QScrollArea):
                def __init__(self, source, parent=None):
                    super().__init__(parent)
                    self.source = QPixmap.fromImage(source)
                    self.label = QLabel()
                    self.setWidgetResizable(False)
                    self.setWidget(self.label)
                    self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

                def resizeEvent(self, event):
                    super().resizeEvent(event)
                    width = max(1, self.viewport().width())
                    scaled = self.source.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
                    self.label.setPixmap(scaled)
                    self.label.resize(scaled.size())

            scroll = PreviewScrollArea(image, dialog)
            layout.addWidget(scroll)
            dialog.exec()
        except Exception as exc:
            QMessageBox.warning(self, "產生圖片預覽失敗", str(exc))

    def _workspace_mark_saved(self, file_path):
        """Called ONLY after a successful explicit user save."""
        if not hasattr(self, "project_tabs"):
            return
        index = self.project_tabs.currentIndex()
        if not (0 <= index < len(self._project_records)):
            return
        snapshot = self._project_snapshot()
        record = self._project_records[index]
        record.update(file=file_path, data=snapshot,
                      saved_hash=self._workspace_fingerprint(snapshot))
        self._refresh_workspace_tab_label(index)

    def _initialize_workspace_projects(self):
        # 初次建立工作列時，人物配置已初始化；不改變目前狀態。
        path = getattr(self, "current_file", None)
        self._project_records.append({
            "data": None, "file": path, "name": "專案 1", "undo": [], "redo": [], "saved_hash": None
        })
        self._project_switching = True
        self.project_tabs.addTab("")
        self._refresh_workspace_tab_label(0)
        self._project_switching = False
        self._active_project_index = 0

    def _capture_workspace_project(self):
        if not hasattr(self, "project_tabs") or self._project_switching:
            return
        index = self.project_tabs.currentIndex()
        if not (0 <= index < len(self._project_records)):
            return
        self._project_records[index]["data"] = self._project_snapshot()
        self._project_records[index]["file"] = getattr(self, "current_file", None)
        self._refresh_workspace_tab_label(index)

    def _unique_workspace_name(self, proposed):
        """Avoid indistinguishable duplicated tab names."""
        existing = {self._project_label(r) for r in self._project_records}
        if proposed not in existing:
            return proposed
        suffix = 2
        while f"{proposed} ({suffix})" in existing:
            suffix += 1
        return f"{proposed} ({suffix})"

    def _append_workspace_project(self, snapshot, title):
        """Create an unsaved tab without changing any original project JSON."""
        self._capture_workspace_project()
        self._project_records.append({
            "data": snapshot, "file": None, "name": title,
            "undo": [], "redo": [], "saved_hash": None,
        })
        self._project_switching = True
        try:
            index = self.project_tabs.addTab(title)
            self._refresh_workspace_tab_label(index)
        finally:
            self._project_switching = False
        self.project_tabs.setCurrentIndex(index)
        if getattr(self, "_active_project_index", None) != index:
            # 不依賴 QTabBar 的 currentChanged 一定已發出。
            self._switch_workspace_project(index)
        if getattr(self, "_workspace_startup_ready", False):
            try:
                self._persist_workspace_session()
            except Exception as exc:
                QMessageBox.warning(self, "暫存工作空間失敗", str(exc))

    @staticmethod
    def _default_character_combat_state():
        return {
            "monster": {}, "monster_attack_element": 0,
            "skill_weights": {}, "special": {},
            "attack_element": 0,
            "hp_percent": 100, "sp_percent": 100,
            "use_logout_hpsp": False,
            "hpsp_input_widget": False,
            "include_job_bonus": True,
            "damage_multiplier_percent": 100,
            "betelgeuse_def": 0, "betelgeuse_soul": 0,
        }

    def _blank_workspace_snapshot(self):
        """Build a clean project without inheriting equipment, cards, buffs or skills.

        Explicitly include fields because apply_character_build() only updates
        keys present in the payload. Never reset shared UI before capturing
        the previous tab: doing so would destroy unsaved edits.
        """
        data = {}
        for key, field in self.input_fields.items():
            if key == "JOB" and isinstance(field, QComboBox):
                data[key] = field.itemText(0) if field.count() else ""
            elif key in default_values:
                data[key] = str(default_values[key])
            elif isinstance(field, QComboBox):
                data[key] = field.itemText(0) if field.count() else ""
            else:
                data[key] = "0" if key in self.refine_inputs_ui or key.endswith("_階級") else ""

        for part, info in self.refine_inputs_ui.items():
            data[f"{part}_equip"] = ""
            for i in range(4):
                data[f"{part}_card{i + 1}"] = ""
            data[f"{part}_note"] = ""
            data[part] = "0"                  # equipment refinement
            data[f"{part}_階級"] = info["grade"].itemText(0) if info["grade"].count() else ""

        data.update({
            "buff": "", "skill_name": "", "size": 0, "element": 0,
            "race": 0, "class": 0, "def": "0", "defc": "0",
            "res": "0", "mdef": "0", "mdefc": "0", "mres": "0",
            "element_lv": "1",
        })
        blank_build = CoreCharacterBuild.from_dict(data).with_combat_state(
            self._default_character_combat_state()
        )
        return blank_build.to_dict(include_metadata=True)

    def _new_workspace_project(self):
        """＋: start with default levels/stats and no equipment or buffs."""
        if not getattr(self, "_workspace_startup_ready", False):
            QMessageBox.information(self, "工作空間", "資料載入完成後才能新增專案。")
            return
        try:
            snapshot = self._blank_workspace_snapshot()
            number = 1
            existing = {self._project_label(r) for r in self._project_records}
            while f"專案 {number}" in existing:
                number += 1
            self._append_workspace_project(snapshot, f"專案 {number}")
        except Exception as exc:
            QMessageBox.warning(self, "新增專案失敗", str(exc))

    def _duplicate_workspace_project(self):
        """複製: independent copy of the *selected* project's live state."""
        if not getattr(self, "_workspace_startup_ready", False):
            QMessageBox.information(self, "工作空間", "資料載入完成後才能複製專案。")
            return
        index = self.project_tabs.currentIndex()
        if not (0 <= index < len(self._project_records)):
            return
        try:
            snapshot = self._project_snapshot()
            source = self._project_records[index]
            original_name = self._project_label(source)
            title = self._unique_workspace_name(f"{original_name}複製")
            self._append_workspace_project(snapshot, title)
        except Exception as exc:
            QMessageBox.warning(self, "複製專案失敗", str(exc))

    def _switch_workspace_project(self, index):
        if self._project_switching or not (0 <= index < len(self._project_records)):
            return
        # currentChanged 發生時舊索引已不在 currentIndex，另行追蹤。
        previous = getattr(self, "_active_project_index", 0)
        if index == previous:
            return
        if 0 <= previous < len(self._project_records):
            try:
                snapshot = self._project_snapshot()
                record = self._project_records[previous]
                prior = record.get("data")
                # 切換分頁要保留目前編輯內容，但不把尚未計算成功的操作
                # 當作一個獨立的復原步驟。
                record["data"] = snapshot
                record["file"] = self.current_file
                self._refresh_workspace_tab_label(previous)
            except Exception as exc:
                QMessageBox.warning(self, "無法切換專案", f"目前專案無法保存：{exc}")
                self._project_switching = True
                self.project_tabs.setCurrentIndex(previous)
                self._project_switching = False
                return
        record = self._project_records[index]
        try:
            # 即使記錄尚無快照，也要套用空白配置；不可保持前一分頁狀態。
            if record.get("data") is None:
                record["data"] = self._blank_workspace_snapshot()
            self._load_workspace_record(record)
            self._active_project_index = index
            self._update_history_controls()
        except Exception as exc:
            QMessageBox.critical(self, "切換專案失敗", str(exc))
            self._project_switching = True
            self.project_tabs.setCurrentIndex(previous)
            self._project_switching = False

    def _close_workspace_project(self, index):
        """關閉指定分頁；最後一個分頁改由全新預設專案接替。"""
        if not (0 <= index < len(self._project_records)):
            return
        title = self.project_tabs.tabText(index).replace("&&", "&")
        close_button = (self.project_tabs.tabButton(index, QTabBar.RightSide)
                        or self.project_tabs.tabButton(index, QTabBar.LeftSide))
        if not confirm_action(
            self, "關閉專案", f"確定要關閉「{title}」嗎？\n未儲存的修改將遺失，下次啟動時無法還原。",
            anchor=self.project_tabs, rect=self.project_tabs.tabRect(index),
            connector_widget=close_button,
        ):
            return
        if len(self._project_records) == 1:
            # 不複製舊專案；與「＋」使用同一份空白配置建構規則。
            # 先建立並套用新資料，確認成功後才取代舊分頁紀錄。
            try:
                if not getattr(self, "_workspace_startup_ready", False):
                    raise RuntimeError("資料尚未完成初始化，無法建立預設專案。")
                snapshot = self._blank_workspace_snapshot()
                new_record = {
                    "data": snapshot, "file": None, "name": "專案 1",
                    "undo": [], "redo": [], "saved_hash": None,
                }
                self._project_switching = True
                try:
                    self._load_workspace_record(new_record)
                    self._project_records[0] = new_record
                    self.project_tabs.setTabText(0, "專案 1")
                    self._active_project_index = 0
                    self._refresh_workspace_tab_label(0)
                finally:
                    self._project_switching = False
                self._update_history_controls()
                self._persist_workspace_session()
            except Exception as exc:
                QMessageBox.warning(self, "建立預設專案失敗", str(exc))
            return
        active = self.project_tabs.currentIndex()
        if index != active:
            self._project_switching = True
            try:
                self.project_tabs.removeTab(index)
                del self._project_records[index]
                self._active_project_index = active - (1 if index < active else 0)
            finally:
                self._project_switching = False
        else:
            target = 0 if index != 0 else 1
            self.project_tabs.setCurrentIndex(target)
            # 切換成功後才移除，避免失去原本的編輯狀態。
            if self.project_tabs.currentIndex() != target:
                return
            self._project_switching = True
            try:
                self.project_tabs.removeTab(index)
                del self._project_records[index]
                self._active_project_index = target - (1 if index < target else 0)
            finally:
                self._project_switching = False
        self._update_history_controls()
        if getattr(self, "_workspace_startup_ready", False):
            try:
                self._persist_workspace_session()
            except Exception as exc:
                QMessageBox.warning(self, "暫存工作空間失敗", str(exc))

    def _sync_current_workspace_tab(self):
        tabs = getattr(self, "project_tabs", None)
        if tabs is None:
            return
        index = tabs.currentIndex()
        if 0 <= index < len(self._project_records):
            record = self._project_records[index]
            record["file"] = self.current_file
            self._refresh_workspace_tab_label(index)

    def _workspace_session_path(self):
        return os.path.join(get_app_base_dir(), "data", "workspace_session_v3.json")

    @staticmethod
    def _atomic_json_write(path, data):
        import tempfile
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".workspace_", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    def _persist_workspace_session(self):
        """Save tabs and unsaved edits to SESSION ONLY. Never write project JSONs."""
        if not getattr(self, "_workspace_startup_ready", False):
            # 啟動失敗或讀取未完成時，絕不以半初始化 UI 覆蓋先前暫存。
            raise RuntimeError("資料仍在初始化，為避免遺失職業與配置，暫不允許覆寫工作階段暫存。")
        # 工作階段保存最新編輯內容，但不額外建立復原歷史。
        # 不呼叫一般專案儲存，不寫入任何原始 JSON。
        self._capture_workspace_project()
        storage = self._build_storage()
        def session_entry(payload):
            # Preserve unfinished numeric edits even when a native export would be invalid.
            try:
                return storage.encode(payload)
            except (ValueError, TypeError, OverflowError):
                return payload
        records = [{"name": r.get("name", "專案"), "file": r.get("file"),
                    "custom_name": r.get("custom_name"),
                    "data": session_entry(r["data"]), "saved_hash": r.get("saved_hash"),
                    "clean": self._workspace_fingerprint(r["data"]) == r.get("saved_hash"),
                    "undo": [session_entry(v) for v in r.get("undo", [])[-40:]],
                    "redo": [session_entry(v) for v in r.get("redo", [])[-40:]]}
                   for r in self._project_records]
        self._atomic_json_write(self._workspace_session_path(), {
            "version": 4, "active": self.project_tabs.currentIndex(), "projects": records
        })

    def _restore_workspace_session(self):
        path = self._workspace_session_path()
        if not os.path.isfile(path) and os.path.basename(path) == "workspace_session_v3.json":
            path = os.path.join(os.path.dirname(path), "workspace_session.json")
        if not os.path.isfile(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                session = json.load(f)
            projects = session.get("projects")
            if not isinstance(projects, list) or not projects or len(projects) > 40:
                raise ValueError("工作階段專案清單格式不正確或超出可還原數量。")
            restored = []
            for i, item in enumerate(projects):
                if not isinstance(item, dict):
                    raise ValueError(f"第 {i + 1} 個暫存專案格式不正確。")
                data = item.get("data")
                file_path = item.get("file")
                # 無快照時可由原 JSON 還原；原 JSON 缺失則不建立空白分頁。
                if not isinstance(data, dict) and file_path and os.path.isfile(file_path):
                    data = project_image.read_project(file_path)
                if not isinstance(data, dict):
                    raise ValueError(f"第 {i + 1} 個暫存專案缺少可還原的配置。")
                data = CoreCharacterBuild.from_dict(data).to_dict()
                saved_hash = self._workspace_fingerprint(data) if item.get("clean") else item.get("saved_hash")
                if "saved_hash" not in item and file_path and os.path.isfile(file_path):
                    try:
                        saved_hash = self._workspace_fingerprint(CoreCharacterBuild.from_dict(project_image.read_project(file_path)).to_dict())
                    except (OSError, ValueError):
                        saved_hash = None
                # 相容 v2 暫存（沒有歷史陣列）。各步必須是有效配置快照。
                def valid_history(key):
                    values = item.get(key, [])
                    if not isinstance(values, list):
                        return []
                    return [CoreCharacterBuild.from_dict(v).to_dict() for v in values[-40:] if isinstance(v, dict)]

                restored.append({"name": str(item.get("name") or f"專案 {i+1}"),
                                 "custom_name": item.get("custom_name") if isinstance(item.get("custom_name"), str) else None,
                                 "file": file_path if isinstance(file_path, str) else None,
                                 "data": data, "undo": valid_history("undo"),
                                 "redo": valid_history("redo"),
                                 "saved_hash": saved_hash})
            if not restored:
                raise ValueError("工作階段沒有可還原的配置。")
            active = min(max(int(session.get("active", 0)), 0), len(restored)-1)
            self._project_switching = True
            self.project_tabs.blockSignals(True)
            try:
                while self.project_tabs.count():
                    self.project_tabs.removeTab(0)
                self._project_records = restored
                for item in restored:
                    tab_index = self.project_tabs.addTab("")
                    self._refresh_workspace_tab_label(tab_index)
                self.project_tabs.setCurrentIndex(active)
            finally:
                self.project_tabs.blockSignals(False)
                self._project_switching = False
            self._active_project_index = active
            self._load_workspace_record(restored[active])
            self._update_history_controls()
            return True
        except Exception as exc:
            # A failed restore must never become a ready blank workspace which
            # can overwrite the original session on close.
            raise RuntimeError(f"恢復工作空間失敗，原暫存已保留：{exc}") from exc

    def _load_workspace_record(self, record):
        self._history_lock = True
        try:
            # 歷程快照屬於「最近一次計算」；切換專案後必須重新計算才可使用，
            # 否則新空專案會誤顯示前一個專案的 ATK/MATK 資料。
            try:
                import ro_core
                clear_debug_raw = getattr(ro_core, "clear_last_damage_debug_raw", None)
                if callable(clear_debug_raw):
                    clear_debug_raw()
            except Exception:
                pass
            damage_window = getattr(self, "_damage_win", None)
            if damage_window is not None:
                damage_window.debug_snapshot = None
                # steps/ATK_ALL/MATK_ALL 是上一輪計算輸出；切換後若新專案
                # 尚無技能計算，歷程視窗必須回到預設倍率，而不能拿舊列表。
                damage_window.set_data(0, None)
            self.steps = []
            self.ATK_ALL = 0
            self.MATK_ALL = 0
            self.atktype = "physical"
            self._last_calc_state = None
            self.apply_character_build(CoreCharacterBuild.from_dict(record["data"]))
            self.refresh_skill_list()
            if getattr(self, "last_character_build", None) is not None:
                self.apply_character_combat_state(self.last_character_build)
            self.trigger_total_effect_update()
            self.current_file = record.get("file")
            self.update_window_title()
        finally:
            self._history_lock = False

    def _track_workspace_history(self):
        if not getattr(self, "_workspace_startup_ready", False):
            return
        if self._history_lock or getattr(self, "_project_switching", False):
            return
        idx = self.project_tabs.currentIndex()
        if not (0 <= idx < len(self._project_records)):
            return
        try:
            snapshot = self._project_snapshot()
        except Exception:
            return
        record = self._project_records[idx]
        previous = record.get("data")
        if previous is None:
            record["data"] = snapshot
        elif previous != snapshot:
            record.setdefault("undo", []).append(previous)
            record["undo"] = record["undo"][-40:]
            record["redo"] = []
            record["data"] = snapshot
        self._refresh_workspace_tab_label(idx)
        self._update_history_controls()

    def _update_history_controls(self):
        """更新歷史控制；選單列先於工作空間分頁建立，需支援啟動期間呼叫。"""
        if not hasattr(self, "_undo_button") or not hasattr(self, "_redo_button"):
            return
        tabs = getattr(self, "project_tabs", None)
        records = getattr(self, "_project_records", None) or []
        idx = tabs.currentIndex() if tabs is not None else -1
        record = records[idx] if 0 <= idx < len(records) else {}
        undo = len(record.get("undo", []))
        redo = len(record.get("redo", []))
        self._undo_button.setText(f"↶ 復原 {undo}")
        self._redo_button.setText(f"↷ 重做 {redo}")
        self._undo_button.setEnabled(undo > 0)
        self._redo_button.setEnabled(redo > 0)

    def _workspace_undo(self):
        self._step_workspace_history("undo", "redo")

    def _workspace_redo(self):
        self._step_workspace_history("redo", "undo")

    def _step_workspace_history(self, source, destination):
        idx = self.project_tabs.currentIndex()
        if not (0 <= idx < len(self._project_records)):
            return
        # 復原只針對已成功計算、已提交的歷史狀態，不納入計算中的變更。
        record = self._project_records[idx]
        if not record.get(source):
            return
        target = record[source].pop()
        record.setdefault(destination, []).append(record["data"])
        try:
            self._load_workspace_record({**record, "data": target})
            record["data"] = target
        except Exception as exc:
            record[source].append(target)
            record[destination].pop()
            QMessageBox.warning(self, "回復失敗", str(exc))
        self._refresh_workspace_tab_label(idx)
        self._update_history_controls()

    def _apply_workspace_style(self):
        """Next UI v4: palette-aware styling, limited to the main workspace.

        Preserve widget-local styles (including red edit warnings), existing
        widgets/signals, calculations, theme settings, and Windows DPI behavior.
        """
        self.workspace_splitter.setStyleSheet("""
            QSplitter#workspaceSplitter { background: palette(window); }
            QSplitter#workspaceSplitter::handle:horizontal {
                background: palette(mid); margin: 2px 2px; border-radius: 3px;
            }
            QSplitter#workspaceSplitter::handle:horizontal:hover {
                background: palette(highlight);
            }
            QSplitter#workspaceSplitter QGroupBox {
                border: 1px solid palette(mid);
                border-radius: 7px;
                margin-top: 11px;
                padding-top: 9px;
                font-weight: 600;
            }
            QSplitter#workspaceSplitter QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                left: 10px;
                padding: 0px 5px;
                color: palette(window-text);
            }
            /* V8: compact cosmetic styling only.  Many original equipment
               buttons have fixed widths of 28-40 px; horizontal padding of
               10 px on each side clips their Chinese labels.  Do not impose
               min-height or change their layout/geometry. */
            QSplitter#workspaceSplitter QPushButton {
                background: palette(button);
                color: palette(button-text);
                border: 1px solid palette(mid);
                border-radius: 5px;
                padding: 1px 2px;
            }
            QSplitter#workspaceSplitter QPushButton:hover:!disabled {
                background: palette(alternate-base);
                border: 1px solid palette(highlight);
            }
            QSplitter#workspaceSplitter QPushButton:pressed:!disabled {
                background: palette(midlight);
                border: 1px solid palette(highlight);
            }
            QSplitter#workspaceSplitter QPushButton:focus {
                border: 1px solid palette(highlight);
            }
            QSplitter#workspaceSplitter QPushButton:disabled {
                color: palette(mid);
                background: palette(window);
                border: 1px solid palette(mid);
            }
            /* V18: input / numeric controls only.  Keep all widget geometry,
               labels and signal wiring unchanged.  No min-height or min-width:
               RO's compact equipment rows must remain intact. */
            QSplitter#workspaceSplitter QLineEdit,
            QSplitter#workspaceSplitter QSpinBox,
            QSplitter#workspaceSplitter QDoubleSpinBox {
                background: palette(base);
                color: palette(text);
                border: 1px solid palette(mid);
                border-radius: 5px;
                padding: 1px 3px;
                selection-background-color: palette(highlight);
                selection-color: palette(highlighted-text);
            }
            QSplitter#workspaceSplitter QLineEdit:hover:!disabled,
            QSplitter#workspaceSplitter QSpinBox:hover:!disabled,
            QSplitter#workspaceSplitter QDoubleSpinBox:hover:!disabled {
                border-color: palette(highlight);
            }
            QSplitter#workspaceSplitter QLineEdit:focus,
            QSplitter#workspaceSplitter QSpinBox:focus,
            QSplitter#workspaceSplitter QDoubleSpinBox:focus {
                border: 1px solid palette(highlight);
                background: palette(base);
            }
            QSplitter#workspaceSplitter QLineEdit:disabled,
            QSplitter#workspaceSplitter QSpinBox:disabled,
            QSplitter#workspaceSplitter QDoubleSpinBox:disabled {
                color: palette(mid);
                background: palette(window);
            }
            /* Keep Qt's native spin arrows and existing numeric column widths. */
            QSplitter#workspaceSplitter QComboBox {
                background: palette(base);
                color: palette(text);
                border: 1px solid palette(mid);
                border-radius: 5px;
                padding: 1px 2px;
                selection-background-color: palette(highlight);
                selection-color: palette(highlighted-text);
            }
            QSplitter#workspaceSplitter QComboBox:hover:!disabled {
                border: 1px solid palette(highlight);
                background: palette(alternate-base);
            }
            QSplitter#workspaceSplitter QComboBox:focus,
            QSplitter#workspaceSplitter QComboBox:on {
                border: 1px solid palette(highlight);
            }
            QSplitter#workspaceSplitter QComboBox:disabled {
                color: palette(mid);
                background: palette(window);
            }
            /* Avoid styling ::drop-down/::down-arrow: preserves existing
               native arrows and prevents text/arrow clipping on small combos. */
            QSplitter#workspaceSplitter QComboBox QAbstractItemView {
                background: palette(base);
                color: palette(text);
                border: 1px solid palette(mid);
                selection-background-color: palette(highlight);
                selection-color: palette(highlighted-text);
                outline: none;
            }
            QSplitter#workspaceSplitter QComboBox QAbstractItemView::item:selected {
                background: palette(highlight);
                color: palette(highlighted-text);
            }
            QSplitter#workspaceSplitter QTableWidget {
                gridline-color: palette(mid);
                selection-background-color: palette(highlight);
                selection-color: palette(highlighted-text);
                border: 1px solid palette(mid);
                border-radius: 5px;
            }
            QSplitter#workspaceSplitter QHeaderView::section {
                background: palette(alternate-base);
                color: palette(window-text);
                padding: 5px 7px;
                border: none;
                border-bottom: 1px solid palette(mid);
                border-right: 1px solid palette(mid);
                font-weight: 600;
            }
            /* V4: distinct but compact editing and result surfaces. */
            QSplitter#workspaceSplitter QScrollArea {
                border: none;
                background: palette(alternate-base);
            }
            QSplitter#workspaceSplitter QTextEdit,
            QSplitter#workspaceSplitter QPlainTextEdit,
            QSplitter#workspaceSplitter QListWidget {
                border: 1px solid palette(mid);
                border-radius: 6px;
                background: palette(base);
                color: palette(text);
                selection-background-color: palette(highlight);
                selection-color: palette(highlighted-text);
            }
            QSplitter#workspaceSplitter QTextEdit:focus,
            QSplitter#workspaceSplitter QPlainTextEdit:focus,
            QSplitter#workspaceSplitter QListWidget:focus {
                border-color: palette(highlight);
            }
            QSplitter#workspaceSplitter QListWidget::item {
                padding: 4px 7px;
                border-radius: 4px;
            }
            QSplitter#workspaceSplitter QListWidget::item:selected {
                background: palette(highlight);
                color: palette(highlighted-text);
            }
            QSplitter#workspaceSplitter QCheckBox {
                spacing: 6px;
            }
            QSplitter#workspaceSplitter QCheckBox::indicator {
                width: 15px; height: 15px;
            }
            QSplitter#workspaceSplitter QScrollBar:vertical {
                width: 10px; background: transparent; margin: 0;
            }
            QSplitter#workspaceSplitter QScrollBar::handle:vertical {
                background: palette(mid); border-radius: 5px; min-height: 28px;
                margin: 2px;
            }
            QSplitter#workspaceSplitter QScrollBar::handle:vertical:hover {
                background: palette(highlight);
            }
            QSplitter#workspaceSplitter QScrollBar::add-line:vertical,
            QSplitter#workspaceSplitter QScrollBar::sub-line:vertical {
                height: 0px;
            }
            QSplitter#workspaceSplitter QScrollBar:horizontal {
                height: 10px; background: transparent; margin: 0;
            }
            QSplitter#workspaceSplitter QScrollBar::handle:horizontal {
                background: palette(mid); border-radius: 5px; min-width: 28px;
                margin: 2px;
            }
            QSplitter#workspaceSplitter QScrollBar::handle:horizontal:hover {
                background: palette(highlight);
            }
            QSplitter#workspaceSplitter QScrollBar::add-line:horizontal,
            QSplitter#workspaceSplitter QScrollBar::sub-line:horizontal {
                width: 0px;
            }
            QSplitter#workspaceSplitter QToolTip {
                color: palette(tooltip-text);
                background: palette(tooltip-base);
                border: 1px solid palette(mid);
                padding: 5px;
            }
        """)
        for tabs in (self.left_tabs, self.center_tabs, self.sim_tabs):
            tabs.setDocumentMode(True)
            tabs.setStyleSheet("""
                QTabWidget::pane {
                    background: palette(alternate-base);
                    border: 1px solid palette(mid);
                    border-radius: 5px;
                    padding: 1px;
                }
                QWidget[nextUiPageSurface="true"] {
                    background: palette(alternate-base);
                }
                QTabBar::tab {
                    background: palette(window);
                    color: palette(window-text);
                    padding: 5px 8px;
                    margin-right: 2px;
                    border: 1px solid transparent;
                    border-bottom: 2px solid transparent;
                    border-top-left-radius: 7px;
                    border-top-right-radius: 7px;
                }
                QTabBar::tab:selected {
                    background: palette(base);
                    color: palette(window-text);
                    border: 1px solid palette(mid);
                    border-bottom: 2px solid palette(highlight);
                    font-weight: 600;
                }
                QTabBar::tab:hover:!selected {
                    background: palette(alternate-base);
                    border-bottom: 2px solid palette(mid);
                }
                QTabBar::scroller { width: 22px; }
            """)
        # Use palette-based grey surfaces for the three work panes only.
        # Avoid changing nested input fields or widget geometry.
        for tabs in (self.left_tabs, self.center_tabs, self.sim_tabs):
            for index in range(tabs.count()):
                page = tabs.widget(index)
                if page is not None:
                    page.setProperty("nextUiPageSurface", True)
                    page.setAttribute(Qt.WA_StyledBackground, True)
        # V19: popup-only width correction and colored scrollbar. Existing combo
        # widths, sizing policies and widget placement are deliberately unchanged.
        self._combo_popup_filters = []
        for combo in self.findChildren(QComboBox):
            if not combo.isEditable():
                watcher = ComboPopupWidthFilter(combo, combo)
                self._combo_popup_filters.append(watcher)
            view = combo.view()
            view.setStyleSheet(view.styleSheet() + """
                QScrollBar:vertical { width: 11px; background: palette(base); margin: 0; }
                QScrollBar::handle:vertical { background: palette(mid); border-radius: 5px; min-height: 26px; margin: 1px; }
                QScrollBar::handle:vertical:hover { background: palette(highlight); }
                QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
                QScrollBar:horizontal { height: 11px; background: palette(base); margin: 0; }
                QScrollBar::handle:horizontal { background: palette(mid); border-radius: 5px; min-width: 26px; margin: 1px; }
                QScrollBar::handle:horizontal:hover { background: palette(highlight); }
                QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }
            """)

    def _save_workspace_sizes(self):
        sizes = self._current_workspace_sizes()
        if not sizes:
            return
        try:
            config = load_config_data()
            config["workspace_splitter_sizes"] = sizes
            with open(self._config_path(), "w", encoding="utf-8") as handle:
                json.dump(config, handle, ensure_ascii=False, indent=2)
        except (OSError, TypeError, ValueError) as exc:
            print(f"儲存三欄寬度失敗：{exc}")

    def get_update_mode(self) -> str:
        if not hasattr(self, "update_mode"):
            self.load_config()
        return self.update_mode or "online_only"

    def should_load_kro_equipment_data(self) -> bool:
        if not hasattr(self, "load_kro_equipment_data"):
            self.load_config()
        return bool(self.load_kro_equipment_data)


    def open_compile_set(self):
        self.load_config()
        previous_load_kro = self.should_load_kro_equipment_data()
        dlg = PreferencesDialog(
            current_mode=self.update_mode,
            current_api_key=getattr(self, "api_key", ""),
            current_load_kro_data=previous_load_kro,
            parent=self
        )
        if dlg.exec() == QDialog.Accepted:
            self.update_mode = dlg.selected_mode()
            self.api_key = dlg.api_key()
            self.load_kro_equipment_data = dlg.should_load_kro_data()
            self.save_config()

            if self.load_kro_equipment_data != previous_load_kro:
                QMessageBox.information(
                    self,
                    tr("window.preferences"),
                    tr(
                        "message.kro_data_restart_required",
                        "KRO 裝備資料設定已儲存，請重新啟動程式以套用。",
                    ),
                )

    def open_ui_settings(self):
        self.load_config()
        previous_ui_scale = normalize_ui_scale_factor(
            getattr(self, "ui_scale_factor", DEFAULT_UI_SCALE_FACTOR)
        )
        previous_font_point_size = normalize_app_font_point_size(
            getattr(self, "ui_font_point_size", DEFAULT_APP_FONT_POINT_SIZE)
        )
        previous_ui_theme = normalize_ui_theme(
            getattr(self, "ui_theme", UI_THEME_AUTO)
        )
        previous_ui_skin = normalize_ui_skin(getattr(self, "ui_skin", UI_SKIN_FLUENT))

        dlg = UISettingsDialog(
            current_ui_scale=previous_ui_scale,
            current_font_point_size=previous_font_point_size,
            current_ui_theme=previous_ui_theme,
            current_ui_skin=previous_ui_skin,
            parent=self,
        )
        if dlg.exec() != QDialog.Accepted:
            return

        self.ui_scale_factor = dlg.selected_ui_scale()
        self.ui_font_point_size = dlg.selected_font_point_size()
        self.ui_theme = dlg.selected_ui_theme()
        self.ui_skin = dlg.selected_ui_skin()
        self.save_config()
        self._refresh_quick_skin_button()
        self._refresh_quick_theme_button()

        # 文字大小可即時套用；介面縮放（QT_SCALE_FACTOR）仍需下次啟動。
        if self.ui_font_point_size != previous_font_point_size:
            apply_fixed_app_font(QApplication.instance(), self.ui_font_point_size)
            QTimer.singleShot(0, lambda: refresh_ui_theme(QApplication.instance()))

        # 主題即時套用；縮放仍需下次啟動。
        if self.ui_theme != previous_ui_theme or self.ui_skin != previous_ui_skin:
            apply_ui_appearance(QApplication.instance(), self.ui_theme, self.ui_skin, refresh=True)

            # apply_ui_theme(refresh=True) 會把 UI refresh 排到下一輪 Qt event loop。
            # 這裡再排一次既有的總計算入口，確保順序為：
            # 套用主題 -> UI 重新渲染 -> 重新計算。
            # trigger_total_effect_update() 本身已有 debounce，且最終會 force_recalc。
            QTimer.singleShot(0, self.trigger_total_effect_update)

        if self.ui_scale_factor != previous_ui_scale:
            QMessageBox.information(
                self,
                tr("window.ui_settings", "UI 設定"),
                tr(
                    "message.ui_scale_restart_required",
                    "介面縮放已儲存，請重新啟動程式以套用新倍率。",
                ),
            )


    def generate_highlighted_html(self, lines: list[str]) -> str:
        app = QApplication.instance()        
        if not app:
            raise RuntimeError("QApplication 尚未建立")

        palette = app.palette()
        window_color: QColor = palette.color(QPalette.Window)
        text_color: QColor = palette.color(QPalette.WindowText)

        # 根據亮度判斷主題
        # 若背景偏暗（亮度 < 128），則視為暗色模式
        brightness = (window_color.red() * 0.299 + window_color.green() * 0.587 + window_color.blue() * 0.114)
        dark_mode = brightness < 128

        if dark_mode:
            odd_color = "#FFFFFF"   # 白字
            even_color = "#AAAAAA"  # 灰字
        else:
            odd_color = "#000000"   # 黑字
            even_color = "#555555"  # 深灰字

        html_lines = []
        for i, line in enumerate(lines):
            color = even_color if i % 2 else odd_color
            html_lines.append(f'<span style="color:{color};">{line}</span>')

        html_result = (
            "<pre style='font-family: MingLiU; font-size: 11pt;'>\n"
            + "\n".join(html_lines)
            + "\n</pre>"
        )

        return html_result


        


    # === CORE DEDUP PHASE 15: LEGACY CLEANUP ===
    def apply_all_damage_effects(self, effect_dict):
        """
        原本這裡依序整理：體型、屬性對象、屬性來源、種族、階級、
        無視階級防禦、無視種族防禦、無視種族抗性。

        mapping 規則已拆到 ro_core.build_damage_effect_profile()；
        這裡只把結果回填成舊 Desktop attribute 名稱，避免既有 UI / 呼叫端失效。
        """
        # Phase 4+5: mapping rules live in Core; keep legacy attributes for callers/UI.
        profile = core_build_damage_effect_profile(effect_dict)
        self.damage_effect_profile = profile
        for attr_name, value in profile["legacy_attributes"].items():
            setattr(self, attr_name, value)
        return profile

    def calc_weapon_refine_matk(self, weapon_Level, weaponRefineR, weaponGradeR):
        """
        回傳： (MATK 總加成, S.MATK 總加成, 浮動上限, 浮動最小值)
        說明：
          1~4 階：每 +1 固定加成；超過安定值後，每 +1 額外給「浮動加成(取上限)」；
                  若精煉 > 15，沿用原本 over16_bonus 規則。
          5 階：依品級每 +1 固定 MATK，加上每 +1 固定 +2 S.MATK。

        實際公式已拆到 ro_core.py，這裡保留 Desktop 相容入口與原本說明。
        """
        return _core_stage17_calc_weapon_refine_matk(weapon_Level, weaponRefineR, weaponGradeR)
        
    def calc_weapon_refine_atk(self, weapon_Level, weaponRefineR, weaponGradeR):
        """
        回傳： (ATK 總加成, P.ATK 總加成, 浮動上限, 浮動最小值)
        說明：
          1~4 階：每 +1 固定加成；超過安定值後，每 +1 額外給「浮動加成(這裡取上限)」；
                  若精煉 > 15，沿用原本 over16_bonus 規則。
          5 階：依品級每 +1 固定 ATK，加上每 +1 固定 +2 P.ATK。

        實際公式已拆到 ro_core.py，這裡保留 Desktop 相容入口與原本說明。
        """
        return _core_stage17_calc_weapon_refine_atk(weapon_Level, weaponRefineR, weaponGradeR)

    def get_armor_bonus(self, refine: int, armor_level: int) -> dict:
        """
        計算單一防具的精煉 DEF、RES。
        DEF 累加規則：
            +1～+4   每次 +1
            +5～+8   每次 +2
            +9～+12  每次 +3
            +13～+16 每次 +4
            +17～+20 每次 +5

        防具等級：
            1級防具：DEF 使用原始累加值，RES = 0
            2級防具：DEF 為原始累加值 × 1.2，RES = 精煉 × 2

        實際公式已拆到 ro_core.py；此函式只保留 Desktop 相容入口。
        """
        return core_calculate_armor_refine_bonus(refine, armor_level)

    def get_total_armor_bonus(
        self,
        armor_level_map: dict,
        exclude_parts=None,
        exclude_slots=None,
        exclude_types=None,
    ) -> dict:
        """Snapshot armor UI only; all filtering/refine arithmetic lives in Core."""
        slots = []
        for part_name, part_info in refine_parts.items():
            ui_data = self.refine_inputs_ui.get(part_name)
            if not ui_data:
                continue
            equip_widget = ui_data.get("equip")
            equip_name = equip_widget.text().strip() if equip_widget is not None else ""
            refine_widget = ui_data.get("refine")
            refine_text = refine_widget.text().strip() if refine_widget is not None else "0"
            try:
                refine = int(refine_text or 0)
            except ValueError as exc:
                raise ValueError(f"{part_name} 的精煉值格式錯誤：{refine_text!r}") from exc
            slot_id = part_info.get("slot")
            armor_level_raw = armor_level_map.get(
                slot_id,
                armor_level_map.get(str(slot_id), 0),
            )
            try:
                armor_level = int(armor_level_raw or 0)
            except (TypeError, ValueError):
                armor_level = 0
            slots.append(
                CoreArmorRefineSlotInput(
                    part_name=part_name,
                    slot_id=slot_id,
                    part_type=str(part_info.get("type", "") or ""),
                    equipped=bool(equip_name),
                    refine=refine,
                    armor_level=armor_level,
                )
            )
        return core_calculate_armor_set_refine_bonus(
            slots,
            exclude_parts=exclude_parts,
            exclude_slots=exclude_slots,
            exclude_types=exclude_types,
        )


    def update_note_widget_with_delay(self, widget: QTextEdit, text: str):
        widget.setPlainText(text)

        def adjust():
            # ✅ 強制文字寬度套入 layout
            widget.document().setTextWidth(widget.viewport().width())
            self.adjust_textedit_height(widget)

        # 雙層 QTimer 保證 Qt 已繪製完畢
        QTimer.singleShot(0, lambda: QTimer.singleShot(0, adjust))

    def adjust_textedit_height(self, text_edit: QTextEdit):
        doc = text_edit.document()

        # 🔧 強制 layout
        doc.setTextWidth(text_edit.viewport().width())
        doc.adjustSize()  # 👈 這個是 Qt layout 關鍵

        text_edit.updateGeometry()
        text_edit.update()

        # 重新取得 layout 後的尺寸
        line_count = doc.blockCount()
        doc_size = doc.size().toSize()

        #print(f"📝 [{text_edit.objectName()}] 目前行數：{line_count}")
        #print(f"📐 Document size: {doc_size.width()} x {doc_size.height()}")

        margin = 3
        min_height = 27
        max_height = 400
        new_height = max(min_height, min(doc_size.height() + margin, max_height))

        #print(f"🪄 設定高度為：{new_height}")
        text_edit.setFixedHeight(new_height)


    def on_function_text_changed(self):
        
        sender = self.sender()  # 取得是哪個 QTextEdit 被改了
        if not sender:
            return

        object_name = sender.objectName()  # 例如 "頭上-函數"
        if not object_name.endswith("-函數"):
            return

        part_name = object_name.replace("-函數", "")
        lua_code = sender.toPlainText()

        #print(f"🔍 偵測到 {object_name} 變動，內容：\n{lua_code}")

        try:
            results = parse_lua_effects_with_variables(
                block_text=lua_code,
                refine_inputs={},
                get_values={},
                grade=0,
                unit_map=unit_map,
                size_map=size_map,
                effect_map=effect_map,
                hide_unrecognized=False
            )
            output = "\n".join(results)
        except Exception as e:
            output = f"⚠️ 錯誤：{e}"

        # 尋找對應的 詞條 欄位，名稱是 part_name-詞條
        target_name = f"{part_name}-詞條"
        for v in self.refine_inputs_ui.values():
            if v.get("note_ui") and v["note_ui"].objectName() == target_name:
                v["note_ui"].setPlainText(output)
                QTimer.singleShot(0, lambda w=v["note_ui"]: self.adjust_textedit_height(w))
                break
        

    def handle_note_text_clicked(self, event, part_name, text_widget_ui ,text_widget):
        '''
        處理詞條文字被點擊的事件
        '''
        self.clear_current_edit()
        self.current_edit_part = f"{part_name} - 詞條"
        self.current_edit_widget = text_widget
        self.current_edit_label.setText(tr("label.current_part_value", value=self.current_edit_part))
        print(f"目前部位：{self.current_edit_part}")
        self.unsync_button.setVisible(True)
        self.apply_to_note_button.setVisible(True)
        self.clear_field_button2.setVisible(True)
        self.unsync_button2.setVisible(True)
        self.apply_equip_button.setVisible(True)
        self.clear_field_button.setVisible(True)

        self.set_edit_lock(part_name, "note")
        for v in self.refine_inputs_ui.values():
            if "note" in v:
                v["note"].setStyleSheet("")
        text_widget_ui.setStyleSheet(
            "background-color: palette(highlight); color: palette(highlighted-text);"
        )

        self.result_output.setPlainText(text_widget.toPlainText())
        self._activate_workspace_page(self.function_tab_page)

        QTextEdit.mousePressEvent(text_widget, event)  # 保留原始點擊事件行為


    def update_function_autocomplete_maps(self):
        """同步下方語法輸入框的 map 補完資料，包含技能清單。"""
        if not hasattr(self, "result_output") or not hasattr(self.result_output, "set_map_registry"):
            return
        self.result_output.set_map_registry({
            "equip_sitetype": equip_sitetype,
            "stat_fields": stat_fields,
            "skill_map": skill_map,
            "skill_map_all": skill_map_all,
            "effect_map": effect_map,
            "element_map": element_map,
            "size_map": size_map,
            "race_map": race_map,
            "unit_map": unit_map,
            "class_map": class_map,
            "weapon_type_map": weapon_type_map,
        })

    def update_function_selector(self):
        was_blocked = self.function_selector.blockSignals(True)
        try:
            self.function_selector.clear()
            for func_name, spec in function_defs.items():
                label = spec.get("desc", func_name)
                self.function_selector.addItem(label, func_name)
            if self.function_selector.count() > 0:
                self.function_selector.setCurrentIndex(0)
        finally:
            self.function_selector.blockSignals(was_blocked)

        # 同步刷新下方語法輸入框的函數補完與 map 參數補完清單
        if hasattr(self, "result_output") and hasattr(self.result_output, "set_function_defs"):
            self.result_output.set_function_defs(function_defs)
            self.update_function_autocomplete_maps()

        if self.function_selector.count() > 0:
            self.on_function_changed()

            
    def _on_damage_visualizer_tab_changed(self, index):
        """切換中間分頁時只啟動可見的視覺化計時及 GRF 索引。"""
        viewer = getattr(self, "damage_visualizer", None)
        if viewer is None:
            return
        if index == getattr(self, "damage_visualizer_tab_index", -1):
            viewer.activate()
            # 延用現有 Core 計算快照，不額外重算角色或技能公式。
            result = getattr(self, "last_core_damage_result", None)
            if result is not None and hasattr(self, "cast_bar"):
                name = self.skill_box.currentText() if hasattr(self, "skill_box") else ""
                viewer.set_calculation(result, self.cast_bar, name)
        else:
            viewer.deactivate()

    def on_tab_changed(self, index, tabs=None):
        tabs = tabs or self.tab_widget
        current_page = tabs.widget(index) if 0 <= index < tabs.count() else None
        if current_page is getattr(self, "function_tab_page", None):
            self.update_function_selector()
            self.update_all_notes_from_functions()  # ⬅️ 加這一行

        tabs.adjustSize()

        QTimer.singleShot(50, tabs, tabs.repaint)

    def update_all_notes_from_functions(self):
        for part_name, widgets in self.refine_inputs_ui.items():
            function_widget = widgets.get("function")
            note_widget = widgets.get("note_ui")
            if not function_widget or not note_widget:
                continue

            lua_code = function_widget.toPlainText()

            try:
                results = parse_lua_effects_with_variables(
                    block_text=lua_code,
                    refine_inputs={},
                    get_values={},
                    grade=0,
                    unit_map=unit_map,
                    size_map=size_map,
                    effect_map=effect_map,
                    hide_unrecognized=False
                )
                output = "\n".join(results)
            except Exception as e:
                output = f"⚠️ 錯誤：{e}"

            self.update_note_widget_with_delay(note_widget, output)


    def clear_global_state(self):#清除全域武器裝備技能等級並預先匯入基礎值
        '''
        清除全域武器裝備技能等級並預先匯入基礎值
        '''
        #print("武器階級：", global_weapon_level_map)
        #print("防具階級：", global_armor_level_map)
        #print("武器類型：", global_weapon_type_map)
        #print("技能：", enabled_skill_levels)
        global_weapon_level_map.clear()
        global_armor_weapon_map.clear()
        global_armor_level_map.clear()
        global_weapon_type_map.clear()
        global_weapon_matk_map.clear()
        global_weapon_atk_map.clear()
        
        
        enabled_skill_levels.clear()
        Use_skill_levels.clear()
       # 你目前已知使用的 slot ID 範圍
        slot_ids = [10, 11, 12, 2, 4, 3, 5, 6, 7, 8,
                    30, 31, 32, 33, 34, 35, 41, 42, 43, 44]

        for slot in slot_ids:
            global_weapon_level_map[slot] = 0
            global_armor_weapon_map[slot] = 0
            global_armor_level_map[slot] = 0
            global_weapon_type_map[slot] = 0
            global_weapon_matk_map[slot] = 0
            global_weapon_atk_map[slot] = 0
        #self.update_combobox()

        #self.display_item_info()
        #self.display_all_effects()
        #self.update_all_notes_from_functions
        #self.replace_custom_calc_content
        #self.on_function_text_changed
        #print("清除完畢：============================")
        #print("武器階級：", global_weapon_level_map)
        #print("防具階級：", global_armor_level_map)
        #print("武器類型：", global_weapon_type_map)
        #print("技能：", enabled_skill_levels)

    def update_dex_int_half_note(self):#素質無詠計算
        """Stage 21.25: Desktop UI wrapper over shared ro_core no-cast Core."""
        raw_effects = getattr(self, "effect_dict_raw", {})
        try:
            base_dex = int(self.input_fields["DEX"].text())
        except Exception:
            base_dex = 0
        try:
            base_int = int(self.input_fields["INT"].text())
        except Exception:
            base_int = 0
        job_id = self.input_fields["JOB"].currentData()
        tjob_bonus = job_dict.get(job_id, {}).get("TJobMaxPoint", [])
        if not self._include_job_stat_bonus():
            tjob_bonus = []
        shared = _core_stage25_calculate_no_cast_from_effects(
            base_dex=base_dex,
            base_int=base_int,
            job_bonus=tjob_bonus,
            effect_dict=raw_effects,
        )
        gap = int(shared["gap"])
        status = "✅" if shared["reached"] else "⚠️ 未達標"
        if shared["reached"]:
            diff_text = f"　（超過：DEX {gap} 或 INT {gap * 2}）"
        else:
            diff_text = f"　（還差：DEX +{shared['needed_dex']} 或 INT +{shared['needed_int']}）"
        self.DEX_INT_265_label.setText(
            f"※素質無詠 {shared['dex_part']} + {shared['int_part']} = {shared['score']} {status}\n{diff_text}"
        )


    def calc_aspd(self,#攻速計算
        wpasdp_data: dict,
        job_id: int,
        agi: float,
        dex: float,
        *,
        # 一般模式用
        weapon_type: int | None = None,
        has_shield: bool = False,

        # 雙刀模式用
        dual_wield: bool = False,
        right_weapon_type: int | None = None,
        left_weapon_type: int | None = None,

        # 類別加成（rate 可傳 0.15 或 15 都可）
        cat1_rate: float = 0.0,
        cat1_flat: float = 0.0,
        cat2_rate: float = 0.0,
        cat2_flat: float = 0.0,

        # 最後四捨五入位數
        round_digits: int = 3,
    ) -> float:
        """
        回傳：套完基礎 ASPD + 類別1 / 類別2 後的 ASPD，
        四捨五入到小數 round_digits 位（ROUND_HALF_UP）。

        實際公式已拆到 ro_core.py；這裡保留原 Desktop 呼叫介面。
        """
        return _core_stage20_calc_aspd(
            wpasdp_data,
            job_id=job_id,
            agi=agi,
            dex=dex,
            weapon_type=weapon_type,
            has_shield=has_shield,
            dual_wield=dual_wield,
            right_weapon_type=right_weapon_type,
            left_weapon_type=left_weapon_type,
            cat1_rate=cat1_rate,
            cat1_flat=cat1_flat,
            cat2_rate=cat2_rate,
            cat2_flat=cat2_flat,
            round_digits=round_digits,
        )


    def safe_update_textbox(self, textbox, text):
        if textbox.toPlainText() == text:
            return

        scrollbar = textbox.verticalScrollBar()
        scroll_pos = scrollbar.value()

        textbox.setPlainText(text)

        scrollbar.setValue(scroll_pos)

    def toggle_equip_text_visibility(self):
        hidden = self.hide_unrecognized_checkbox.isChecked()
        self.equip_text.setVisible(not hidden)
        self.equip_text_label.setVisible(not hidden)
        self.combi_raw_text.setVisible(not hidden)
        
    def refresh_current_item_effect_preview(self, *_):
        """只刷新目前選取裝備的效果解析，不重算整套裝備 / 傷害。"""
        self.display_item_info(refresh_total_effects=False)

    def filter_effects(self, effects: list[str]) -> list[str]:
        return core_filter_effects(
            effects,
            hide_unrecognized=self.hide_unrecognized_checkbox.isChecked(),
            hide_physical=self.hide_physical_checkbox.isChecked(),
            hide_magical=self.hide_magical_checkbox.isChecked(),
        )
    
    def update_skill_food_tab_checked_count(self, *_args):
        """更新「增益技能／料理」分頁標題中的已勾選數量。"""
        page = getattr(self, "skill_food_tab_page", None)
        tab_widget, tab_index = self._workspace_tabs_for_page(page)
        if tab_widget is None or tab_index < 0:
            return

        checked_count = sum(
            1 for checkbox in getattr(self, "skill_checkboxes", {}).values()
            if checkbox.isChecked()
        )
        base_title = tr("tab.buff_skill_food")
        tab_widget.setTabText(tab_index, f"{base_title} ({checked_count})")
        tab_widget.tabBar().schedule_fit()

    def filter_skill_list(self, *_):
        # 搜尋只控制顯示，不改排序或勾選狀態。
        # 以本次清單為範圍，避免清空搜尋欄時連未裝備的專屬技能也一併顯示。
        view = getattr(self, "_buff_view", None)
        if view is None:
            return
        keyword = self.skill_search_bar.text().strip().casefold()
        visible = {name for name in (*view.priority, *view.others)
                   if keyword in self.skill_checkboxes[name].text().casefold()}
        for name, cb in self.skill_checkboxes.items():
            cb.setVisible(name in visible)
        # 分隔線兩側都有符合搜尋的項目時才顯示。
        self._buff_separator.setVisible(not visible.isdisjoint(view.priority)
                                        and not visible.isdisjoint(view.others))

    
    def normalize_effect_key(self, key: str) -> str:
        return core_normalize_effect_key(key)

    def handle_exclusive_toggle(self, checkbox, group, checked):
        """處理 mutually exclusive 但允許取消的行為"""
        if checked:
            # 若這個 checkbox 被勾選，取消同組其他的
            for cb in self.exclusive_groups[group]:
                if cb is not checkbox:
                    cb.blockSignals(True)
                    cb.setChecked(False)
                    cb.blockSignals(False)
        else:
            # 若使用者取消勾選 → 不做任何事（允許取消）
            pass

        # 同組其他項目可能以 blockSignals 取消勾選，因此在此統一刷新數量。
        self.update_skill_food_tab_checked_count()


    def try_extract_effect(self, line: str):
        return core_try_extract_effect(line)
        
    def update_stat_bonus_display(self):
        '''
        素質加成顯示 = 基礎值 + 職業加成 + 裝備加成
        '''
        try:
            job_id = self.input_fields["JOB"].currentData()
            tjob_bonus = job_dict.get(job_id, {}).get("TJobMaxPoint", [])
            if not self._include_job_stat_bonus():
                tjob_bonus = []
            globals()["GetPureJob"] = job_dict.get(job_id, {}).get("GetPureJob", [])
            #print(f"職業系列id: {GetPureJob}")
            stat_names = ["STR", "AGI", "VIT", "INT", "DEX", "LUK", "POW", "STA", "WIS", "SPL", "CON", "CRT"]
            raw_effects = getattr(self, "effect_dict_raw", {})
            base_values = {}
            for stat in stat_names:
                try:
                    base_values[stat] = self.input_fields[stat].text()
                except Exception:
                    base_values[stat] = 0
            stat_breakdown = core_calculate_stat_breakdown(
                base_values=base_values,
                job_bonus=tjob_bonus,
                effect_dict=raw_effects,
            )

            self._project_image_stat_breakdown = stat_breakdown

            for stat in stat_names:
                values = stat_breakdown[stat]
                base = values["base"]
                job = values["job"]
                equip = values["equip"]
                total = values["total"]
                job_equip = values["job_equip"]
                if stat in self.stat_bonus_labels:
                    self.stat_bonus_labels[stat].setFont(QFont("Consolas", 14))
                    if self.job_equip_checkbox.isChecked():
                        self.stat_bonus_labels[stat].setText(f"{base:>3} +{job_equip:>8} = {total:>3}")
                    else:
                        self.stat_bonus_labels[stat].setText(f"{base:>3} +{job:>3} +{equip:>3} = {total:>3}")
        except Exception as e:
            print("顯示職業加成錯誤：", e)


    def calculate_tstat_total_used(self):
        # UI only collects values; the point rule/summing is owned by ro_core.
        values = []
        for tstat in ["POW", "STA", "WIS", "SPL", "CON", "CRT"]:
            try:
                values.append(self.input_fields[tstat].text())
            except Exception:
                values.append(0)
        return core_calculate_tstat_total_used(values)

    def on_result_output_changed(self):
        if isinstance(self.result_output, QTextEdit):
            lua_code = self.result_output.toPlainText()
        else:
            lua_code = self.result_output.text()

        # === get(x) 對應 ===
        get_values = {}
        for stat_id, stat_name in stat_fields.items():
            try:
                get_values[stat_id] = int(self.input_fields[stat_name].text())
            except:
                get_values[stat_id] = 0

        # === refine_inputs: 所有部位 slot ➜ 精煉值 ===
        refine_inputs = {}
        for part_name, info in refine_parts.items():
            slot_id = info.get("slot")
            try:
                refine_inputs[slot_id] = self.refine_inputs_ui[part_name]["refine"].value()
            except:
                refine_inputs[slot_id] = 0

        # === 全域精煉 slot（GetLocation() 用）===
        try:
            current_location_slot = self.global_refine_input()
        except:
            current_location_slot = 0

        # === 全域階級（GetEquipGradeLevel(GetLocation()) 用）===
        try:
            grade = self.global_grade_combo.currentData()
        except:
            grade = 4

        try:
            results = parse_lua_effects_with_variables(
                block_text=lua_code,
                refine_inputs=refine_inputs,
                get_values=get_values,
                grade=grade,
                unit_map=unit_map,
                size_map=size_map,
                effect_map=effect_map,
                current_location_slot=current_location_slot  # ✅ 傳入現在位置 slot
            )
            results = self.filter_effects(results)
            explanation = "\n".join(results)
        except Exception as e:
            explanation = f"⚠️ 錯誤：{e}"

        self.syntax_result_box.setPlainText(explanation)


    def on_function_changed(self):
        map_registry = {#函數對應
            "equip_sitetype": equip_sitetype,
            "stat_fields": stat_fields,
            "skill_map": skill_map,
            "effect_map": effect_map,
        }
        self.skill_search_input.setVisible(False)
        previous_filter = getattr(self, "_function_skill_filter", None)
        if previous_filter is not None:
            self.skill_search_input.textChanged.disconnect(previous_filter)
            self._function_skill_filter = None
        func_name = self.function_selector.currentData()
        spec = function_defs.get(func_name, {})
        self.param_widgets.clear()

        while self.param_layout.count():
            item = self.param_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        row_layout = QHBoxLayout()

        for arg in spec.get("args", []):
            if arg.get("name") in ("無意義", "目標"):
                if arg.get("map") == "unit_map":
                    # 特殊情況：map 是 unit_map → 強制指定 1
                    self.param_widgets.append("1")
                elif "map" in arg and arg["map"].isdigit():
                    # 一般情況：map 本身就是數字字串
                    self.param_widgets.append(arg["map"])
                else:
                    # 其他情況：預設填 0
                    self.param_widgets.append("0")
                continue


            label = QLabel(arg["name"])
            row_layout.addWidget(label)
            if arg.get("type") == "var_select":

                # 🔹 變數名稱
                name_input = QLineEdit()
                name_input.setFixedWidth(100)
                name_input.setPlaceholderText(tr("placeholder.variable_name"))

                # 🔹 等號
                eq_label = QLabel("=")

                # 🔹 dropdown（原本的 map）
                combo = QComboBox()
                combo.setFixedWidth(120)

                value_map = map_registry.get(arg["map"], {})
                for k, v in value_map.items():
                    combo.addItem(v, k)

                # 🔹 排版（重點：dropdown 在 = 後）
                row_layout.addWidget(name_input)
                row_layout.addWidget(eq_label)
                row_layout.addWidget(combo)

                self.param_widgets.append((name_input, combo))
                continue


            if "map" in arg:
                if arg["map"].isdigit():
                    label_value = QLabel(tr("label.fixed_value", value=arg["map"]))
                    label_value.setObjectName("fixed")
                    self.param_widgets.append(arg["map"])
                    row_layout.addWidget(label_value)
                    row_layout.setFixedWidth(150)
                    
                elif arg["map"]:
                    if arg["map"] == "skill_map":
                        # ✅ 技能選單 + 外部搜尋框綁定
                        self.skill_search_input.setVisible(True)
                        combo = QComboBox()
                        combo.setFixedWidth(150)
                        combo.setEditable(False)

                        try:
                            value_map = eval(arg["map"])
                        except Exception:
                            value_map = {}
                            

                        all_items = list(value_map.items())
                        for k, v in all_items:
                            combo.addItem(v, k)

                        def filter_skill_combo():
                            keyword = self.skill_search_input.text().lower().strip()
                            combo.clear()
                            for k, v in all_items:
                                if keyword in v.lower() or keyword in str(k):
                                    combo.addItem(v, k)
                        self._function_skill_filter = filter_skill_combo
                        self.skill_search_input.textChanged.connect(filter_skill_combo)

                        self.param_widgets.append(combo)
                        row_layout.addWidget(combo)

                    else:
                        combo = QComboBox()
                        combo.setFixedWidth(150)
                        try:
                            value_map = eval(arg["map"])

                            if arg["map"] == "effect_map":
                                # 只有 effect_map 時才按名稱排序
                                items = sorted(value_map.items(), key=lambda item: item[1])
                            else:
                                items = value_map.items()

                            for k, v in items:
                                combo.addItem(v, k)

                        except Exception:
                            combo.addItem("（錯誤：找不到 map）", -1)
                        
                        self.param_widgets.append(combo)
                        row_layout.addWidget(combo)
                
            elif arg.get("type") == "value":
                spin = QSpinBox()
                spin.setRange(0, 999)
                spin.setFixedWidth(45)
                spin.setButtonSymbols(QSpinBox.NoButtons)
                spin.wheelEvent = lambda e: None
                self.param_widgets.append(spin)
                row_layout.addWidget(spin)

        row_widget = QWidget()
        row_widget.setLayout(row_layout)
        self.param_layout.addWidget(row_widget, alignment=Qt.AlignRight)


    

    def on_condition_left_activated(self, index):
        """上方條件來源選單選取中文項目後，編輯欄改顯示真正 Lua 語法。"""
        if not hasattr(self, "condition_left_combo"):
            return
        try:
            syntax = self.condition_left_combo.itemData(int(index))
        except Exception:
            syntax = None
        if syntax:
            self.condition_left_combo.setEditText(str(syntax))

    def on_condition_kind_changed(self, *_args):
        """ELSE / END 不需要左右值；IF / ELSEIF 才啟用條件輸入。"""
        if not hasattr(self, "condition_kind_combo"):
            return
        keyword = self.condition_kind_combo.currentData()
        enabled = keyword in ("if", "elseif")
        for widget_name in (
            "condition_left_combo",
            "condition_operator_combo",
            "condition_right_input",
        ):
            widget = getattr(self, widget_name, None)
            if widget is not None:
                widget.setEnabled(enabled)

    def on_generate_condition(self):
        """從上方條件產生器插入 if / elseif / else / end 到同一個語法輸入框。"""
        if not hasattr(self, "result_output"):
            return

        keyword = str(self.condition_kind_combo.currentData() or "").strip().lower()
        if keyword not in CONTROL_FLOW_DEFS:
            return

        condition = ""
        if keyword in ("if", "elseif"):
            left = self.condition_left_combo.currentText().strip()
            op = str(self.condition_operator_combo.currentData() or "").strip()
            right = self.condition_right_input.text().strip()

            if not left:
                left = "條件"

            # 右值可留空，讓進階使用者直接輸入 truthy/falsy 表達式。
            condition = f"{left} {op} {right}".strip() if right else left

        self.result_output.insert_control_block(
            keyword,
            condition if keyword in ("if", "elseif") else "",
        )
        self.result_output.setFocus()

    def on_generate(self):
        func_name = self.function_selector.currentData()

        args = []
        var_defs = []

        for w in self.param_widgets:

            # 🔹 var_select（關鍵新增）
            if isinstance(w, tuple):
                name_input, combo = w

                var_name = name_input.text().strip()
                value = combo.currentData()

                # function 參數還是要保留
                args.append(str(value))

                # 如果有變數名稱 → 產生 assignment
                if var_name:
                    var_defs.append(f"{var_name} = {func_name}({value})")

            elif isinstance(w, QComboBox):
                args.append(str(w.currentData()))

            elif isinstance(w, QSpinBox):
                args.append(str(w.value()))

            elif isinstance(w, str):
                args.append(w)

        # 🔹 如果有變數 → 用變數式
        if var_defs:
            result = "\n".join(var_defs)
        else:
            result = f"{func_name}({', '.join(args)})"

        # ✅ append 到輸出
        existing = self.result_output.toPlainText()
        if existing.strip():
            new_text = existing + "\n" + result
        else:
            new_text = result

        self.result_output.setPlainText(new_text)

        self.result_output.verticalScrollBar().setValue(
            self.result_output.verticalScrollBar().maximum()
        )


    def get_program_update_info(self, show_error=False):
        try:
            local_ver = Version
            remote_ver = read_remote_version_github()
            if not remote_ver:
                raise RuntimeError("GitHub 回傳的 tag_name 為空（可能沒有 release）。")

            self._remote_version = remote_ver
            cmp_result = compare_versions(remote_ver, local_ver)
            return {
                "available": cmp_result > 0,
                "local_ver": str(local_ver),
                "remote_ver": str(remote_ver),
                "cmp_result": cmp_result,
                "release_url": f"https://github.com/z2911902/ROItemSearchApp/releases/tag/{remote_ver}",
            }
        except Exception as e:
            if show_error:
                QMessageBox.warning(self, tr("message.title.program_update_check_failed"), tr("message.program_update_check_failed", error=e))
            return {
                "available": False,
                "error": str(e),
            }


    def recompile(self, program_update_info=None):
        data_folder = os.path.join(get_app_base_dir(), "data")
        program_update_info = program_update_info or {}

        items = build_data_update_items(
            self.should_load_kro_equipment_data(), self.get_update_mode(),
        )

        # 建一次 service 重用：放成 self 屬性，避免被 GC
        if not hasattr(self, "_recompile_service"):
            self._recompile_service = RecompileService(self)

        svc = self._recompile_service

        progress = QProgressDialog(tr("progress.fetching_github_file_info"), tr("button.cancel"), 0, 0, self)
        progress.setWindowTitle(tr("window.please_wait"))
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.show()

        progress.canceled.connect(svc.cancel)

        def on_progress(done, total):
            progress.setLabelText(tr("progress.fetching_file_info", done=done, total=total))

        def on_error(msg):
            progress.close()
            QMessageBox.critical(self, tr("message.title.error"), tr("message.github_info_failed", message=msg))

        def on_finished(files_to_delete):
            progress.close()
            has_program_update = bool(program_update_info.get("available"))
            update_mode = self.get_update_mode()
            dialog_files = apply_data_update_selection_policy(
                files_to_delete,
                update_mode,
            )

            if not files_to_delete and not has_program_update:
                cmp_result = program_update_info.get("cmp_result")
                if cmp_result == 0:
                    QMessageBox.information(
                        self,
                        tr("message.title.already_latest"),
                        tr("message.program_and_data_latest", version=program_update_info.get('local_ver', Version))
                    )
                elif cmp_result == -1:
                    QMessageBox.information(
                        self,
                        tr("message.title.local_version_newer"),
                        tr("message.local_version_newer", local_ver=program_update_info.get('local_ver', Version), remote_ver=program_update_info.get('remote_ver', tr("label.unknown")))
                    )
                else:
                    QMessageBox.information(self, tr("message.title.done"), tr("message.no_data_files_to_delete"))
                return

            dialog = FileSelectionDialog(
                dialog_files,
                data_folder,
                self,
                program_update_info=program_update_info,
                update_mode=update_mode,
            )
            if dialog.exec() != QDialog.Accepted:
                return

            selected_files = dialog.get_selected_files()
            want_program_update = dialog.want_program_update()

            if not selected_files and not want_program_update:
                QMessageBox.information(self, tr("message.title.cancel"), tr("message.no_update_items_selected"))
                return

            try:
                if update_mode == "local_only":
                    for filename in selected_files:
                        path = os.path.join(data_folder, filename)
                        if os.path.exists(path):
                            os.remove(path)
                elif selected_files:
                    queue_online_updates(data_folder, selected_files, svc.remote_blobs)

                if want_program_update:
                    if selected_files:
                        QMessageBox.information(self, tr("message.title.done"), "資料更新已排程，程式更新後會接續處理。")
                    self.do_update(program_update_info.get("remote_ver"))
                    return

                if selected_files:
                    QMessageBox.information(self, tr("message.title.done"), "即將重新啟動並更新資料；線上資料通過雜湊驗證後才會替換原檔。")
                    self._restart_for_data_update = True
                    self.close()
                else:
                    QMessageBox.information(self, tr("message.title.done"), tr("message.no_data_files_to_delete"))
            except Exception as e:
                QMessageBox.critical(self, tr("message.title.error"), tr("message.generic_error", error=str(e)))

        # 避免重複連線：先斷再接（Qt/PySide 允許多次 connect，會重複觸發）
        try:
            svc.progress.disconnect()
            svc.error.disconnect()
            svc.finished.disconnect()
        except Exception:
            pass

        svc.progress.connect(on_progress)
        svc.error.connect(on_error)
        svc.finished.connect(on_finished)

        if self.get_update_mode() == "local_only":
            QTimer.singleShot(0, lambda: on_finished([(name, False) for name, _path in items]))
            return
        svc.start(
            data_folder=data_folder,
            items=items,
            owner="z2911902",
            repo="ROItemSearchApp",
            branch="main",
        )


    def update_total_effect_display(self):
        """只更新總效果文字顯示；不修改 effect_dict_raw，也不觸發傷害重算。"""
        # total_combined_raw 永遠保留完整效果，隱藏物理/魔法只在這裡套用。
        raw_lines = list(getattr(self, "total_combined_raw", []) or [])
        lines = self.filter_effects(raw_lines)

        keyword = self.total_filter_input.text().strip()
        if keyword:
            lines = [line for line in lines if keyword in line]

        self.safe_update_textbox(self.total_effect_text, "\n".join(lines))

    def update_effect_visibility_display(self, *_):
        """隱藏物理/魔法 checkbox 的純顯示刷新，不重新計算任何數值。"""
        self.update_total_effect_display()

        combo_raw = list(getattr(self, "combo_effects_raw", []) or [])
        combo_lines = self.filter_effects(combo_raw)
        self.safe_update_textbox(self.combo_effect_text, "\n".join(combo_lines))
        
    #被動技能給予的狀態
    def apply_skill_buffs_into_effect_dict(self, skillbuff_path, enabled_skill_levels, refine_inputs, get_values, grade):
        def GSklv(skill_id):
            return enabled_skill_levels.get(skill_id, 0)  # 若沒有這個技能，預設回傳 0

        try:
            with open(skillbuff_path, "r", encoding="utf-8") as f:
                content = f.read()
        except Exception as e:
            print(f"❌ 無法讀取 skillbuff.lua：{e}")
            return {}

        effect_dict = {}
        for skill_id, level in enabled_skill_levels.items():
            pattern = rf"\[{skill_id}\]\s*=\s*\{{(.*?)\}}"
            match = re.search(pattern, content, re.DOTALL)
            if not match:
                continue

            block = match.group(1)
            #block = re.sub(rf"GSklv\({skill_id}\)", str(level), block)
            block = re.sub(
                r"GSklv\(\s*(\d+)\s*\)",
                lambda m: str(GSklv(int(m.group(1)))),
                block,
                flags=re.IGNORECASE
            )

            parsed_lines = parse_lua_effects_with_variables(
                block,
                refine_inputs,
                get_values,
                grade,
                unit_map,
                size_map,
                effect_map,
                hide_unrecognized=True
            )
            #print("DEBUG parsed_lines:", parsed_lines)

            skill_name = skill_map.get(skill_id, f"技能ID {skill_id}")
            source_str = f"技能：{skill_name} Lv.{level}"

            for line in parsed_lines:
                # 濾掉 parser 的 debug 行
                if line.startswith(("📌", "✅", "❌")):
                    continue
                # 嘗試匹配格式："S.MATK +5"、"固定詠唱時間 -1.0 秒"
                match = re.match(r"(.+?)\s*([+-]?\d+(?:\.\d+)?)(?:\s*([^\d\s]+))?$", line)
                if not match:
                    continue

                key, val_str, unit = match.groups()
                unit = unit or ""   # ✅ 關鍵：None -> ""
                try:
                    value = float(val_str)
                except:
                    continue

                display_value = int(value) if value.is_integer() else round(value, 1)

                effect_dict.setdefault((key.strip(), unit), []).append((display_value, source_str))

        return effect_dict


    # Stage 6 Core base-stat precompute
    def _sync_core_precompute_context_to_desktop(self, context):
        """Compatibility bridge only; calculation itself now lives in ro_core."""
        stat_names = (
            "STR", "AGI", "VIT", "INT", "DEX", "LUK",
            "POW", "STA", "WIS", "SPL", "CON", "CRT",
        )
        for stat in stat_names:
            globals()[f"base_{stat}"] = context.get(f"base_{stat}", 0)
            globals()[f"job_{stat}"] = context.get(f"job_{stat}", 0)
            globals()[f"base_equip_{stat}"] = context.get(f"base_equip_{stat}", 0)
            globals()[f"equip_{stat}"] = context.get(f"equip_{stat}", 0)
            globals()[f"total_{stat}"] = context.get(f"total_{stat}", 0)
        globals()["skill_focus_AGI"] = context.get("skill_focus_AGI", 0)
        globals()["skill_focus_DEX"] = context.get("skill_focus_DEX", 0)
        globals()["job_idcore"] = context.get("job_idcore", "")
        globals()["GetPureJob"] = context.pure_jobs
        self.base_equip_stats_raw = {
            stat: context.get(f"base_equip_{stat}", 0)
            for stat in stat_names
        }

    def _precompute_base_equipment_stats_for_lua(self):
        """Legacy Desktop method name kept as a thin Core wrapper."""
        request = getattr(self, "last_core_effect_request", None)
        if request is None:
            request = self.build_core_equipment_effect_request()

        context = self._configure_calculation_context(build_desktop_calculation_context())
        data = EquipmentCalculationData(
            parsed_items=self.parsed_items,
            equipment_data=self.equipment_data,
            job_dict=job_dict,
            stat_name_sets=stat_name_sets,
        )
        result = core_precompute_base_equipment_stats(
            request,
            data,
            context=context,
            dependencies=build_desktop_core_dependencies(),
        )
        self._sync_core_precompute_context_to_desktop(context)
        return dict(result.base_equipment_stats)


    # Stage 4 Desktop effect-input snapshot
    # === CORE DEDUP PHASE 4+5: STAGE17 REQUEST/RESULT BRIDGE ===
    @staticmethod
    def _core_int_from_widget(widget, default=0):
        try:
            return int(float(widget.text()))
        except (AttributeError, TypeError, ValueError):
            return default

    def _refresh_auto_attack_element(self, *, force=False):
        if force:
            self._attack_element_auto = True
        box = getattr(self, "attack_element_box", None)
        skill_box = getattr(self, "skill_box", None)
        if box is None or skill_box is None:
            return
        row = skill_map_all.get(skill_box.currentData())
        if not row:
            return
        if not getattr(self, "_attack_element_auto", False):
            return
        slots = getattr(self, "refine_inputs_ui", {})
        def equip_name(part):
            widget = slots.get(part, {}).get("equip")
            return widget.text().strip() if widget is not None else ""
        weapon, projectile, kind = stage17_equipment_attack_elements(
            getattr(self, "parsed_items", {}), getattr(self, "equipment_data", {}),
            equip_name("右手(武器)"), equip_name("投擲物品"))
        element = stage17_resolve_attack_element(row, weapon_element=weapon,
            projectile_element=projectile, projectile_type=kind)
        index = box.findData(element)
        if index >= 0:
            previous = box.blockSignals(True)
            try:
                box.setCurrentIndex(index)
            finally:
                box.blockSignals(previous)

    def build_core_stage17_damage_request(self):
        """Build a Qt-free Stage17 request from the current Desktop snapshot.

        This bridge is intentionally separate from rendering for now: it creates a
        parity result that can be compared with the legacy Desktop path before the
        final cut-over removes the large orchestration block.
        """
        equipment_request = getattr(self, "last_core_effect_request", None)
        effect_result = getattr(self, "last_core_effect_result", None)
        if equipment_request is None or effect_result is None:
            return None

        core_context = self._configure_calculation_context(build_desktop_calculation_context())
        core_skillbuff_text = ""
        skillbuff_path = os.path.join(get_app_base_dir(), "data", "skillbuff.lua")
        try:
            with open(skillbuff_path, "r", encoding="utf-8") as f:
                core_skillbuff_text = f.read()
        except OSError:
            pass

        core_data = EquipmentCalculationData(
            parsed_items=self.parsed_items,
            equipment_data=self.equipment_data,
            job_dict=job_dict,
            stat_name_sets=stat_name_sets,
            skill_entries=all_skill_entries, skill_buffs=self._skill_buffs,
            skillbuff_text=core_skillbuff_text,
            skill_map=skill_map,
            unit_map=unit_map,
            size_map=size_map,
            effect_map=effect_map,
            custom_sort_orders=custom_sort_orders,
        )

        special_checks = getattr(self, "special_checkboxes", {}) or {}

        def special_checked(name):
            widget = special_checks.get(name)
            return bool(widget is not None and widget.isChecked())

        damage = {
            "skill_id": self.skill_box.currentData(),
            "skill_weights": {key: self._core_int_from_widget(widget, 0) for key, widget in self.skill_weight_inputs.items()},
            "skill_level": self._core_int_from_widget(self.skill_LV_input, 1),
            "attack_element": self.attack_element_box.currentData(),
            "formula_override": self.skill_formula_input.text().strip() or None,
            "mhp": globals().get("MHP", 0),
            "msp": globals().get("MSP", 0),
            "mhp_now": globals().get("MHP_NOW", 0),
            "msp_now": globals().get("MSP_NOW", 0),
            "special": {
                "wanzih": special_checked("wanzih_checkbox"),
                "poison_weak": special_checked("poison_weak_checkbox"),
                "magic_poison": special_checked("magic_poison_checkbox"),
                "attribute_seal": special_checked("attribute_seal_checkbox"),
                "sneak_attack": special_checked("sneak_attack_checkbox"),
                "spore_attack": special_checked("SPORE_attack_checkbox"),
                "dark_crow": special_checked("DARKCROW_attack_checkbox"),
                "rush_attack": special_checked("RUSH_attack_checkbox"),
                "oleum_attack": special_checked("OLEUM_attack_checkbox"),
                "lex_aeterna": special_checked("PR_LEXAETERNA_checkbox"),
                "total_srl": self._core_int_from_widget(
                    self.refine_inputs_ui["左手(盾牌)"]["refine"], 0
                ),
            },
            "monster": {
                "size": self.size_box.currentData(),
                "element": self.element_box.currentData(),
                "element_lv": self._core_int_from_widget(self.element_lv_input, 1),
                "race": self.race_box.currentData(),
                "class": self.class_box.currentData(),
                "def": self._core_int_from_widget(self.def_input, 0),
                "defc": self._core_int_from_widget(self.defc_input, 0),
                "res": self._core_int_from_widget(self.res_input, 0),
                "mdef": self._core_int_from_widget(self.mdef_input, 0),
                "mdefc": self._core_int_from_widget(self.mdefc_input, 0),
                "mres": self._core_int_from_widget(self.mres_input, 0),
                # 共用 Core 的物理 CRI 明細必須使用原始怪物 LUK。
                "luk": float(getattr(self, "monster_LUK", 0) or 0),
                "damage_multiplier_percent": float(
                    str(self.damage_reduction_combobox.currentText()).replace("%", "") or 100
                ),
                "betelgeuse_reduction_percent": int(
                    getattr(self, "MD_BETELGEUSE_total", 0) or 0
                ),
            },
        }
        return CoreStage17DamageRequest(
            request=equipment_request,
            data=core_data,
            context=core_context,
            effect_result=effect_result,
            data_dir=os.path.join(get_app_base_dir(), "data"),
            damage=damage,
        )

    def refresh_core_stage17_snapshot(self):
        request = self.build_core_stage17_damage_request()
        self.last_core_damage_request = request
        self.last_core_damage_result = None
        self.last_core_damage_error = None
        if request is None:
            return None
        try:
            result = core_calculate_stage17_damage_request(request)
            self.last_core_damage_result = result
            return result
        except Exception as exc:
            # Shadow parity must never break the existing Desktop render path.
            self.last_core_damage_error = str(exc)
            return None

    # === 多技能連段：重用既有傷害與時間核心，不切換單技能 UI ===
    def open_multi_skill_rotation_window(self):
        """Keep one separate non-modal window for the whole app; no new module or tab."""
        if not getattr(self, '_workspace_startup_ready', False):
            QMessageBox.information(self, '尚未完成載入', '請先完成角色與技能資料載入，再開啟多技能視窗。')
            return
        if getattr(self, 'rotation_window', None) is None:
            self.rotation_window = MultiSkillRotationWindow(self)
            self.rotation_widget = self.rotation_window.simulator
        self.rotation_widget.refresh_from_host()
        self.rotation_window.show()
        self.rotation_window.raise_()
        self.rotation_window.activateWindow()

    def rotation_skill_catalog(self, job_only=False):
        """多技能候選清單：一般依目前職業，全文搜尋時可查全部技能。"""
        job_box = getattr(self, "input_fields", {}).get("JOB")
        job_id = job_box.currentData() if job_box is not None else None
        return build_rotation_catalog(skill_map_all, job_dict, job_id,
                                      job_only=bool(job_only))

    def rotation_search_skills(self, query):
        """跨所有已載入技能搜尋名稱、Code 或技能 ID。"""
        return search_rotation_catalog(self.rotation_skill_catalog(job_only=False),
                                       skill_map_all, query)

    def rotation_element_catalog(self):
        """提供技能各自的攻擊屬性覆寫選項（沿用原本屬性清單）。"""
        return [(index, element_map[index]) for index in range(10) if index in element_map]

    def rotation_skill_attribute(self, skill_id):
        """Skill's original element and current main-screen override, read-only."""
        info = skill_map_all.get(int(skill_id), {}) or {}
        raw = info.get("element")
        try:
            element_id = int(float(raw))
            original = str(element_map.get(element_id, f"未知({element_id})"))
        except (ValueError, TypeError, OverflowError):
            element_id = None
            original = "未設定"
        effective = original
        if hasattr(self, "skill_box") and self.skill_box.currentData() == int(skill_id):
            selected = self.attack_element_box.currentData()
            effective = str(element_map.get(selected, original))
        return {"original_id": element_id, "original": original, "effective": effective}

    def rotation_current_skill(self):
        """目前單技能選擇僅用於新增預設列；不會被連段改動。"""
        if not hasattr(self, "skill_box"):
            return None, 1
        skill_id = self.skill_box.currentData()
        level = self._core_int_from_widget(self.skill_LV_input, 1)
        return skill_id, max(1, level)

    def rotation_aspd_interval_ms(self):
        """與現有 CastBarWidget.set_aspd 轉換一致。"""
        return getattr(getattr(self, "cast_bar", None), "_aspd_ms", None)

    def rotation_character_motion(self, gender):
        """Read local ACT metadata for the selected character's default outfit."""
        if not hasattr(self, '_rotation_motion_records'):
            path = Path(get_app_base_dir()) / 'data' / 'character_action_frames.json'
            try:
                payload = json.loads(path.read_text(encoding='utf-8'))
                self._rotation_motion_records = payload['files']
            except (OSError, ValueError, KeyError, TypeError):
                self._rotation_motion_records = []
        job_box = getattr(self, 'input_fields', {}).get('JOB')
        job_id = job_box.currentData() if job_box is not None else None
        job_key = job_dict.get(job_id, {}).get('id_jobneme')
        return rotation_motion_reference(job_key, gender, self._rotation_motion_records)

    def rotation_skill_timing(self, skill_id: int, level: int):
        """直接使用 Stage21.24 時間核心及目前裝備、DEX、INT。"""
        try:
            info = skill_map_all.get(skill_id, {})
            skill_name = info.get("Name") or skill_map.get(skill_id)
            if not skill_name:
                return {"available": False, "error": "找不到技能名稱"}
            raw = _core_stage24_calculate_skill_timing_from_effects(
                skill_name=str(skill_name),
                skill_map_all=skill_map_all,
                lua_text=getattr(self, "lua_text", ""),
                skill_level=int(level),
                effect_dict=getattr(self, "effect_dict_raw", {}) or {},
                total_dex=globals().get("total_DEX", 0),
                total_int=globals().get("total_INT", 0),
            )
            if not raw.get("available"):
                return {"available": False,
                        "error": f"時間資料不可用 ({raw.get('error_code', 'unknown')})"}
            runtime = raw["desktop_runtime"]
            result = {"available": True}
            for key, source_key in (("cast_ms", "cast_total_ms"),
                                    ("gcd_ms", "global_post_ms"),
                                    ("cooldown_ms", "cooldown_ms")):
                value = int(runtime[source_key])
                if value < 0:
                    raise ValueError(f"{source_key} 為負值")
                result[key] = value
            return result
        except Exception as exc:
            return {"available": False, "error": str(exc)}

    def rotation_skill_damage(self, skill_id: int, level: int, element_override=None):
        """每個技能各建立 Stage17 request；沿用目前角色與目標快照。"""
        base = self.build_core_stage17_damage_request()
        if base is None:
            return {"available": False, "error": "角色效果尚未完成計算；請先在傷害試算頁計算。"}
        # copy only the outgoing damage options; shared character/equipment/target
        # state remains read-only. No Qt controls are touched.
        data = dict(base.damage)
        data["monster"] = dict(base.damage.get("monster", {}) or {})
        data["special"] = dict(base.damage.get("special", {}) or {})
        data["skill_id"] = int(skill_id)
        data["skill_level"] = int(level)

        # 其他技能不能沿用目前單技能的自訂公式，否則會錯套公式。
        current_id = self.skill_box.currentData()
        if skill_id != current_id:
            data["formula_override"] = None
            data["attack_element"] = None  # use this skill's automatic equipment-aware default
        if element_override is not None:
            data["attack_element"] = int(element_override)
        try:
            request = CoreStage17DamageRequest(
                request=base.request,
                data=base.data,
                context=base.context,
                effect_result=base.effect_result,
                data_dir=base.data_dir,
                damage=data,
            )
            result = core_calculate_stage17_damage_request(request)
            payload = result.to_dict() if hasattr(result, "to_dict") else dict(result)
            if payload.get("total_damage") is None:
                raise ValueError("Stage17 未回傳 total_damage，無法使用正確的技能總傷害。")
            damage = float(payload["total_damage"])
            min_damage = payload.get("total_damage_min")
            if min_damage is None:
                min_damage = damage
            return {"available": True, "damage": damage, "min_damage": float(min_damage)}
        except Exception as exc:
            return {"available": False, "error": f"技能 {skill_id} Lv.{level}：{exc}"}

    # === CORE DEDUP PHASE 6: PARITY-GATED CORE RENDER ===
    @staticmethod
    def _format_core_stage17_value(value, digits=None):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return str(value)
        if digits is not None:
            return f"{number:.{int(digits)}f}"
        if number.is_integer():
            return f"{int(number):,}"
        return f"{number:,.2f}".rstrip("0").rstrip(".")

    def build_core_stage17_output_lines(self, core_result, extra_lines=None):
        """Translate the Qt-free Core result into the existing Desktop text contract."""
        raw = core_result.to_dict() if hasattr(core_result, "to_dict") else dict(core_result or {})
        skill = dict(raw.get("skill", {}) or {})
        display = dict(raw.get("display", {}) or {})
        breakdown = dict(raw.get("breakdown", {}) or {})
        segments = [dict(item) for item in (raw.get("segments", []) or []) if isinstance(item, dict)]
        warnings = list(raw.get("warnings", []) or [])

        if not segments:
            raise ValueError("Core Stage17 result has no renderable segments")

        skill_name = str(skill.get("name", "") or "")
        attack_type = str(skill.get("attack_type", "") or "")
        critical_display = float(display.get("critical_hit", 0) or 0) > 0
        decay_hits = int(display.get("decay_hits", 0) or 0)
        lines = [f"使用技能: {skill_name}"]

        def fmt_damage(min_value, max_value):
            min_value = int(min_value or 0)
            max_value = int(max_value or 0)
            if critical_display:
                return f"{max_value:,}"
            return f"{min_value:,} ~ {max_value:,}"

        if attack_type == "shield":
            lines.append("")
            lines.append(f"護盾可抵擋傷害: {self._format_core_stage17_value(segments[0].get('skill_result', 0))}")
            lines.append("")
        else:
            combo_split = len(segments) == 2 and str(segments[1].get("label", "")) == "combo (均分)"
            if combo_split:
                main = segments[0]
                combo = segments[1]
                main_element = element_map.get(main.get("user_attack_element"), main.get("user_attack_element"))
                combo_element = element_map.get(combo.get("user_attack_element"), combo.get("user_attack_element"))
                lines.append(f"[{main_element}] ==================主技能總傷害===========================")
                lines.append(f"單次傷害:     {fmt_damage(main.get('damage_by_hit_min'), main.get('damage_by_hit'))}")
                lines.append(f"打擊次數:     {int(main.get('times', 1) or 1)} 次")
                lines.append(f"主技能總傷害: {fmt_damage(main.get('total_damage_min'), main.get('total_damage'))}")
                lines.append(f"[{combo_element}] ===============COMBO 技能（均分）========================")
                lines.append(f"單次傷害(COMBO): {fmt_damage(combo.get('damage_by_hit_min'), combo.get('damage_by_hit'))}")
                lines.append(f"打擊次數(COMBO): {int(combo.get('times', 1) or 1)} 次")
                lines.append(f"總傷害(COMBO):   {fmt_damage(combo.get('total_damage_min'), combo.get('total_damage'))}")
                lines.append("")
                lines.append(f"總傷害:  {fmt_damage(raw.get('total_damage_min'), raw.get('total_damage'))}")
            elif len(segments) > 1:
                attack_element = skill.get("attack_element")
                element_name = element_map.get(attack_element, attack_element)
                lines.append(f"[{element_name}] ===========以下總傷害數值（共 {len(segments)} 次）====================")
                for idx, item in enumerate(segments, start=1):
                    lines.append(
                        f"第 {idx}/{len(segments)} 次傷害: "
                        f"{fmt_damage(item.get('total_damage_min'), item.get('total_damage'))}"
                    )
                lines.append(f"總傷害:  {fmt_damage(raw.get('total_damage_min'), raw.get('total_damage'))}")
            else:
                item = segments[0]
                attack_element = item.get("user_attack_element", skill.get("attack_element"))
                element_name = element_map.get(attack_element, attack_element)
                lines.append(f"[{element_name}] =================以下總傷害數值===========================")
                lines.append(f"單次傷害: {fmt_damage(item.get('damage_by_hit_min'), item.get('damage_by_hit'))}")
                lines.append(f"打擊次數: {int(item.get('times', 1) or 1)} 次")
                lines.append(f"總傷害:   {fmt_damage(item.get('total_damage_min'), item.get('total_damage'))}")

            if decay_hits > 1:
                avg_damage = int(int(raw.get("total_damage", 0) or 0) / decay_hits)
                lines.append(f"遞增/減段數: {decay_hits} 段")
                lines.append(f"平均每段傷害: {avg_damage:,}")

            rows = list(breakdown.get("rows", []) or [])
            if rows:
                lines.append("=========================以下各增傷數值===========================")
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    label = str(row.get("label", row.get("key", "")) or "")
                    value = self._format_core_stage17_value(row.get("value", 0), row.get("digits"))
                    unit = str(row.get("unit", "") or "")
                    lines.append(f"{label}: {value}{unit}")
                lines.append("==================================================================")

        lines.append(f"技能等級: {int(skill.get('level', 0) or 0)}")
        if extra_lines:
            lines.extend(list(extra_lines))
        for warning in warnings:
            lines.append(f"⚠ Core: {warning}")
        return lines

    def render_core_stage17_result(self, core_result, *, extra_lines=None):
        lines = self.build_core_stage17_output_lines(core_result, extra_lines=extra_lines)
        raw = core_result.to_dict() if hasattr(core_result, "to_dict") else dict(core_result or {})
        segments = list(raw.get("segments", []) or [])
        if segments:
            self.skill_formula_result_input.setText(
                f"{self._format_core_stage17_value(segments[0].get('skill_result', 0))} %"
            )
        final_output = lines
        if self.auto_compare_checkbox.isChecked():
            compared_output = self.compare_with_base(current_lines=lines, render=False)
            if compared_output is not None:
                final_output = compared_output
        self.custom_calc_box.setHtml(self.generate_highlighted_html(final_output))
        return final_output

    def _build_trigger_tab(self):
        from ro_core import ATTACK_TRIGGER_FILENAME as FILENAME, read_attack_triggers as read_triggers

        self.trigger_page = QWidget()
        layout = QVBoxLayout(self.trigger_page)
        self.trigger_notice = QLabel(self)
        self.trigger_notice.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.trigger_notice.setTextFormat(Qt.PlainText)
        self.trigger_notice.setMargin(9)
        self.trigger_notice.setStyleSheet(
            "QLabel { background: palette(window); color: palette(window-text); "
            "border: 1px solid palette(highlight); border-radius: 6px; }")
        self.trigger_notice.hide()
        self.trigger_notice_timer = QTimer(self.trigger_notice)
        self.trigger_notice_timer.setSingleShot(True)
        self.trigger_notice_timer.timeout.connect(self.trigger_notice.hide)
        self.trigger_search = QLineEdit()
        self.trigger_search.setPlaceholderText("搜尋物品、部位、技能、條件或能力")
        self.trigger_search.textChanged.connect(self._filter_trigger_list)
        layout.addWidget(self.trigger_search)
        self.trigger_hint = QLabel()
        self.trigger_hint.setWordWrap(True)
        layout.addWidget(self.trigger_hint)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        panel = QWidget()
        sections = QVBoxLayout(panel)
        sections.setAlignment(Qt.AlignTop)
        sections.setContentsMargins(6, 6, 6, 6)
        self.trigger_list = QVBoxLayout()
        self.trigger_list.setAlignment(Qt.AlignTop)
        sections.addLayout(self.trigger_list)
        self._passive_trigger_rows = ()
        self.passive_trigger_section = QWidget()
        passive = QVBoxLayout(self.passive_trigger_section)
        passive.setContentsMargins(0, 0, 0, 0)
        separator = QFrame()
        separator.setFrameShape(QFrame.HLine)
        separator.setFrameShadow(QFrame.Sunken)
        passive.addWidget(separator)
        passive.addWidget(QLabel("<b>被動觸發</b>"))
        self.passive_trigger_text = QLabel()
        self.passive_trigger_text.setTextFormat(Qt.PlainText)
        self.passive_trigger_text.setWordWrap(True)
        self.passive_trigger_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        passive.addWidget(self.passive_trigger_text)
        self.passive_trigger_section.hide()
        sections.addWidget(self.passive_trigger_section)
        scroll.setWidget(panel)
        layout.addWidget(scroll, 1)
        self.trigger_checks = {}
        self._active_attack_triggers = {}
        self._trigger_loadout = None
        try:
            self._trigger_rows = read_triggers(
                (Path(get_app_base_dir()) / "data" / FILENAME).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self._trigger_rows = {}
            self.trigger_hint.setText(f"無法載入 {FILENAME}，請檢查資料檔。")
            self.trigger_hint.setToolTip(str(exc))
        return self.trigger_page

    def _filter_trigger_list(self, *_):
        keyword = self.trigger_search.text().strip().casefold()
        for box, text, calls in self.trigger_checks.values():
            box.setVisible(keyword in text)
        rows = [row for row in self._passive_trigger_rows
                if keyword in "被動觸發" or keyword in row.casefold()]
        self.passive_trigger_text.setText("\n\n".join(rows))
        self.passive_trigger_section.setVisible(bool(rows))

    def _set_passive_triggers(self, effects):
        rows = tuple(effects)
        if rows == self._passive_trigger_rows:
            return
        self._passive_trigger_rows = rows
        self._filter_trigger_list()
        self._update_trigger_count()

    def _collect_project_triggers(self):
        items = getattr(self, "parsed_items", {})
        ids = {items[i]["name"]: i for i in getattr(self, "_trigger_rows", {}) if i in items}
        return [
            {"part": part, "position": pos, "item_id": ids[name], "source": source}
            for (part, pos, name, source, _), (box, _, _) in getattr(self, "trigger_checks", {}).items()
            if box.isChecked() and name in ids
        ]

    def _resolve_project_triggers(self, saved):
        """分頁還原和多裝備比對均只採用本機定義的公式與搭配條件。"""
        from ro_core import item_attack_triggers

        selected = {}
        for entry in saved if isinstance(saved, list) else ():
            if not isinstance(entry, dict):
                continue
            part, pos, item_id = entry.get("part"), entry.get("position"), entry.get("item_id")
            if not isinstance(part, str) or part not in self.refine_inputs_ui:
                continue
            if type(pos) is not int or not 0 <= pos <= len(self.refine_inputs_ui[part].get("cards", [])):
                continue
            if type(item_id) is not int or item_id not in self.parsed_items:
                continue
            name = self.parsed_items[item_id]["name"]
            for source, groups, calls in item_attack_triggers(self._trigger_rows, self.parsed_items, item_id):
                if source == entry.get("source"):
                    selected.setdefault((part, pos, name, source, groups), calls)
        return selected

    def _restore_project_triggers(self, saved):
        """Discard the previous tab's rows even when both loadouts are identical."""
        self.trigger_notice_timer.stop()
        self.trigger_notice.hide()
        self.trigger_search.clear()
        self._trigger_loadout = None
        self._active_attack_triggers.clear()
        self._set_passive_triggers(())
        self.trigger_checks.clear()
        while self.trigger_list.count():
            box = self.trigger_list.takeAt(0).widget()
            box.hide()
            box.deleteLater()
        if not self._trigger_rows or not hasattr(self, "parsed_items"):
            self._update_trigger_count()
            return

        for key, calls in self._resolve_project_triggers(saved).items():
            part, pos, name, source, _ = key
            box = TriggerCheckBox()
            box.missingClicked.connect(self._show_missing_trigger_items)
            location = f"{part} 卡槽 {pos}" if pos else part
            text = f"【{location}】{name}　" + " ".join(source.splitlines())
            box.setText(text.replace("&", "&&"))
            box.setChecked(True)
            box.toggled.connect(self._trigger_selection_changed)
            self.trigger_list.addWidget(box)
            self.trigger_checks[key] = (box, text.casefold(), calls)
        # Reconcile immediately, before a fast tab switch can snapshot stale selections.
        self.build_core_equipment_effect_request()

    def _trigger_selection_changed(self, *_):
        box = self.sender()
        if isinstance(box, TriggerCheckBox) and not box.isChecked() and box.reason:
            if box.unequipped:
                key = next(k for k, row in self.trigger_checks.items() if row[0] is box)
                self.trigger_checks.pop(key)
                self.trigger_list.removeWidget(box)
                box.hide()
                box.deleteLater()
            else:
                box.update_trigger_status()
                box.setEnabled(False)
        self._sync_trigger_selection()
        self.trigger_total_effect_update()

    def _sync_trigger_selection(self):
        self._active_attack_triggers = {
            key: calls for key, (box, text, calls) in self.trigger_checks.items()
            if box.isEnabled() and box.isChecked() and not box.reason
        }
        self._update_trigger_count()

    def _update_trigger_count(self):
        tabs, index = self._workspace_tabs_for_page(self.trigger_page)
        if tabs is not None:
            count = len(self._active_attack_triggers) + len(self._passive_trigger_rows)
            tabs.setTabText(index, f"觸發能力 ({count})")
            tabs.tabBar().schedule_fit()

    def _show_trigger_notice(self, removed, added, lost_sets, restored_sets):
        tabs, index = self._workspace_tabs_for_page(self.trigger_page)
        if tabs is None or not tabs.isVisible():
            return
        notice = self.trigger_notice
        width = max(1, min(tabs.width(), self.width()) - 40)
        lines = []
        for action, keys, suffix in (("移除", removed, "（已卸除）"),
                                     ("停用", lost_sets, "（未達成套裝）"),
                                     ("新增", added, ""), ("恢復", restored_sets, "")):
            for part, position, name, source, _ in keys:
                location = f"{part} 卡槽 {position}" if position else part
                text = f"{action}　【{location}】{name}　" + " ".join(source.splitlines())
                available = width - notice.fontMetrics().horizontalAdvance(suffix)
                line = notice.fontMetrics().elidedText(text, Qt.ElideRight, max(0, available))
                lines.append(line + suffix)
        self._display_trigger_notice(tabs, "\n".join(lines))

    def _show_missing_trigger_items(self, message):
        tabs, _ = self._workspace_tabs_for_page(self.trigger_page)
        if tabs is not None and tabs.isVisible():
            self._display_trigger_notice(tabs, message, wrap=True)

    def _display_trigger_notice(self, tabs, message, wrap=False):
        notice = self.trigger_notice
        notice.setWordWrap(wrap)
        notice.setMaximumWidth(max(1, min(tabs.width(), self.width()) - 16))
        notice.setText(message)
        notice.adjustSize()
        anchor = tabs.mapTo(self, tabs.rect().bottomLeft() + QPoint(tabs.width() // 2, -10))
        x = max(0, min(anchor.x() - notice.width() // 2, self.width() - notice.width()))
        y = max(0, anchor.y() - notice.height())
        notice.move(x, y)
        notice.show()
        notice.raise_()
        self.trigger_notice_timer.start(4000)

    def _refresh_trigger_list(self, slots, refine_inputs):
        from html import escape
        from ro_core import equipped_attack_triggers as equipped_triggers, missing_trigger_items as missing_items

        signature = [(s.part_name, s.equip_name, tuple(s.cards), s.grade,
                      refine_inputs.get(s.slot_id)) for s in slots]
        if signature == self._trigger_loadout or not self._trigger_rows:
            return
        initial = self._trigger_loadout is None
        self._trigger_loadout = signature
        previous = self.trigger_checks
        self.trigger_checks = {}
        current = dict(equipped_triggers(self._trigger_rows, self.parsed_items, slots))
        # Match exact slots first so identical cards keep independent check states.
        moved = {}
        for old_key in previous:
            if old_key not in current:
                moved.setdefault(old_key[2:], []).append(old_key)
        added = []
        lost_sets = []
        restored_sets = []
        parts = {s.part_name: s for s in slots}
        for index, (key, calls) in enumerate(current.items()):
            part, position, name, source, groups = key
            slot = parts[part]
            location = f"{part} 卡槽 {position}" if position else part
            effects = parse_lua_effects_with_variables(
                calls, refine_inputs, {}, slot.grade, unit_map, size_map, effect_map,
                current_location_slot=slot.slot_id) if calls else []
            prior = previous.pop(key, None)
            if prior is None and moved.get(key[2:]):
                prior = previous.pop(moved[key[2:]].pop(0))
            if prior is None:
                box = TriggerCheckBox()
                box.missingClicked.connect(self._show_missing_trigger_items)
                box.toggled.connect(self._trigger_selection_changed)
            else:
                box = prior[0]
            title = f"【{location}】{name}"
            box.setText((title + "　" + " ".join(source.splitlines())).replace("&", "&&"))
            missing = missing_items(groups, slots)
            box.missing_message = f"【{name}】尚缺搭配　{'、'.join(missing)}" if missing else ""
            if prior is None or box.unequipped:
                added.append(key)
            elif missing and not box.missing_set:
                lost_sets.append(key)
            elif not missing and box.missing_set:
                restored_sets.append(key)
            box.unequipped = False
            box.missing_set = bool(missing)
            box.update_trigger_status()
            usable = not missing and any(not line.startswith(("❌", "✅", "📌")) for line in effects)
            box.setEnabled(usable or (box.missing_set and box.isChecked()))
            detail = [f"<b>{escape(title)}</b>"]
            if groups:
                requirement = " 或 ".join("、".join(group) for group in groups)
                detail.append(escape("尚缺搭配　" + "、".join(missing) if missing else "搭配已齊　" + requirement))
            if not usable:
                detail.append("目前未套用")
            summary = "、".join(effects) if effects else "無可套用數值"
            detail.extend(["<b>觸發內容</b>", escape(source).replace("\n", "<br>"), "<b>能力效果</b>"])
            detail.extend(escape(line) for line in effects or [summary])
            box.setToolTip("<qt>" + "<br>".join(detail) + "</qt>")
            if self.trigger_list.indexOf(box) != index:
                self.trigger_list.insertWidget(index, box)
            self.trigger_checks[key] = (box, (title + source + summary + str(groups)).casefold(), calls)
        removed = []
        for key, row in previous.items():
            box = row[0]
            if not box.unequipped:
                removed.append(key)
            if box.isChecked():
                missing = [key[2], *missing_items(key[4], slots)]
                box.missing_message = "缺少物品　" + "、".join(missing)
                if not box.unequipped:
                    box.unequipped = True
                    box.update_trigger_status()
                    box.setEnabled(True)
                    box.setToolTip("<qt>已卸除，未計入效果。取消勾選即可移除此列。<br>" +
                                   escape(key[2]) + "<br>" + escape(key[3]) + "</qt>")
                self.trigger_checks[key] = row
                continue
            self.trigger_list.removeWidget(box)
            box.hide()
            box.deleteLater()
        if not initial and (removed or added or lost_sets or restored_sets):
            self._show_trigger_notice(removed, added, lost_sets, restored_sets)
        self.trigger_hint.setText(
            "滑鼠移至選項可查看完整內容。缺裝時點選文字可查看缺少的物品。劃線或灰色項目不計入效果。"
            if self.trigger_checks else "攻擊觸發可在此勾選。被動觸發會依「增益技能／料理」的勾選與目前裝備自動顯示。")
        self._filter_trigger_list()
        self._sync_trigger_selection()

    def build_core_equipment_effect_request(self, get_values=None, refine_inputs=None):
        """Snapshot Qt controls into a Qt-free request object.

        Stage 4 records this request for parity/debugging.  The existing
        display_all_effects traversal remains in Desktop for now; Stage 5 can
        make Core consume this request without changing the request shape.
        """
        if get_values is None:
            get_values = {}
            for gid, label in stat_fields.items():
                widget = self.input_fields[label]
                if isinstance(widget, QComboBox):
                    get_values[gid] = widget.currentData()
                else:
                    try:
                        get_values[gid] = int(widget.text())
                    except (TypeError, ValueError):
                        get_values[gid] = 0

        if refine_inputs is None:
            refine_inputs = {}
            for label, info in refine_parts.items():
                slot_id = info["slot"]
                try:
                    refine_inputs[slot_id] = int(self.input_fields[label].text())
                except (TypeError, ValueError):
                    refine_inputs[slot_id] = 0

        slots = []
        for part_name, ui in self.refine_inputs_ui.items():
            slots.append(
                EquipmentSlotInput(
                    part_name=part_name,
                    slot_id=refine_parts[part_name]["slot"],
                    equip_name=ui["equip"].text().strip(),
                    grade=self.input_fields[f"{part_name}_階級"].currentIndex(),
                    cards=[card.text().strip() for card in ui.get("cards", [])],
                    note=(ui["note"].toPlainText().strip() if "note" in ui else ""),
                )
            )

        if hasattr(self, "trigger_page") and hasattr(self, "parsed_items"):
            self._refresh_trigger_list(slots, refine_inputs)
            if self._active_attack_triggers:
                from ro_core import apply_attack_trigger_selection
                apply_attack_trigger_selection(slots, self._active_attack_triggers)

        enabled_skill_names = [
            name
            for name, checkbox in self.skill_checkboxes.items()
            if checkbox.isChecked()
        ]

        return EquipmentEffectRequest(
            get_values=dict(get_values),
            refine_inputs=dict(refine_inputs),
            slots=slots,
            enabled_skill_names=enabled_skill_names,
            hide_unrecognized=self.hide_unrecognized_checkbox.isChecked(),
            # 「隱藏物理 / 隱藏魔法」只屬於 UI 顯示，不得進入計算 request。
            hide_physical=False,
            hide_magical=False,
            show_source=self.show_combo_source_checkbox.isChecked(),
            sort_mode=self.sort_mode_combo.currentText(),
            ignore_slot_restrictions=self._force_all_items_enabled(),
        )

    def _equipment_calculation_data(self):
        # Read shared game tables only; per-calculation mutable state lives in context.
        with open(os.path.join("data", "skillbuff.lua"), "r", encoding="utf-8") as handle:
            skillbuff_text = handle.read()
        return EquipmentCalculationData(
            parsed_items=self.parsed_items, equipment_data=self.equipment_data,
            job_dict=job_dict, stat_name_sets=stat_name_sets,
            skill_entries=all_skill_entries, skillbuff_text=skillbuff_text,
            skill_buffs=self._skill_buffs,
            skill_map=skill_map, unit_map=unit_map, size_map=size_map,
            effect_map=effect_map, custom_sort_orders=custom_sort_orders,
        )

    def display_all_effects(self):
        '''
        顯示所有部位的效果
        '''
        # Stage 4: pure combo-text parsing lives in ro_core.py
        extract_combi_ids = core_extract_combi_ids
        extract_combo_items = core_extract_combo_items


        get_values = {}
        for gid, label in stat_fields.items():
            widget = self.input_fields[label]
            if isinstance(widget, QComboBox):
                get_values[gid] = widget.currentData()
            else:
                try:
                    get_values[gid] = int(widget.text())
                except ValueError:
                    get_values[gid] = 0

        # 🔁 等所有 stat 欄位都建立後，再註冊 textChanged
        if (
            hasattr(self, "_update_stat_point_callback")
            and not getattr(self, "_stat_point_signals_connected", False)
        ):
            for attr in [
                "STR", "AGI", "VIT", "INT", "DEX", "LUK",
                "POW", "STA", "WIS", "SPL", "CON", "CRT",
                "BaseLv"
            ]:
                self.input_fields[attr].editingFinished.connect(
                    self._update_stat_point_callback
                )

            self._stat_point_signals_connected = True

        # 要更新顯示可以執行，但不要重複 connect
        if hasattr(self, "_update_stat_point_callback"):
            self._update_stat_point_callback()


        refine_inputs = {}

        for label, info in refine_parts.items():
            slot_id = info["slot"]
            try:
                refine_inputs[slot_id] = int(self.input_fields[label].text())
            except:
                refine_inputs[slot_id] = 0

        # Stage 4: keep a Qt-free snapshot for parity tests / future API calculator.
        self.last_core_effect_request = self.build_core_equipment_effect_request(
            get_values=get_values,
            refine_inputs=refine_inputs,
        )

        # Stage 5 Desktop -> Core equipment calculator
        # Keep the existing precompute on Desktop for now because it still reads
        # Qt controls / job UI. The actual equipment traversal below is Core-only.
        core_context = self._configure_calculation_context(build_desktop_calculation_context())
        core_dependencies = build_desktop_core_dependencies()

        prepared = getattr(self, "_ready_equipment_calculation", None)
        self._ready_equipment_calculation = None
        if prepared is not None and prepared.request == self.last_core_effect_request:
            core_context = prepared.context
            core_result = prepared.result
            # Publish the isolated worker's maps only after accepting its result.
            for target, source in (
                (enabled_skill_levels, core_context.enabled_skill_levels),
                (Use_skill_levels, core_context.used_skill_levels),
                (global_weapon_level_map, core_context.weapon_level_map),
                (global_armor_level_map, core_context.armor_level_map),
                (global_weapon_type_map, core_context.weapon_type_map),
                (global_armor_weapon_map, core_context.armor_weapon_map),
                (global_weapon_atk_map, core_context.weapon_atk_map),
                (global_weapon_matk_map, core_context.weapon_matk_map),
                (slot_item_id_map, core_context.slot_item_id_map),
            ):
                target.clear()
                target.update(source)
            function_defs.update(prepared.dependencies.function_defs)
        else:
            core_result = core_calculate_equipment_effects(
                self.last_core_effect_request, self._equipment_calculation_data(),
                context=core_context, dependencies=core_dependencies,
            )
        self.last_core_effect_result = core_result
        # 畫面和效果解析使用同一次計算的裝備、卡片、精煉及階級，避免換裝後兩邊條件不同。
        self.refresh_skill_list(core_result.buff_view)
        self._set_passive_triggers(core_result.passive_trigger_effects)
        self._sync_core_precompute_context_to_desktop(core_context)
        # Core request 的 hide_physical / hide_magical 固定為 False，
        # 因此這裡拿到的是完整計算資料。
        combined = list(core_result.combined_lines)
        combo_effects_all = list(core_result.combo_lines)
        effect_dict = core_result.legacy_effect_dict

        # raw 永遠保留完整內容；checkbox 只控制 textbox 顯示。
        self.total_combined_raw = combined
        self.combo_effects_raw = combo_effects_all

        # 不論隱藏選項如何，都記錄完整 effect_dict 給後續計算。
        self.effect_dict_raw = effect_dict

        self.update_effect_visibility_display()
        self.update_stat_bonus_display()
        #運算

        #self.replace_custom_calc_content()

    def set_part_visible(self, part_name, visible: bool):
        ui = self.refine_inputs_ui.get(part_name)
        if not ui:
            return

        # 隱藏時順便清空該部位
        if not visible:
            equip = ui.get("equip")
            if equip:
                equip.clear()

            refine = ui.get("refine")
            if refine:
                refine.setText("0")

            grade = ui.get("grade")
            if grade:
                grade.setCurrentIndex(0)

            for card in ui.get("cards", []):
                card.clear()

            note = ui.get("note")
            if note:
                note.clear()

            note_ui = ui.get("note_ui")
            if note_ui:
                note_ui.clear()


        container = ui.get("container")
        if container:
            container.setVisible(visible)

    def weapon_type_ui_control(self):
        '''
        根據武器類型控制相關 UI 的顯示與隱藏
        '''
        weapon_class = global_weapon_type_map.get(4, 0)
        #print(f"weapon_class:{weapon_class}")
        if weapon_class in STAGE21_BLOCK_LEFT_WEAPON_TYPES:                        
            previous = self.build_core_equipment_effect_request()
            self.set_part_visible("左手(盾牌)", False)
            if previous != self.build_core_equipment_effect_request():
                self.clear_global_state()
                self.display_all_effects()
            #self.display_all_effects()
        else:
            self.set_part_visible("左手(盾牌)", True)

        

    def _sync_rune_grade_limit(self):
        ui = getattr(self, "refine_inputs_ui", {}).get("符文石碑", {})
        equip, combo = ui.get("equip"), ui.get("grade")
        if equip is None or combo is None:
            return
        name = equip.text().strip()
        item = next((entry for entry in getattr(self, "parsed_items", {}).values()
                     if entry.get("is_rune_monument") and name in (entry.get("name"), entry.get("base_name"))), {})
        maximum = max(0, min(6, int(item.get("rune_max_groups", 6))))
        current = int(combo.currentText()) if combo.currentText().isdigit() else 0
        selected = min(current, maximum)
        options = [str(number) for number in range(maximum + 1)]
        blocked = combo.blockSignals(True)
        try:
            if [combo.itemText(index) for index in range(combo.count())] != options:
                combo.clear()
                combo.addItems(options)
            combo.setCurrentIndex(selected)
        finally:
            combo.blockSignals(blocked)
        field = getattr(self, "input_fields", {}).get("石碑開啟格數")
        if field is not None:
            blocked = field.blockSignals(True)
            field.setText(str(selected))
            field.blockSignals(blocked)

    def trigger_total_effect_update(self, *_):
        """使用者有修改時，只排程重算，不立刻阻塞 UI。"""

        if not getattr(self, "_workspace_startup_ready", False):
            return

        # 完整計算期間，內部 setText/setCurrentIndex 產生的 signal 不再排第二輪。
        if getattr(self, "_calc_running", False):
            return

        self._calculation_revision = getattr(self, "_calculation_revision", 0) + 1
        self._background_calculation_pending = True
        if hasattr(self, "calc_status_label"):
            self.calc_status_label.setText("● 正在更新計算結果…")

        # 重新 start = debounce；短時間有多個 signal 時，只算最後一次。
        self._calc_timer.start()

    def _start_background_equipment_update(self):
        if (not getattr(self, "_workspace_startup_ready", False)
                or not hasattr(self, "equipment_data")):
            return
        if getattr(self, "_equipment_worker", None) is not None:
            # Keep just one pending update while the current snapshot is evaluated.
            return
        try:
            self._sync_rune_grade_limit()
            request = self.build_core_equipment_effect_request()
            context = copy.deepcopy(self._configure_calculation_context(
                build_desktop_calculation_context()))
            context.variables["target_element"] = self.element_box.currentData()
            dependencies = build_desktop_core_dependencies()
            dependencies = CoreDependencies(
                values=dependencies.values,
                function_defs=copy.deepcopy(dependencies.function_defs),
            )
            worker = EquipmentCalculationWorker(
                request, self._equipment_calculation_data(), context, dependencies,
                getattr(self, "_calculation_revision", 0), self,
            )
            self._equipment_worker = worker
            self._background_calculation_pending = False
            worker.finished.connect(self._finish_background_equipment_update)
            worker.start()
        except Exception as exc:
            self._show_background_calculation_error(str(exc) or type(exc).__name__)

    def _show_background_calculation_error(self, reason):
        self._pending_save_compare_base = False
        if hasattr(self, "calc_status_label"):
            self.calc_status_label.setText("⚠ 計算失敗")
            self.calc_status_label.set_error_message(reason)

    def _finish_background_equipment_update(self):
        worker = self._equipment_worker
        self._equipment_worker = None
        worker.deleteLater()
        if getattr(self, "_waiting_for_update_cancel", False):
            return
        if worker.revision != getattr(self, "_calculation_revision", 0):
            if getattr(self, "_background_calculation_pending", False):
                self._calc_timer.start()
            return
        if worker.error is not None:
            self._show_background_calculation_error(worker.error)
            return
        try:
            # Also detect edits that have not emitted editingFinished yet.
            if worker.request != self.build_core_equipment_effect_request():
                self.trigger_total_effect_update()
                return
            self._ready_equipment_calculation = worker
            self._perform_total_effect_update()
        except Exception as exc:
            self._show_background_calculation_error(str(exc) or type(exc).__name__)
        finally:
            self._ready_equipment_calculation = None


    def _perform_total_effect_update(self):
        # 背景載入未完成時，不允許計算依賴的 equipment_data 被讀取。
        if (not (getattr(self, "_workspace_startup_ready", False)
                 or getattr(self, "_startup_initializing", False))
                or not hasattr(self, "equipment_data")):
            return False
        if getattr(self, "_calc_running", False):
            return

        # Explicit synchronous callers (startup, PNG export) supersede background work.
        self._calculation_revision = getattr(self, "_calculation_revision", 0) + 1
        self._background_calculation_pending = False
        if "符文石碑" in getattr(self, "refine_inputs_ui", {}):
            self._sync_rune_grade_limit()
        self._calc_running = True
        try:
            globals()["target_element"] = self.element_box.currentData()

            if getattr(self, "_attack_element_auto", False):
                self._refresh_auto_attack_element()

            self.display_all_effects()
            #self.display_item_info()
            self.weapon_type_ui_control()

            # 先準備 HP/SP 所需數值，省去原本第一輪完整傷害計算。
            self.replace_custom_calc_content(
                render_output=False,
                force_recalc=True,
                prepare_status_only=True,
            )

            self.update_dex_int_half_note()

            # 更新 HP / SP
            self.jobsphp_display()

            # 第二輪：所有資料確定後才輸出，而且只輸出這一次。
            self.replace_custom_calc_content(
                render_output=True,
                force_recalc=True,
            )

            self.update_total_effect_display()

            # 原裝備／目標改動後，舊的連段傷害與時間軸必須標記失效。
            if getattr(self, "rotation_widget", None) is not None:
                self.rotation_widget.refresh_from_host()

            if hasattr(self, "calc_status_label"):
                self.calc_status_label.setText("✓ 已更新")
                self.calc_status_label.setToolTip("")
                self.calc_status_label.set_error_message("")

            # 等待計算完成後儲存比較基準
            if getattr(self, "_pending_save_compare_base", False):
                self._pending_save_compare_base = False
                self._save_compare_base_after_calc()

            # 只有完整計算順利結束後才提交一次復原歷史。
            self._track_workspace_history()
            if getattr(self, "_startup_initializing", False):
                # Lua parsing registers the available functions during this
                # first calculation, after the initial tab restoration.
                self.update_function_selector()
            return True

        except Exception as exc:
            if hasattr(self, "calc_status_label"):
                self.calc_status_label.setText("⚠ 計算失敗")
                reason = str(exc).strip() or f"{type(exc).__name__}（未提供錯誤訊息）"
                self.calc_status_label.set_error_message(reason)
            self._pending_save_compare_base = False
            raise
        finally:
            self._calc_running = False
        
        
        


    def parse_equipment_blocks(self, content):
        # 保留既有 method 介面，實際解析改由 Desktop/Web 共用 Core 執行。
        return core_parse_equipment_blocks(content)


    @staticmethod
    def _prefix_combiitem_ids(content: str, prefix):
        """只替 Combiitem 套裝 ID 加上字首，不修改一般 Item ID。"""
        if prefix is None:
            return content

        prefix_text = str(prefix).strip()
        if not prefix_text:
            return content
        if not prefix_text.isdigit():
            raise ValueError("combiitem_id_prefix 必須是整數或只包含數字的字串")

        # Item 區塊內的 Combiitem = { 2000000001, ... }
        # 這種清單本身不含巢狀大括號，因此不會誤吃最外層 Combiitem = { ... } 表。
        inline_pattern = re.compile(
            r"(\bCombiitem\s*=\s*\{)([^{}]*)(\})",
            re.DOTALL,
        )

        def replace_inline_list(match):
            head, body, tail = match.groups()

            def replace_id(id_match):
                return prefix_text + id_match.group(1)

            body = re.sub(r"(?<![\w.])(\d+)(?![\w.])", replace_id, body)
            return head + body + tail

        content = inline_pattern.sub(replace_inline_list, content)

        # 最外層 Combiitem 表中的 [2000000001] = { ... }。
        # 只處理該表第一層的鍵，避免改到 Item = { ... } 或函式內其他數字。
        section_pattern = re.compile(r"(?m)^Combiitem\s*=\s*\{")
        section_match = section_pattern.search(content)
        if not section_match:
            return content

        open_brace = content.find("{", section_match.start(), section_match.end())
        if open_brace < 0:
            return content

        chars = list(content)
        replacements = []
        depth = 0
        i = open_brace + 1
        quote = None
        line_comment = False
        block_comment = False

        while i < len(content):
            ch = content[i]
            nxt = content[i + 1] if i + 1 < len(content) else ""

            if line_comment:
                if ch == "\n":
                    line_comment = False
                i += 1
                continue

            if block_comment:
                if ch == "]" and nxt == "]":
                    block_comment = False
                    i += 2
                else:
                    i += 1
                continue

            if quote:
                if ch == "\\":
                    i += 2
                    continue
                if ch == quote:
                    quote = None
                i += 1
                continue

            if ch == "-" and nxt == "-":
                if content[i + 2:i + 4] == "[[":
                    block_comment = True
                    i += 4
                else:
                    line_comment = True
                    i += 2
                continue

            if ch in ("'", '"'):
                quote = ch
                i += 1
                continue

            if ch == "{":
                depth += 1
                i += 1
                continue

            if ch == "}":
                if depth == 0:
                    break
                depth -= 1
                i += 1
                continue

            if depth == 0 and ch == "[":
                key_match = re.match(r"\[(\d+)\]\s*=\s*\{", content[i:])
                if key_match:
                    number_start = i + 1
                    number_end = number_start + len(key_match.group(1))
                    replacements.append((number_start, number_end, prefix_text + key_match.group(1)))

            i += 1

        for start, end, replacement in reversed(replacements):
            chars[start:end] = replacement

        return "".join(chars)


    def load_equipment_incremental(
        self,
        equipment_lua_path: str,
        *,
        overwrite: bool = True,
        combiitem_id_prefix=None,
    ):
        # 確保舊資料存在
        if not hasattr(self, "equipment_data") or self.equipment_data is None:
            self.equipment_data = {}

        with open(equipment_lua_path, "r", encoding="utf-8") as f:
            content = f.read()

        content = self._prefix_combiitem_ids(
            content,
            combiitem_id_prefix,
        )
        prefix_text = "" if combiitem_id_prefix is None else str(combiitem_id_prefix).strip()
        if prefix_text:
            print(f"🔢 Combiitem ID 已加上字首 {prefix_text}")

        new_blocks = self.parse_equipment_blocks(content)

        added = 0
        updated = 0
        skipped = 0

        for item_id, block in new_blocks.items():
            current = item_id + 1
            if (item_id >= 1000 and current % 1000 == 0):
                print(f"  → 處理中 {item_id+1} 筆", end="\r")
            if item_id not in self.equipment_data:
                self.equipment_data[item_id] = block
                added += 1
            else:
                if overwrite:
                    if self.equipment_data[item_id] != block:
                        self.equipment_data[item_id] = block
                        updated += 1
                    else:
                        skipped += 1
                else:
                    skipped += 1

        print(f"✅ 增量更新完成：新增 {added} / 更新 {updated} / 跳過 {skipped} / 總計 {len(self.equipment_data)}")
        return {"added": added, "updated": updated, "skipped": skipped, "total": len(self.equipment_data)}


    def _present_update_notes_when_ready(self, dialog, present):
        """關閉確認進行時暫緩公告，避免與確認視窗爭奪前景。"""
        if dialog is None:
            return
        if getattr(self, "_workspace_closing", False):
            dialog.close()
        elif getattr(self, "_close_confirmation_active", False):
            if not hasattr(self, "_deferred_update_notes"):
                self._deferred_update_notes = []
            self._deferred_update_notes.append((dialog, present))
        else:
            present(dialog)

    def _finish_close_confirmation(self, closing):
        self._workspace_closing = closing
        self._close_confirmation_active = False
        deferred = getattr(self, "_deferred_update_notes", [])
        self._deferred_update_notes = []
        for dialog, present in deferred:
            if closing:
                dialog.close()
            else:
                QTimer.singleShot(
                    0, lambda d=dialog, callback=present:
                    self._present_update_notes_when_ready(d, callback)
                )
        for dialog in QApplication.topLevelWidgets():
            if (dialog.objectName() == "updateNotesDialog" and
                    getattr(dialog, "_notes_owner", None) is self and dialog.isVisible()):
                if closing:
                    dialog.close()
                else:
                    dialog._schedule_keep_in_front()

    def closeEvent(self, event):
        download = getattr(self, "_program_update_download_window", None)
        update_tasks = [getattr(getattr(self, "_damage_score_dialog", None), "worker", None),
                        getattr(self, "_equipment_worker", None),
                        getattr(self, "_program_update_metadata_worker", None),
                        download.worker if download is not None else None]
        for task in update_tasks:
            if task is not None and task.isRunning():
                event.ignore()
                if not getattr(self, "_waiting_for_update_cancel", False):
                    self._waiting_for_update_cancel = True

                    def resume_close():
                        self._waiting_for_update_cancel = False
                        self.close()

                    task.finished.connect(resume_close)
                    if hasattr(task, "cancel"):
                        task.cancel()
                    else:
                        task.requestInterruption()
                return
        if getattr(self, "_close_confirmation_active", False):
            event.ignore()
            return
        self._close_confirmation_active = True
        restarting = getattr(self, "_restart_for_data_update", False)
        if restarting or getattr(self, "_skip_close_confirm", False):
            self._restart_for_data_update = False
            try:
                self._persist_workspace_session()
                self.save_config()
            except Exception as exc:
                QMessageBox.warning(self, "工作空間儲存失敗", str(exc))
                self._finish_close_confirmation(False)
                event.ignore()
                return
            if restarting:
                try:
                    _launch_after_data_update()
                except OSError as exc:
                    self._finish_close_confirmation(False)
                    event.ignore()
                    QMessageBox.critical(
                        self, "無法重新啟動",
                        f"資料更新仍待處理，原視窗已保留。可關閉程式後手動重新開啟。\n"
                        f"啟動程式：{sys.executable}\n工作目錄：{get_app_base_dir()}\n{exc}",
                    )
                    return
                # Independent tool windows may otherwise keep the old app alive.
                QTimer.singleShot(0, QApplication.instance().quit)
            self._finish_close_confirmation(True)
            event.accept()
            return

        if confirm_action(
            self,
            "確認關閉",
            "確定要關閉應用程式嗎？工作空間與未儲存修改會保存至暫存，下次啟動時還原；不會覆寫原始專案 JSON。",
        ):
            compare_window = getattr(self, "multi_compare_window", None)
            if compare_window is not None:
                try:
                    compare_window.close()
                except Exception:
                    pass
            try:
                self._persist_workspace_session()
            except Exception as exc:
                QMessageBox.warning(self, "工作空間儲存失敗", str(exc))
                self._finish_close_confirmation(False)
                event.ignore()
                return
            # 同時保存三欄寬度、分頁位置與目前選中的分頁。
            self.save_config()
            self._finish_close_confirmation(True)
            event.accept()
        else:
            self._finish_close_confirmation(False)
            event.ignore()

    def restart_app(self):
        """Save the current workspace, then start a fresh application process."""
        try:
            _launch_after_data_update()
        except OSError as exc:
            QMessageBox.critical(
                self, "無法重新啟動",
                f"無法啟動新的程式程序，原視窗仍會保留。\n"
                f"啟動程式：{sys.executable}\n工作目錄：{get_app_base_dir()}\n{exc}",
            )
            return
        self._skip_close_confirm = True
        self.close()
    
    def apply_character_build(self, build):
        if not isinstance(build, CoreCharacterBuild):
            build = CoreCharacterBuild.from_dict(build)
        references = build.values
        build = build.resolve_ids(self.parsed_items, skill_map)
        # A project is a complete configuration, not a patch over the previous
        # project. Older/partial files must clear fields they do not contain.
        saved_data = CoreCharacterBuild.from_dict(self._blank_workspace_snapshot()).to_legacy_dict()
        saved_data.update(build.to_legacy_dict())
        # Restore user inputs even when their calculation is invalid. Slot
        # validation belongs to calculation, never to loading/saving a project.
        # 先驗證職業，避免復原失敗後所有 widget signal 被永久封鎖。
        job_value = saved_data.get("JOB")
        if job_value is not None and str(job_value).strip() and "JOB" in self.input_fields:
            job_combo = self.input_fields["JOB"]
            found = job_combo.findText(str(job_value)) >= 0 or any(
                str(job_combo.itemData(i)) == str(job_value)
                for i in range(job_combo.count())
            )
            if not found:
                raise ValueError(f"專案職業無法對應已載入職業清單：{job_value!r}")
        self._native_v3 = references.get("_native_v3")
        self.last_character_build = build
        # 🔹 暫停所有 widget 的 signal
        for widget in self.findChildren(QWidget):
            widget.blockSignals(True)


        # input_fields 的 QComboBox 或 QLineEdit
        for key, val in saved_data.items():
            if key in self.input_fields:
                field = self.input_fields[key]
                if isinstance(field, QComboBox):
                    index = field.findText(str(val))
                    if key == "寵物蛋_階級" and val in PET_GRADES:
                        index = PET_GRADES.index(val)
                    if index < 0 and key == "JOB":
                        # 兼容舊專案以職業 ID 儲存的情況。
                        for job_index in range(field.count()):
                            if str(field.itemData(job_index)) == str(val):
                                index = job_index
                                break
                    if index >= 0:
                        field.setCurrentIndex(index)
                    else:
                        field.setCurrentIndex(0)
                else:
                    field.setText(str(val))

        # 裝備與卡片欄位
        for part, info in self.refine_inputs_ui.items():
            equip_key = f"{part}_equip"
            if equip_key in saved_data:
                self._set_item_field(info["equip"], saved_data[equip_key], references.get(equip_key))
            for i in range(4):
                card_key = f"{part}_card{i+1}"
                if card_key in saved_data:
                    self._set_item_field(info["cards"][i], saved_data[card_key], references.get(card_key))

        #怪物相關欄位
        self.size_box.setCurrentIndex(saved_data.get("size", 0))
        self.element_box.setCurrentIndex(saved_data.get("element", 0))
        self.race_box.setCurrentIndex(saved_data.get("race", 0))
        self.class_box.setCurrentIndex(saved_data.get("class", 0))
        self.def_input.setText(saved_data.get("def", "0"))
        self.defc_input.setText(saved_data.get("defc", "0"))
        self.res_input.setText(saved_data.get("res", "0"))
        self.mdef_input.setText(saved_data.get("mdef", "0"))
        self.mdefc_input.setText(saved_data.get("mdefc", "0"))
        self.mres_input.setText(saved_data.get("mres", "0"))
        self.monster_luk_input.setText(str(saved_data.get("monster_luk", "0")))
        self.monster_LUK = int(self.monster_luk_input.text() or 0)
        self.element_lv_input.setText(saved_data.get("element_lv", "1"))
        
        # 🔹 恢復 signal
        for widget in self.findChildren(QWidget):
            widget.blockSignals(False)

        if hasattr(self, "trigger_page"):
            self._restore_project_triggers(build.combat_state.get("attack_trigger_selections", []))

        # 批次載入時 textChanged 被暫停，這裡補做各洞位附魔按鈕刷新。
        for part_name, info in self.refine_inputs_ui.items():
            self._update_enchant_button_for_part(part_name, info["equip"].text())
            self._update_lapine_upgrade_button_for_part(part_name, info["equip"].text())

        self.clear_global_state()
        # ===== 依 JSON buff 自動勾選技能/料理 =====
        # 即使沒有舊版 buff 欄位也要套用，避免沿用上一份角色資料的勾選狀態。
        self.apply_buff_to_skill_checkboxes(saved_data.get("buff", ""), build.combat_state)

        # 輸入空白並清空技能強制更新
        self.skill_filter_input.setText(" ")
        self.skill_filter_input.clear()
        # 技能欄位
        if "skill_name" in saved_data:
            saved_skill_name = str(saved_data.get("skill_name") or "").strip()
            index = self.skill_box.findText(saved_skill_name)

            # JSON 可能儲存的是透過搜尋選到的「非目前職業預設清單」技能。
            # 清空搜尋後該技能不一定存在於 skill_box；此時直接從完整 skill_map 補回，
            # 避免讀檔/多裝備比對還原時悄悄落到第一個技能。
            if index == -1 and saved_skill_name:
                for skill_id, display_name in skill_map.items():
                    if str(display_name) == saved_skill_name:
                        self.skill_box.addItem(display_name, skill_id)
                        index = self.skill_box.count() - 1
                        break

            if index != -1:
                self.skill_box.setCurrentIndex(index)
        # note 欄位最後處理
        for part, info in self.refine_inputs_ui.items():
            note_key = f"{part}_note"
            if note_key in saved_data and "note" in info:
                info["note"].setPlainText(saved_data[note_key])
        self.apply_character_combat_state(build)

    def load_saved_inputs(self, filename="saved_inputs.json"):
        if not os.path.exists(filename):
            return
        with open(filename, "r", encoding="utf-8") as f:
            raw_saved_data = json.load(f)
        build = CoreCharacterBuild.from_dict(raw_saved_data)
        self.apply_character_build(build)

        
    def _preset_path(self, part, name, *, writing=False):
        if os.path.basename(name) != name:
            raise ValueError("無效的預設名稱")
        path = os.path.join(self.preset_folder, f"{BUILD_SLOT_IDS[part]}_{name}.json")
        if writing or os.path.isfile(path):
            return path
        return os.path.join(self.preset_folder, f"{part}_{name}.json")

    def save_preset(self, part):
        info = self.refine_inputs_ui[part]
        name = info["preset_input"].text().strip()
        if not name:
            QMessageBox.warning(self, tr("message.title.error"), tr("message.enter_save_name"))
            return
        data = {
            "equip": self._field_reference(info["equip"]),
            "cards": [self._field_reference(c) for c in info["cards"]],
            "note": info["note"].toPlainText(),
            "refine": info["refine"].text(),
            "grade": info["grade"].currentText()
        }

        try:
            path = self._preset_path(part, name, writing=True)
            if needs_format_confirmation(path, preset=True) and not confirm_action(
                self, "確認覆蓋舊版預設",
                f"確定要覆蓋「{os.path.basename(path)}」嗎？\n確認後將以新的 Rust 部位預設格式儲存，舊版程式可能無法開啟。",
                action="覆蓋並儲存",
            ):
                return
            if part == "寵物蛋":
                data["grade"] = info["grade"].currentIndex()
            self._atomic_json_write(path, self._build_storage().preset(part, data))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "儲存部位預設失敗", str(exc))
            return
        
        # 儲存成功後清空名稱輸入欄位
        info["preset_input"].clear()
        
        self.refresh_presets(part)

    def load_preset(self, part, preset_name):
        info = self.refine_inputs_ui[part]

        # 直接用對話框選到的 preset_name，而不是 combo.currentText()
        name = preset_name
        if not name:
            return

        path = self._preset_path(part, name)
        if not os.path.exists(path):
            return

        # 確認是否覆蓋
        if info["equip"].text() or any(c.text() for c in info["cards"]) or info["note"].toPlainText():
            section = info.get("container", info["equip"])
            visible_rect = None
            if "container" in info:
                self.equip_scroll.ensureWidgetVisible(section, 0, 4)
                viewport = self.equip_scroll.viewport()
                visible_rect = viewport.rect().translated(section.mapFrom(viewport, QPoint()))
            if not confirm_action(
                self, "覆蓋確認",
                f"目前 {part} 已有資料，確定要覆蓋？",
                anchor=section, rect=visible_rect, connector_widget=info.get("manage_btn"),
            ):
                return

        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                raw = json.load(f)
            data = read_build_preset(part, raw, self.parsed_items)
            raw = data["_refs"]
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            QMessageBox.warning(self, "讀取部位預設失敗", str(exc))
            return

        candidate = {f"{part}_equip": data.get("equip", "")}
        candidate.update({f"{part}_card{i + 1}": name
                          for i, name in enumerate(data.get("cards", []))})
        errors = self._iteminfo_project_errors(candidate)
        if errors:
            QMessageBox.warning(self, "裝備部位不符", "\n".join(errors))
            return

        info["preset_input"].setText(preset_name)#讀取檔名傳入名稱
        
        self._set_item_field(info["equip"], data["equip"], raw.get("equip"))
        for i, item_id in enumerate((raw.get("cards", []) + [""] * 4)[:4]):
            self._set_item_field(info["cards"][i], data["cards"][i], item_id)
        info["note"].setPlainText(data.get("note", ""))

        # ✅ 這些也是保留
        info["refine"].setText(data.get("refine", "0"))
        grade = data.get("grade", "N")
        index = PET_GRADES.index(grade) if part == "寵物蛋" and grade in PET_GRADES else info["grade"].findText(grade)
        if index >= 0:
            info["grade"].setCurrentIndex(index)

        #self.display_item_info()
        self.trigger_total_effect_update()

    def delete_preset(self, part, name):
        if not name:
            return

        path = self._preset_path(part, name)
        if os.path.exists(path):
            os.remove(path)

        # 刪掉後刷新一下清單（現在只是回傳清單，不會更新 combo）
        self.refresh_presets(part)


    def refresh_presets(self, part):
        files = os.listdir(self.preset_folder)
        names = {
            f[len(prefix):-5]
            for prefix in (f"{BUILD_SLOT_IDS[part]}_", f"{part}_")
            for f in files if f.startswith(prefix) and f.endswith(".json")
        }
        return sorted(names)

    def open_save_manager(self, part_name):
        save_list = self.refresh_presets(part_name)
        dialog = SaveManagerDialog(part_name, save_list, self.delete_preset, self)

        # 取得按鈕的螢幕座標
        button = self.refine_inputs_ui[part_name]["manage_btn"]
        global_pos = button.mapToGlobal(QPoint(0, 0))

        # 預設：放在按鈕右側
        x = global_pos.x() + button.width() + 10
        y = global_pos.y()

        # 取得母視窗範圍（相對螢幕的座標）
        parent_geom = self.geometry()
        parent_x, parent_y = parent_geom.x(), parent_geom.y()
        parent_width, parent_height = parent_geom.width(), parent_geom.height()

        # 對話框大小（已固定 300x400）
        dialog_width, dialog_height = dialog.width(), dialog.height()

        # ✅ 限制在母視窗範圍內
        if x + dialog_width > parent_x + parent_width:
            x = global_pos.x() - dialog_width - 50
        if y + dialog_height > parent_y + parent_height:
            y = parent_y + parent_height - dialog_height - 50
        if y < parent_y:  # 不要超出上邊界
            y = parent_y + 10

        # 移動到最終位置
        dialog.move(x, y)

        if dialog.exec():
            selected = dialog.selected_save
            if selected:
                self.load_preset(part_name, selected)


    def _iteminfo_selection_error(self, part_name, field_type, item_name, *, item_id=None, strict=False, equipment_name=None):
        """Validate original iteminfo data, independent of translated UI text."""
        if self._force_all_items_enabled():
            return ""
        name = str(item_name or "").strip()
        if not name:
            return ""
        parsed = getattr(self, "parsed_items", {}) or {}
        signature = (id(parsed), len(parsed))
        if getattr(self, "_iteminfo_name_index_signature", None) != signature:
            by_name = {}
            for item in parsed.values():
                by_name.setdefault(str(item.get("name", "")).strip(), []).append(item)
            self._iteminfo_name_index = by_name
            self._iteminfo_name_index_signature = signature
        selected = parsed.get(item_id)
        items = ([selected] if selected and str(selected.get("name", "")).strip() == name
                 else self._iteminfo_name_index.get(name, []))
        if not items:
            name_error = iteminfo_name_slot_error(name, part_name, field_type)
            if name_error is not None:
                return name_error
            if strict and field_type == "裝備" and part_name not in ("符文石碑", "寵物蛋", "技能"):
                return f"找不到「{name}」的 iteminfo 部位資料。"
            return ""
        if equipment_name is None:
            equip_input = self.refine_inputs_ui.get(part_name, {}).get("equip")
            equipment_name = equip_input.text().strip() if equip_input is not None else ""
        equipped_item = next(iter(self._iteminfo_name_index.get(str(equipment_name).strip(), ())), None)
        for item in items:
            error = iteminfo_slot_error(item, part_name, field_type, strict=strict, equipped_item=equipped_item)
            if error:
                return error
        return ""

    def _iteminfo_project_errors(self, saved_data):
        errors = []
        for part_name in self.refine_inputs_ui:
            selections = [("裝備", saved_data.get(f"{part_name}_equip", ""))]
            selections.extend((f"卡片{i}", saved_data.get(f"{part_name}_card{i}", ""))
                              for i in range(1, 5))
            for field_type, name in selections:
                error = self._iteminfo_selection_error(
                    part_name, field_type, name,
                    equipment_name=saved_data.get(f"{part_name}_equip", ""),
                )
                if error:
                    errors.append(f"{part_name}／{field_type}「{name}」：{error}")
        return errors

    def apply_selected_equip(self):

        if not self.current_edit_part:
            print("❌ 沒有選擇編輯部位")
            return

        selected_item = self.name_field.text().strip()
        if not selected_item:
            print("⚠️ 沒有選擇要套用的裝備")
            return

        part_name, field_type = self.current_edit_part.split(" - ")

        if part_name not in self.refine_inputs_ui:
            print(f"❌ 無法辨識部位：{part_name}")
            return

        ui = self.refine_inputs_ui[part_name]

        error = self._iteminfo_selection_error(
            part_name, field_type, selected_item,
            item_id=self.result_box.currentData(), strict=True,
        )
        if error:
            QMessageBox.warning(self, "裝備部位不符", f"{part_name}／{field_type}「{selected_item}」：{error}")
            return

        if field_type == "裝備":
            if part_name in ("飾品左", "飾品右"):
                for pos, edit in enumerate(ui.get("cards", ()), 1):
                    reason = self._iteminfo_selection_error(
                        part_name, f"卡片{pos}", edit.text(), equipment_name=selected_item)
                    if reason:
                        QMessageBox.warning(self, "飾品與卡片不相容", f"第 {pos} 洞「{edit.text()}」{reason}")
                        return
            self._set_item_field(ui["equip"], selected_item, self.result_box.currentData())
        elif field_type.startswith("卡片"):
            try:
                card_index = int(field_type[-1]) - 1
                if 0 <= card_index < 4:
                    self._set_item_field(ui["cards"][card_index], selected_item, self.result_box.currentData())
                else:
                    print(f"❌ 卡片編號錯誤：{field_type}")
            except ValueError:
                print(f"❌ 無法解析卡片編號：{field_type}")
        else:
            print(f"❌ 不支援欄位類型：{field_type}")
            return
        

        # 計算統一由按鈕既有的 trigger_total_effect_update 排程處理。

    def apply_result_to_note(self):

        if not self.current_edit_part:
            print("❌ 沒有選擇編輯部位")
            return

        part_name, field_type = self.current_edit_part.split(" - ")
        print(f"目前部位:{part_name} 位置:{field_type}")
        if field_type != "詞條":
            print("⚠️ 當前非詞條欄 ，無法套用語法")
            return

        if part_name not in self.refine_inputs_ui:
            print(f"❌ 無法辨識部位：{part_name}")
            return

        note_widget = self.refine_inputs_ui[part_name].get("note")
        if note_widget:
            new_text = self.result_output.toPlainText().strip()
            note_widget.setPlainText(new_text)
            print(f"✅ 已將語法套用至「{part_name}」詞條欄")
        else:
            print(f"❌ 找不到 {part_name} 的詞條欄位")
        
        # 計算統一由按鈕既有的 trigger_total_effect_update 排程處理。


    def clear_selected_field(self):
        if not self.current_edit_part:
            print("❌ 沒有選擇編輯欄位")
            return

        part_name, field_type = self.current_edit_part.split(" - ")

        if part_name not in self.refine_inputs_ui:
            print(f"❌ 找不到部位：{part_name}")
            return

        ui = self.refine_inputs_ui[part_name]

        if field_type == "裝備":
            ui["equip"].clear()

        elif field_type.startswith("卡片"):
            try:
                idx = int(field_type[-1]) - 1
                if 0 <= idx < 4:
                    ui["cards"][idx].clear()
                else:
                    print("❌ 卡片欄位編號超出範圍")
            except ValueError:
                print("❌ 卡片欄位解析失敗")

        elif field_type == "詞條":
            if "note" in ui:
                ui["note"].clear()
            else:
                print(f"❌ 找不到詞條欄位於：{part_name}")

        else:
            print(f"❌ 不支援的欄位類型：{field_type}")
            return

        self.display_item_info()

        if field_type == "詞條":
            self.result_output.clear()


    # === CORE DEDUP PHASE 12+13+14: BUILD CALCULATOR DESKTOP ADAPTER ===
    def build_character_core_runtime(self):
        """Create a Qt-free runtime from the Desktop's already-loaded data."""
        data_dir = os.path.join(get_app_base_dir(), "data")
        skillbuff_path = os.path.join(data_dir, "skillbuff.lua")
        try:
            with open(skillbuff_path, "r", encoding="utf-8-sig") as fh:
                skillbuff_text = fh.read()
        except FileNotFoundError:
            skillbuff_text = ""
        core_data = EquipmentCalculationData(
            parsed_items=self.parsed_items,
            equipment_data=self.equipment_data,
            job_dict=job_dict,
            stat_name_sets=stat_name_sets,
            skill_entries=all_skill_entries, skill_buffs=self._skill_buffs,
            skillbuff_text=skillbuff_text,
            skill_map=skill_map,
            unit_map=unit_map,
            size_map=size_map,
            effect_map=effect_map,
            custom_sort_orders=custom_sort_orders,
        )
        return CoreRuntimeBundle(
            core=ROItemCore(dependencies=build_desktop_core_dependencies()),
            data=core_data,
            data_dir=data_dir,
        )

    # === 怪物 API 資料／試算數值：隨 CharacterBuild-v2 一同保存 ===
    def _collect_monster_project_state(self) -> dict:
        """儲存已套用的怪物資訊，以及減傷試算使用的即時攻擊數值。"""
        monster = dict(getattr(self, "_monster_lookup_data", None) or {})
        # name 隨 _roitemsearch_combat.monster 一起寫入目前專案 JSON。
        # 不另存到 data/monster，後者只負責 API 原始怪物資料快取。
        monster["name"] = str(monster.get("name") or "").strip()
        monster.update({
            "monster_f_atk": str(getattr(self, "monster_f_atk", 0)),
            "monster_c_atk": str(getattr(self, "monster_c_atk", 0)),
            "monster_f_matk": str(getattr(self, "monster_f_matk", 0)),
            "monster_c_matk": str(getattr(self, "monster_c_matk", 0)),
            # stage18_parse_monster_payload 的原始規格為 LUK × 10，
            # 主介面存放的是除以 10 後的實際 LUK。
            "monster_LUK": float(getattr(self, "monster_LUK", 0) or 0) * 10,
        })
        return monster

    def _restore_monster_project_state(self, monster) -> None:
        """每次切換／讀取專案都先重設，避免沿用上一分頁怪物資料。"""
        if not isinstance(monster, dict):
            monster = {}
        self._monster_lookup_data = dict(monster) if monster.get("monster_id") or monster.get("name") else None
        self._update_monster_lookup_buttons()
        self.monster_f_atk = str(monster.get("monster_f_atk", 0))
        self.monster_c_atk = str(monster.get("monster_c_atk", 0))
        self.monster_f_matk = str(monster.get("monster_f_matk", 0))
        self.monster_c_matk = str(monster.get("monster_c_matk", 0))
        try:
            self.monster_LUK = float(monster.get("monster_LUK", 0) or 0) / 10
        except (TypeError, ValueError):
            self.monster_LUK = 0
        self.monster_luk_input.setText(f"{self.monster_LUK:g}")

        # 減傷試算使用 debounce 重算；先清掉上一分頁的文字，避免短暫顯示舊怪物。
        self._last_calc_state = None
        output = getattr(self, "body_custom_calc_box", None)
        if output is not None:
            output.clear()

        # 未啟用的視覺化分頁不影響載入，已啟用時則同步怪物 ID。
        viewer = getattr(self, "damage_visualizer", None)
        monster_id = monster.get("monster_id")
        if viewer is not None:
            try:
                if monster_id:
                    select_monster = getattr(viewer, "select_monster_by_id", None)
                    if callable(select_monster):
                        select_monster(str(monster_id))
                else:
                    # 僅使用 viewer 明確提供的清除介面，不任意改它的私有狀態。
                    clear_monster = getattr(viewer, "clear_monster", None)
                    if callable(clear_monster):
                        clear_monster()
            except Exception as exc:
                # 可選視覺化工具失效不應阻止整份角色專案載入。
                print(f"同步怪物視覺化失敗：{exc}")

    # === CORE DEDUP PHASE 16: CHARACTER BUILD SCHEMA V2 ===
    def apply_character_combat_state(self, build):
        """Restore CharacterBuild-v2 transient combat controls without changing legacy JSON fields."""
        if not isinstance(build, CoreCharacterBuild):
            build = CoreCharacterBuild.from_dict(build)
        state = dict(getattr(build, "combat_state", {}) or {})
        defaults = self._default_character_combat_state()
        for key, value in defaults.items():
            if state.get(key) is None:
                state[key] = value
        # 舊專案沒有 monster 欄位，應歸零而非殘留另一份專案的怪物。
        self._restore_monster_project_state(state.get("monster"))

        def set_combo_data(widget, value):
            if widget is None or value is None:
                return
            previous = widget.blockSignals(True)
            try:
                index = widget.findData(value)
                if index == -1:
                    try:
                        index = widget.findData(int(value))
                    except (TypeError, ValueError):
                        pass
                widget.setCurrentIndex(index if index != -1 else 0)
            finally:
                widget.blockSignals(previous)

        def set_combo_text(widget, value):
            if widget is None or value is None:
                return
            previous = widget.blockSignals(True)
            try:
                index = widget.findText(str(value))
                widget.setCurrentIndex(index if index != -1 else 0)
            finally:
                widget.blockSignals(previous)

        # 「受攻擊屬性」沒有包含在舊版的平面專案欄位裡；空白／舊專案回到無屬性。
        set_combo_data(getattr(self, "monster_body_element_box", None),
                       state.get("monster_attack_element", 0))
        weights = state.get("skill_weights") or {}
        for key, widget in getattr(self, "skill_weight_inputs", {}).items():
            try:
                widget.setText(str(max(0, int(weights.get(key, 0) or 0))))
            except (TypeError, ValueError):
                widget.setText("0")
        skill_id = state.get("skill_id")
        if skill_id is not None and hasattr(self, "skill_box") and self.skill_box.findData(skill_id) < 0:
            self.skill_box.addItem(skill_map.get(skill_id, str(skill_id)), skill_id)
        set_combo_data(getattr(self, "skill_box", None), skill_id)
        if state.get("skill_level") is not None and getattr(self, "skill_LV_input", None) is not None:
            self.skill_LV_input.setText(str(state.get("skill_level")))
        if "formula_override" in state and getattr(self, "skill_formula_input", None) is not None:
            formula = state.get("formula_override")
            if formula is not None:
                self.skill_formula_input.setText(_normalize_skill_formula(str(formula)))
        self._update_skill_weight_fields()
        set_combo_data(getattr(self, "attack_element_box", None), state.get("attack_element"))
        self._attack_element_auto = bool(state.get("attack_element_auto", state.get("attack_element") is None))

        if getattr(self, "hp_slider", None) is not None and state.get("hp_percent") is not None:
            self.hp_slider.setValue(max(0, min(100, int(state.get("hp_percent")))))
        if getattr(self, "sp_slider", None) is not None and state.get("sp_percent") is not None:
            self.sp_slider.setValue(max(0, min(100, int(state.get("sp_percent")))))
        if getattr(self, "use_logout_hpsp_checkbox", None) is not None and "use_logout_hpsp" in state:
            self.use_logout_hpsp_checkbox.setChecked(bool(state.get("use_logout_hpsp")))
        if getattr(self, "hpsp_checkbox", None) is not None:
            self.hpsp_checkbox.setChecked(bool(state.get("hpsp_input_widget", False)))
        if getattr(self, "include_job_bonus_checkbox", None) is not None and "include_job_bonus" in state:
            previous = self.include_job_bonus_checkbox.blockSignals(True)
            try:
                self.include_job_bonus_checkbox.setChecked(bool(state.get("include_job_bonus")))
            finally:
                self.include_job_bonus_checkbox.blockSignals(previous)

        if state.get("damage_multiplier_percent") is not None:
            try:
                number = float(state.get("damage_multiplier_percent"))
                text = f"{number:g}%"
            except (TypeError, ValueError):
                text = str(state.get("damage_multiplier_percent"))
            set_combo_text(getattr(self, "damage_reduction_combobox", None), text)

        if state.get("betelgeuse_def") is not None:
            set_combo_text(getattr(self, "MD_BETELGEUSE_combo_def", None), int(state.get("betelgeuse_def")))
        if state.get("betelgeuse_soul") is not None:
            set_combo_text(getattr(self, "MD_BETELGEUSE_combo_soul", None), int(state.get("betelgeuse_soul")))
        try:
            star = int(self.MD_BETELGEUSE_combo_def.currentText())
            soul = int(self.MD_BETELGEUSE_combo_soul.currentText())
            self.MD_BETELGEUSE_total = min((star + soul) * 10, 99)
            if getattr(self, "MD_BETELGEUSE_label_total", None) is not None:
                self.MD_BETELGEUSE_label_total.setText(f"{int(self.MD_BETELGEUSE_total)}%")
        except Exception:
            if state.get("betelgeuse_reduction_percent") is not None:
                self.MD_BETELGEUSE_total = int(state.get("betelgeuse_reduction_percent") or 0)

        special = dict(state.get("special") or {})
        checkbox_names = {
            "wanzih": "wanzih_checkbox",
            "poison_weak": "poison_weak_checkbox",
            "magic_poison": "magic_poison_checkbox",
            "attribute_seal": "attribute_seal_checkbox",
            "sneak_attack": "sneak_attack_checkbox",
            "spore_attack": "SPORE_attack_checkbox",
            "dark_crow": "DARKCROW_attack_checkbox",
            "rush_attack": "RUSH_attack_checkbox",
            "oleum_attack": "OLEUM_attack_checkbox",
            "lex_aeterna": "PR_LEXAETERNA_checkbox",
        }
        widgets = getattr(self, "special_checkboxes", {}) or {}
        for state_name, widget_name in checkbox_names.items():
            widget = widgets.get(widget_name)
            if widget is not None:
                previous = widget.blockSignals(True)
                try:
                    widget.setChecked(bool(special.get(state_name)))
                finally:
                    widget.blockSignals(previous)
        # if "total_srl" in special:
        #     globals()["total_SRL"] = special.get("total_srl", 0)

        self.last_character_build = build

    def collect_character_calculation_runtime(self):
        """Snapshot persisted CharacterBuild-v2 combat controls from Desktop widgets."""
        special_checks = getattr(self, "special_checkboxes", {}) or {}

        def checked(name):
            widget = special_checks.get(name)
            return bool(widget is not None and widget.isChecked())

        try:
            damage_multiplier = float(str(self.damage_reduction_combobox.currentText()).replace("%", "") or 100)
        except (AttributeError, TypeError, ValueError):
            damage_multiplier = 100.0
        try:
            hp_percent = int(self.hp_slider.value())
        except Exception:
            hp_percent = 100
        try:
            sp_percent = int(self.sp_slider.value())
        except Exception:
            sp_percent = 100
        try:
            betelgeuse_def = int(self.MD_BETELGEUSE_combo_def.currentText())
        except Exception:
            betelgeuse_def = 0
        try:
            betelgeuse_soul = int(self.MD_BETELGEUSE_combo_soul.currentText())
        except Exception:
            betelgeuse_soul = 0

        return {
            "monster": self._collect_monster_project_state(),
            "monster_attack_element": (
                self.monster_body_element_box.currentData()
                if getattr(self, "monster_body_element_box", None) is not None else 0
            ),
            "skill_id": self.skill_box.currentData(),
            "skill_weights": {key: self._core_int_from_widget(widget, 0) for key, widget in self.skill_weight_inputs.items()},
            "skill_level": self._core_int_from_widget(self.skill_LV_input, 1),
            "formula_override": self.skill_formula_input.text().strip() or None,
            "attack_element": self.attack_element_box.currentData(),
            "attack_element_auto": bool(getattr(self, "_attack_element_auto", False)),
            "hp_percent": hp_percent,
            "sp_percent": sp_percent,
            "use_logout_hpsp": bool(getattr(self, "use_logout_hpsp_checkbox", None) is not None and self.use_logout_hpsp_checkbox.isChecked()),
            "hpsp_input_widget": bool(getattr(self, "hpsp_checkbox", None) is not None and self.hpsp_checkbox.isChecked()),
            "include_job_bonus": self._include_job_stat_bonus(),
            "damage_multiplier_percent": damage_multiplier,
            "betelgeuse_def": betelgeuse_def,
            "betelgeuse_soul": betelgeuse_soul,
            "betelgeuse_reduction_percent": int(getattr(self, "MD_BETELGEUSE_total", 0) or 0),
            "special": {
                "wanzih": checked("wanzih_checkbox"),
                "poison_weak": checked("poison_weak_checkbox"),
                "magic_poison": checked("magic_poison_checkbox"),
                "attribute_seal": checked("attribute_seal_checkbox"),
                "sneak_attack": checked("sneak_attack_checkbox"),
                "spore_attack": checked("SPORE_attack_checkbox"),
                "dark_crow": checked("DARKCROW_attack_checkbox"),
                "rush_attack": checked("RUSH_attack_checkbox"),
                "oleum_attack": checked("OLEUM_attack_checkbox"),
                "lex_aeterna": checked("PR_LEXAETERNA_checkbox"),
                "total_srl": self._core_int_from_widget(
                    self.refine_inputs_ui["左手(盾牌)"]["refine"], 0
                ),
            },
        }

    def _collect_compare_projects(self):
        """依清單順序讀取配置，不切換分頁或寫入工作階段。"""
        projects = []
        for index, record in enumerate(self._project_records):
            active = index == self._active_project_index
            # 分頁可能另存新檔、重名或因關閉其他分頁而移位。識別碼只在本次執行使用。
            if "_compare_id" not in record:
                record["_compare_id"] = f"workspace:{uuid4().hex}"
            projects.append({
                "source": record["_compare_id"],
                "name": self._project_label(record),
                "active": active,
                # 目前分頁由比對服務直接讀取畫面，避免使用上次切換時的舊配置。
                "data": None if active else record.get("data"),
            })
        return projects

    def _get_multi_compare_context(self):
        """提供多裝備比對模組需要的主程式資料/解析器，不複製計算公式。"""
        return {
            "tr": tr,
            "stat_fields": stat_fields,
            "refine_parts": refine_parts,
            "size_map": size_map,
            "element_map": element_map,
            "race_map": race_map,
            "class_map": class_map,
            "core_runtime_factory": self.build_character_core_runtime,
            "collect_compare_projects": self._collect_compare_projects,
            "resolve_project_triggers": self._resolve_project_triggers,
            "collect_character_calculation_runtime": self.collect_character_calculation_runtime,
            "grade_index_maps": {
                part_name: {str(ui["grade"].itemText(i)): i for i in range(ui["grade"].count())}
                for part_name, ui in self.refine_inputs_ui.items()
                if ui.get("grade") is not None
            },
        }

    def open_score_optimizer(self):
        if not getattr(self, "_workspace_startup_ready", False):
            QMessageBox.information(self, "增傷配裝", "請先完成角色與技能資料載入。")
            return
        from equipment_damage_dialog import DamageScoreDialog
        dialog = getattr(self, "_damage_score_dialog", None)
        if dialog is None:
            dialog = self._damage_score_dialog = DamageScoreDialog(self)
        elif not dialog.worker and not dialog.isVisible():
            dialog.refresh_project()
        dialog.show()
        if dialog.isMinimized():
            dialog.showNormal()
        dialog.raise_()
        dialog.activateWindow()

    def open_multi_compare(self):
        """開啟獨立多裝備比對模組視窗。"""
        from multi_compare import open_multi_compare_window
        return open_multi_compare_window(self, self._get_multi_compare_context())

    def save_compare_base(self):
        # 對比時自動啟用數值最大化
        self.auto_compare_checkbox.setChecked(False)
        self.skill_checkboxes["魔法省悟"].setChecked(True)
        self.skill_checkboxes["武器值最大化"].setChecked(True)

        # 告訴計算流程：
        # 這一次算完之後，要儲存比較基準
        self._pending_save_compare_base = True

        # 強制下一次一定重新計算
        self._last_calc_state = None

        # 排程計算
        self.trigger_total_effect_update()

    def _save_compare_base_after_calc(self):
        text = self.custom_calc_box.toPlainText()

        try:
            with open("compare_base.txt", "w", encoding="utf-8") as f:
                f.write(text)

            QMessageBox.information(
                self,
                tr("message.title.save_success"),
                tr("message.compare_baseline_saved")
            )

        except Exception as e:
            QMessageBox.critical(
                self,
                tr("message.title.error"),
                f"比較基準儲存失敗：{e}"
            )

        finally:
            self.auto_compare_checkbox.setChecked(True)

    def compare_with_base(self, *_args, current_lines=None, render=True):
        import re

        def parse_block(text):
            d = {}
            for line in text.splitlines():
                if ":" in line:
                    key, val = line.split(":", 1)
                    val = val.strip().replace(",", "")
                    num = re.findall(r"[-]?\d+\.?\d*", val)
                    if num:
                        d[key.strip()] = val
            return d

        try:
            with open("compare_base.txt", "r", encoding="utf-8") as f:
                base_text = f.read()
        except FileNotFoundError:
            # 手動比較時提示；自動比較只略過，避免每次重算都跳視窗。
            if render:
                QMessageBox.warning(
                    self,
                    tr("message.title.error"),
                    tr("message.compare_baseline_not_found"),
                )
            return current_lines

        base = parse_block(base_text)
        if current_lines is None:
            current_lines = self.custom_calc_box.toPlainText().splitlines()
        else:
            current_lines = list(current_lines)

        def format_number(val_str):
            val = float(re.findall(r"[-]?\d+\.?\d*", val_str)[0])
            suffix = "%" if "%" in val_str else ""
            if val.is_integer():
                return f"{int(val):,}{suffix}"
            return f"{val:.2f}{suffix}"

        skip_compare_keys = {"技能公式", "技能說明"}

        new_output = []
        for line in current_lines:
            if ":" not in line:
                new_output.append(line)
                continue

            key_part, val_part = line.split(":", 1)
            key = key_part.strip()
            val_clean = val_part.strip().replace(",", "")

            if key in skip_compare_keys:
                new_output.append(line)
                continue

            if key in base:
                try:
                    old_val_str = base[key]
                    new_val_str = val_clean

                    old_val = float(re.findall(r"[-]?\d+\.?\d*", old_val_str)[0])
                    new_val = float(re.findall(r"[-]?\d+\.?\d*", new_val_str)[0])

                    if old_val != new_val:
                        diff = new_val - old_val
                        sign = "+" if diff > 0 else "-"
                        suffix = "%" if "%" in new_val_str else ""
                        old_fmt = format_number(old_val_str)
                        new_fmt = format_number(new_val_str)

                        if "傷害" in key:
                            percent_val = abs(diff / old_val * 100) if old_val else 0
                            diff_fmt = f"{sign}{int(abs(diff)):,} / {sign}{percent_val:.2f}%"
                        elif "技能倍率" in key:
                            percent_val = abs(diff / old_val * 100) if old_val else 0
                            diff_fmt = f"{sign}{int(abs(diff)):,}{suffix} / {sign}{percent_val:.2f}%"
                        else:
                            diff_fmt = f"{sign}{abs(diff):.0f}{suffix}"

                        arrow_str = f"{old_fmt} → {new_fmt}"
                        prefix = line[:line.index(":") + 1]
                        suffix_space = val_part[:len(val_part) - len(val_part.lstrip())]
                        new_output.append(
                            f"{prefix}{suffix_space}{arrow_str}  ({diff_fmt})"
                        )
                    else:
                        new_output.append(line)
                except Exception as e:
                    new_output.append(f"{line}  ⛔錯誤: {e}")
            else:
                new_output.append(line)

        if render:
            self.custom_calc_box.setHtml(
                self.generate_highlighted_html(new_output)
            )

        return new_output


    def rebuild_skill_tab(self):
        """
        初始化或重新載入技能資料時，重建「增益技能／料理」的勾選框與互斥群組。
        一般換裝、切換職業只需呼叫 refresh_skill_list 更新清單。
        """
        from skill_buffs import SkillBuffCatalog
        catalog = SkillBuffCatalog(os.path.join(get_app_base_dir(), "data"),
                                   all_skill_entries, job_dict)

        # 1. 先記錄原有勾選，再移除舊元件。未符合裝備條件的勾選框可能不在 layout 內。
        old = getattr(self, "skill_checkboxes", {})
        checked = {name for name, cb in old.items() if cb.isChecked()}
        for cb in old.values():
            self.skill_checkbox_layout.removeWidget(cb)
            cb.hide()
            cb.deleteLater()

        # 2. 清掉舊的排序結果和群組關聯，分隔線可重複使用。
        self._skill_buffs = catalog
        self._buff_view = None
        self.skill_checkboxes = {}
        self.exclusive_groups = {}
        if not hasattr(self, "_buff_separator"):
            line = QFrame(self.skill_checkbox_area)
            line.setFrameShape(QFrame.HLine)
            line.setFrameShadow(QFrame.Sunken)
            self._buff_separator = line

        # 3. 既有技能共用原本的勾選框，例如「突破規矩」只列一次。
        #    只有「救援天使」這類原清單沒有的技能才需要額外建立，是否顯示交由計算結果決定。
        for name in (*all_skill_entries, *catalog.dynamic):
            entry = all_skill_entries.get(name, {})
            cb = QCheckBox(f"{entry.get('type', '技能')} {name}", self.skill_checkbox_area)
            cb.hide()
            cb.setChecked(name in checked)
            self.skill_checkboxes[name] = cb

            # 還原勾選後再接訊號，避免逐項觸發重算。
            # 此處不呼叫 clear_global_state，以免清掉依已學技能等級計算攻速所需的資料。
            cb.stateChanged.connect(self.trigger_total_effect_update)
            cb.stateChanged.connect(self.update_skill_food_tab_checked_count)

            # 同一項可屬於多個互斥群組，支援 "food_str,food_agi" 或群組清單。
            groups = entry.get("exclusive") or ()
            if isinstance(groups, str):
                groups = [g.strip() for g in groups.split(",") if g.strip()]
            for group in groups:
                self.exclusive_groups.setdefault(group, []).append(cb)
                cb.toggled.connect(lambda on, c=cb, g=group: self.handle_exclusive_toggle(c, g, on))

        # 4. 首次計算前先依職業排列，裝備限定項目等裝備資料就緒後再加入。
        job = self.input_fields["JOB"].currentData()
        initial, _ = catalog.resolve(job, {}, {}, {}, {}, {}, 0, {})
        self.refresh_skill_list(initial)
        if old:
            self.trigger_total_effect_update()

    def reload_job_list(self):
        """
        依照 DataRegistry.loaded_data['jobs'] 重新填入 JOB 下拉選單
        """
        if "JOB" not in self.input_fields:
            return  # 尚未初始化 UI

        combo: QComboBox = self.input_fields["JOB"]
        combo.blockSignals(True)  # 避免觸發 change 事件

        combo.clear()

        jobs = DataRegistry.loaded_data.get("jobs", {})

        for job_id, job_info in sorted(jobs.items()):
            combo.addItem(job_info["name"], job_id)

        combo.blockSignals(False)
        print("✓ JOB 下拉選單已重新載入")


    def refresh_skill_list(self, view=None):
        # 切換分頁時，新角色的計算結果可能還沒回來。
        # 此時只套用搜尋條件，避免用上一個角色的裝備清掉剛還原的勾選。
        if view is None:
            self.filter_skill_list()
            return

        # ===== 移除已不符合條件的裝備專屬增益 =====
        # 既有技能仍可自行施放或由隊友提供，卸裝只移除額外效果，保留技能本身的勾選。
        active = set(view.priority)
        dropped = False
        for name in self._skill_buffs.dynamic:
            cb = self.skill_checkboxes[name]
            if name not in active and cb.isChecked():
                # 核心已排除這筆增益，畫面同步時不必再觸發一次計算。
                previous = cb.blockSignals(True)
                cb.setChecked(False)
                cb.blockSignals(previous)
                dropped = True
        # 讀檔可能只改變勾選狀態，即使清單相同也要先完成上面的檢查。
        if view == self._buff_view:
            if dropped:
                self.update_skill_food_tab_checked_count()
            return


        # ===== 依核心回傳的順序排列，保留原有勾選框與訊號 =====
        old = self._buff_view
        self._buff_view = view
        if old is None or (old.priority, old.others) != (view.priority, view.others):
            layout = self.skill_checkbox_layout
            while layout.count():
                layout.takeAt(0)
            # 已學、裝備提供及本職技能排在分隔線上方，其他技能與料理保留在下方。
            for name in view.priority:
                layout.addWidget(self.skill_checkboxes[name])
            layout.addWidget(self._buff_separator)
            for name in view.others:
                layout.addWidget(self.skill_checkboxes[name])

        # 換裝前後可能是同一個技能，但提供效果的裝備不同，提示仍要更新或清除。
        hints = dict(view.hints)
        for name, cb in self.skill_checkboxes.items():
            cb.setToolTip(hints.get(name, ""))
        self.filter_skill_list()
        self.update_skill_food_tab_checked_count()


    def do_update(self, version=None, *, force_all=False):
        process = getattr(self, "_program_update_process", None)
        if process is not None and process.poll() is None:
            return
        ver = (version or self._remote_version or "").strip()
        if not ver:
            QMessageBox.warning(self, tr("message.title.notice"), tr("message.no_program_update"))
            return
        if getattr(self, "_program_update_metadata_worker", None) is not None:
            return
        previous_download = getattr(self, "_program_update_download_window", None)
        if previous_download is not None and previous_download.worker.isRunning():
            previous_download.show()
            previous_download.raise_()
            return
        progress = QProgressDialog("正在取得指定版本的下載網址與 SHA-256...", "取消", 0, 0, self)
        progress.setMinimumDuration(0)
        progress.show()
        worker = ProgramUpdateMetadataWorker(ver)
        self._program_update_metadata_worker = worker
        progress.canceled.connect(worker.requestInterruption)

        def failed(message):
            progress.close()
            QMessageBox.critical(self, "更新失敗", message)

        def launch(info):
            if worker.isInterruptionRequested() or progress.wasCanceled():
                return
            progress.close()
            options = SimpleNamespace(urls=info["urls"], sha256=info["sha256"],
                                      version=info["version"], target=TARGET_EXE,
                                      install_dir=get_app_base_dir(), parent_pid=0,
                                      parent_created=0, ready_file="", archive="", force_all=force_all)
            window = program_updater.UpdaterWindow(
                options, parent=self, worker_factory=ProgramArchiveWorker,
                close_on_done=False, start_worker=False)
            window.setWindowTitle(f"下載程式更新 {info['version']}")
            self._program_update_download_window = window

            def launch_installer(package):
                ready_file = Path(package["runtime_dir"]) / "ready.txt"
                try:
                    ready_file.unlink(missing_ok=True)
                    import psutil
                    arguments = [package["updater"], "--archive", package["archive"],
                                 "--sha256", info["sha256"], "--version", info["version"],
                                 "--install-dir", get_app_base_dir(), "--target", TARGET_EXE,
                                 "--parent-pid", str(os.getpid()),
                                 "--parent-created", str(psutil.Process().create_time()),
                                 "--ready-file", str(ready_file)]
                    if force_all:
                        arguments.append("--force-data-update")
                    process = subprocess.Popen(arguments, cwd=get_app_base_dir())
                    self._program_update_process = process
                    window.hide()
                    timer = QTimer(self)
                    timer.setInterval(200)
                    self._program_update_handoff_timer = timer

                    def check_ready():
                        if process.poll() is not None:
                            timer.stop()
                            window.on_failed("更新器已結束，主程式仍保留。可按重試，重新驗證本機 ZIP 並安裝。")
                            window.show()
                        elif ready_file.is_file():
                            timer.stop()
                            self._skip_close_confirm = True
                            self.close()
                    timer.timeout.connect(check_ready)
                    timer.start()
                except Exception as exc:
                    window.on_failed(f"無法啟動新版更新器，主程式仍保留：{exc}")
                    window.show()

            def prepared(package):
                window.label_stage.setText("下載驗證完成，正在啟動新版更新器...")
                window.retry.clicked.disconnect()
                window.retry.setText("重試本機更新包安裝")
                window.retry.clicked.connect(lambda: launch_installer(package))
                launch_installer(package)

            window.worker.prepared.connect(prepared)
            window.show()
            window.worker.start()

        def finished():
            progress.close()
            if self._program_update_metadata_worker is worker:
                self._program_update_metadata_worker = None
            worker.deleteLater()

        worker.ready.connect(launch)
        worker.failed.connect(failed)
        worker.finished.connect(finished)
        worker.start()

    def check_update(self):
        program_update_info = self.get_program_update_info(show_error=False)
        force_action = getattr(self, "action_force_update_all", None)
        if force_action is not None and force_action.isChecked():
            if program_update_info.get("error"):
                QMessageBox.warning(self, "強制更新失敗", str(program_update_info["error"]))
                return
            self.do_update(program_update_info["remote_ver"], force_all=True)
            return

        if program_update_info.get("error"):
            QMessageBox.warning(
                self,
                "主程式更新檢查失敗",
                f"無法檢查主程式版本，將只檢查資料更新：\n{program_update_info['error']}"
            )

        self.recompile(program_update_info=program_update_info)


    def __init__(self):
        super().__init__()
        self._startup_initializing = False
        self._skip_close_confirm = False
        self.setWindowTitle(tr("window.main"))
        self.current_edit_part = None  # 用來記錄目前正在編輯的部位名稱
        self.enchant_window = None
        self._enchant_data_cache = None
        self._enchant_itemdb_cache = None
        self._enchant_target_map_cache = None
        self.lapine_upgrade_window = None
        self._lapine_upgrade_data_cache = None
        self._lapine_target_map_cache = None
        self._lapine_item_name_index_cache = None
        self._lapine_item_index_size = -1
        # 把子視窗存成成員變數，避免被 Python 回收導致閃退/秒關
        self._damage_win = None
        self.preset_folder = "equip_presets"
        os.makedirs(self.preset_folder, exist_ok=True)
        self.rrfdamage_window = None
        self.multi_compare_window = None
        self.load_config()#讀取偏好設定

        # KRO / 韓文物品說明翻譯狀態。翻譯只在使用者按按鈕後執行。
        self._translate_worker = None
        self._translation_in_progress_item_id = None
        self._translation_busy_text = ""
        self._translation_error_by_item = {}
        self._translation_complete_item_id = None
        self._translation_complete_timer = QTimer(self)
        self._translation_complete_timer.setSingleShot(True)
        self._translation_complete_timer.setInterval(1200)
        self._translation_complete_timer.timeout.connect(self._clear_translation_complete_state)
        self._translated_item_id = None
        self._last_displayed_item_id = None
        self._description_translation_cache = self._load_description_translation_cache()

        
        # UI 元件初始化


        self.parsed_items = {}#預先初始化
        self.current_file = None # 尚未開啟任何檔案
        
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(tr("placeholder.search_item"))

        # 物品搜尋最佳化：輸入期間只重啟 Timer，停止輸入後再真正搜尋。
        # 避免每打一字 / 刪一字都同步掃描完整物品資料並重建 QComboBox。
        self._item_search_timer = QTimer(self)
        self._item_search_timer.setSingleShot(True)
        self._item_search_timer.setInterval(120)
        self._item_search_timer.timeout.connect(self.update_combobox)
        self.search_input.textChanged.connect(self._schedule_item_search)

        # 搜尋字串預先索引；資料載入完成後會重建一次，後續搜尋直接比對索引。
        self._item_search_index = []
        self._item_search_index_signature = None
        self._last_item_search_text = None

        self.result_box = QComboBox()
        self.result_box.currentIndexChanged.connect(self.display_item_info)
        self.result_box.currentIndexChanged.connect(self.update_total_effect_display)#過濾總效果顯示

        self.divine_pride_button = QPushButton(
            tr("button.open_divine_pride", "開啟目前物品的 Divine Pride 連結")
        )
        self.divine_pride_button.setEnabled(False)
        self.divine_pride_button.setToolTip(
            tr("tooltip.open_divine_pride", "開啟目前選取物品的 Divine Pride 資料頁")
        )
        self.divine_pride_button.clicked.connect(
            self.open_selected_item_on_divine_pride
        )
        self.result_box.currentIndexChanged.connect(
            self.update_divine_pride_button
        )

        self.translate_desc_button = QPushButton(
            tr("button.translate_description", "翻譯說明")
        )
        # 固定成約 6 個中文字的寬度，不跟較長的 Divine Pride 按鈕一起撐大。
        _translate_button_width = (
            self.translate_desc_button.fontMetrics().horizontalAdvance("翻譯按鈕寬度") + 16
        )
        self.translate_desc_button.setFixedWidth(_translate_button_width)
        self.translate_desc_button.setMinimumHeight(28)
        self.translate_desc_button.setEnabled(False)
        self.translate_desc_button.setToolTip(
            tr(
                "tooltip.translate_description",
                "將目前物品的韓文說明翻譯為繁體中文（免 API Key）。",
            )
        )
        self.translate_desc_button.clicked.connect(
            self.toggle_translate_selected_description
        )
        self.result_box.currentIndexChanged.connect(
            self.update_translate_description_button
        )

        self.name_field = QLineEdit()
        self.name_field.setReadOnly(True)

        self.kr_name_field = QLineEdit()
        self.kr_name_field.setReadOnly(True)

        self.slot_field = QLineEdit()
        self.slot_field.setReadOnly(True)

        self.desc_text = QTextEdit()
        self.desc_text.setReadOnly(True)

        self.Combi_text = QTextEdit()
        self.Combi_text.setReadOnly(True)

        self.combi_raw_text = QTextEdit()
        self.desc_text.setReadOnly(True)

        self.equip_text = QTextEdit()
        self.equip_text.setReadOnly(True)

        self.sim_effect_label = QLabel(tr("label.effect_parse"))
        #self.sim_effect_text = QTextEdit()
        #self.sim_effect_text.setReadOnly(True)


        # 建立輸入欄位
        self.input_fields = {}

        # 三欄主視窗：外層只管理一個可拖曳分隔器。
        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(7, 6, 7, 7)
        main_layout.setSpacing(5)
        self.workspace_splitter = QSplitter(Qt.Horizontal, self)
        self.workspace_splitter.setObjectName("workspaceSplitter")
        self.workspace_splitter.setChildrenCollapsible(False)
        self.workspace_splitter.setHandleWidth(7)
        main_layout.addWidget(self.workspace_splitter)
        
        # ===== 左側：角色能力與裝備分頁 =====
        # 1. 建立分頁元件
        tab_widget = MovableWorkspaceTabWidget()
        tab_widget.setObjectName("leftWorkspaceTabs")
        tab_widget.tabBar().setUsesScrollButtons(False)
        # 2. 為每個分頁建立 ScrollArea → 放內容
        # === 分頁1：角色能力值 ===
        char_scroll = QScrollArea()
        char_scroll.setWidgetResizable(True)

        char_inner = QWidget()
        char_layout = QVBoxLayout(char_inner)
        char_scroll.setWidget(char_inner)

        # 角色能力值 + 勾選按鈕（同一行）
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("label.character_stats")))

        row.addStretch()
        char_layout.addLayout(row)
        # 儲存加成顯示欄位
        self.stat_bonus_labels = {}

        for gid, label in stat_fields.items():
            # ✅ MHP / MSP 同一行 + 加滑桿（HP% / SP%）
            if label == "MHP":
                # 輸入值若來自角色登出畫面，先反推尚未套用 VIT / INT 倍率的基礎 HPSP。
                self.use_logout_hpsp_checkbox = QCheckBox("輸入的HP/SP 使用登出畫面的 HP/SP 數值")
                self.use_logout_hpsp_checkbox.setToolTip(
                    "勾選後，輸入的 MHP 會以 ceil(MHP / (1 + VIT / 100)) 回推；"
                    "MSP 會以 ceil(MSP / (1 + INT / 100)) 回推。"
                )
                char_layout.addWidget(self.use_logout_hpsp_checkbox)

                row_layout = QHBoxLayout()
                row_layout.setAlignment(Qt.AlignLeft)

                # --- MHP ---
                mhp_label = QLabel("MHP")
                mhp_label.setFixedWidth(50)
                row_layout.addWidget(mhp_label)

                mhp_field = SelectAllOnFocusLineEdit()
                mhp_field.setPlaceholderText("MHP (get(200))")
                mhp_field.editingFinished.connect(self.trigger_total_effect_update)
                mhp_field.setMaximumWidth(100)
                self.input_fields["MHP"] = mhp_field
                row_layout.addWidget(mhp_field)

                # --- MSP ---
                msp_label = QLabel("MSP")
                msp_label.setFixedWidth(50)
                row_layout.addWidget(msp_label)

                msp_field = SelectAllOnFocusLineEdit()
                msp_field.setPlaceholderText("MSP (get(202))")
                msp_field.editingFinished.connect(self.trigger_total_effect_update)
                msp_field.setMaximumWidth(100)
                self.input_fields["MSP"] = msp_field
                row_layout.addWidget(msp_field)

                char_layout.addLayout(row_layout)

                # ===== 滑桿區：HP% / SP% =====
                self.hp_percent_label = QLabel(tr("label.hp_percent_default"))
                char_layout.addWidget(self.hp_percent_label)

                self.hp_slider = QSlider(Qt.Horizontal)
                self.hp_slider.setRange(0, 100)
                self.hp_slider.setValue(100)
                char_layout.addWidget(self.hp_slider)

                self.sp_percent_label = QLabel(tr("label.sp_percent_default"))
                char_layout.addWidget(self.sp_percent_label)

                self.sp_slider = QSlider(Qt.Horizontal)
                self.sp_slider.setRange(0, 100)
                self.sp_slider.setValue(100)
                char_layout.addWidget(self.sp_slider)
                self.hp_sp_widgets = [
                    mhp_label,
                    mhp_field,
                    msp_label,
                    msp_field,
                    self.hp_percent_label,
                    self.hp_slider,
                    self.sp_percent_label,
                    self.sp_slider,
                    self.use_logout_hpsp_checkbox,
                ]
                self.MHP_MSP_widgets = [
                    self.hp_percent_label,
                    self.sp_percent_label,
                ]
                
                # ===== 4轉職業 HP/SP 表 =====
                self.jobhp = 0
                self.jobsp = 0

                def update_hp_sp_slider_visibility():
                    job_id = self.input_fields["JOB"].currentData()

                    job_info = job_dict.get(job_id, {})
                    widget = self.hpsp_checkbox.isChecked()
                    MHP_MSP = widget or job_info.get("MHP_MSP", False)

                    for w in self.hp_sp_widgets:
                        w.setVisible(widget)
                    for w in self.MHP_MSP_widgets:
                        w.setVisible(MHP_MSP)

                

                def update_job_4th_hpsp_bonus():
                    job_id = self.input_fields["JOB"].currentData()

                    try:
                        base_lv = int(self.input_fields["BaseLv"].text())
                    except:
                        base_lv = None

                    self.jobhp = 0
                    self.jobsp = 0

                    if base_lv and 201 <= base_lv <= 275:#HP/SP表取得範圍
                        idx = base_lv - 201
                        job_table = job_4th_hpsp.get(job_id)

                        if job_table:
                            hp_list = job_table.get("HP", [])
                            sp_list = job_table.get("SP", [])
                            if idx < len(hp_list):
                                self.jobhp = hp_list[idx]
                            if idx < len(sp_list):
                                self.jobsp = sp_list[idx]
                

                def _safe_int(text):
                    try:
                        return int(text)
                    except:
                        return 0 
                
                def fmt_stat(prefix: str, now, maxv, pct,
                             prefix_w: int = 6,
                             value_w: int = 9,
                             pct_w: int = 4) -> str:
                    """
                    格式化狀態顯示字串（HP / SP）
                    全形字寬=2，半形字寬=1
                    """

                    def visual_length(s: str) -> int:
                        width = 0
                        for c in s:
                            width += 2 if ord(c) > 255 else 1
                        return width

                    def pad(text: str, total_width: int) -> str:
                        space_count = total_width - visual_length(text)
                        return text + " " * max(space_count, 0)

                    return (
                        pad(prefix, prefix_w)
                        + pad(str(now), value_w)
                        + "/ "
                        + pad(str(maxv), value_w)
                        + pad(f"{pct}%", pct_w)
                    )

                def update_hp_sp_slider_display():
                    update_job_4th_hpsp_bonus()
                    
                    mhp_input = _safe_int(self.input_fields["MHP"].text())
                    msp_input = _safe_int(self.input_fields["MSP"].text())
                    HP = globals().get("HP", 0)
                    SP = globals().get("SP", 0)
                    HPPercent = globals().get("HPPercent", 0)
                    SPPercent = globals().get("SPPercent", 0)
                    VIT = globals().get("total_VIT", 0)
                    INT = globals().get("total_INT", 0)
                    base_VIT = globals().get("base_VIT", 0)
                    base_INT = globals().get("base_INT", 0)

                    # 登出畫面顯示值已包含 VIT / INT 倍率。勾選後先回推基礎值，
                    # 並依需求採無條件進位，之後再套用既有裝備與百分比加成。
                    #
                    # 拆分前公式順序仍保留在 ro_core.py：
                    # 1) 固定 HP / SP 先吃 HP% / SP%。
                    # 2) 基礎值套 total VIT / INT 與百分比。
                    # 3) 使用者沒輸入或輸入 0 時，回退 BaseLv 201~275 的職業表。
                    # 4) 最後依滑桿百分比計算 MHP_NOW / MSP_NOW。
                    status = _core_stage20_calculate_hpsp_values(
                        job_base_hp=self.jobhp,
                        job_base_sp=self.jobsp,
                        base_vit=base_VIT,
                        base_int=base_INT,
                        total_vit=VIT,
                        total_int=INT,
                        hp_flat=HP,
                        sp_flat=SP,
                        hp_percent_bonus=HPPercent,
                        sp_percent_bonus=SPPercent,
                        mhp_input=mhp_input,
                        msp_input=msp_input,
                        use_logout_values=self.use_logout_hpsp_checkbox.isChecked(),
                        hp_current_percent=self.hp_slider.value(),
                        sp_current_percent=self.sp_slider.value(),
                    )
                    MHP = status["mhp"]
                    MSP = status["msp"]
                    MHP_NOW = status["mhp_now"]
                    MSP_NOW = status["msp_now"]
                    hp_pct = status["hp_current_percent"]
                    sp_pct = status["sp_current_percent"]
                    globals()["MHP"] = MHP
                    globals()["MSP"] = MSP
                    globals()["MHP_NOW"] = MHP_NOW
                    globals()["MSP_NOW"] = MSP_NOW


                    # self.hp_percent_label.setText(f"HP：{MHP_NOW} / {MHP}  {hp_pct}%")
                    # self.sp_percent_label.setText(f"SP：{MSP_NOW} / {MSP}  {sp_pct}%")
                    self.hp_percent_label.setText(fmt_stat("HP：", MHP_NOW, MHP, hp_pct))
                    self.sp_percent_label.setText(fmt_stat("SP：", MSP_NOW, MSP, sp_pct))

                    # self.hp_percent_label.setText(hp_text)
                    # self.sp_percent_label.setText(sp_text)
                    self.hp_percent_label.setStyleSheet(
                        "font-family: Consolas, Menlo, monospace;"
                        "font-size: 18px;"
                    )
                    self.sp_percent_label.setStyleSheet(
                        "font-family: Consolas, Menlo, monospace;"
                        "font-size: 18px;"
                    )

                    
                def jobsphp_display():
                    update_hp_sp_slider_visibility()
                    update_hp_sp_slider_display()

                self.jobsphp_display = jobsphp_display#註冊到全域函數

                # 連動：滑桿、以及 MHP/MSP 被改時都要更新顯示
                self.hp_slider.valueChanged.connect(update_hp_sp_slider_display)                
                self.sp_slider.valueChanged.connect(update_hp_sp_slider_display)
                self.input_fields["MHP"].editingFinished.connect(update_hp_sp_slider_display)
                self.input_fields["MSP"].editingFinished.connect(update_hp_sp_slider_display)
                self.use_logout_hpsp_checkbox.toggled.connect(update_hp_sp_slider_display)
                self.input_fields["JOB"].currentIndexChanged.connect(update_hp_sp_slider_display)
                

                self.input_fields["BaseLv"].editingFinished.connect(update_hp_sp_slider_display)


                update_hp_sp_slider_display()
                continue


            # ✅ 已經在 MHP 那邊做掉了，MSP 這輪跳過
            if label == "MSP":
                continue
            row_layout = QHBoxLayout()
            row_layout.setAlignment(Qt.AlignLeft)
            row_label = QLabel(label)
            row_label.setFixedWidth(50)  # 可自行調整寬度
            row_layout.addWidget(row_label)
            
            if label == "JOB":
                combo = QComboBox()
                for job_id, job_info in sorted(job_dict.items()):
                    combo.addItem(job_info["name"], job_id)
                combo.currentIndexChanged.connect(self.trigger_total_effect_update)         
                #combo.currentIndexChanged.connect(filter_skills) #移動到filter_skills後面註冊
                combo.setMaximumWidth(210)#調整寬度
                self.input_fields[label] = combo
                row_layout.addWidget(combo)
                # ★ 新增：技能樹按鈕
                self.skill_btn = QPushButton(tr("button.skill_table"))
                self.skill_btn.setFixedWidth(60)  # 控制按鈕大小
                self.skill_btn.clicked.connect(self.open_skill_tree)  # 呼叫你現有的技能樹視窗
                row_layout.addWidget(self.skill_btn)
                self.hpsp_checkbox = QCheckBox("HPSP")
                self.hpsp_checkbox.setToolTip("勾選後顯示 MHP／MSP 手動輸入與 HP／SP 滑桿。")
                row_layout.addWidget(self.hpsp_checkbox)
            else:
                field = SelectAllOnFocusLineEdit()
                if label in default_values:
                    field.setText(str(default_values[label]))
                field.setPlaceholderText(f"{label} (get({gid}))")
                field.editingFinished.connect(self.trigger_total_effect_update)
                field.setMaximumWidth(50)#調整寬度
                self.input_fields[label] = field
                row_layout.addWidget(field)
                
                stat_names = ["STR", "AGI", "VIT", "INT", "DEX", "LUK", "POW", "STA", "WIS", "SPL", "CON", "CRT"]#ROCalculator
                if label in stat_names:
                    bonus_label = QLabel("= ?")
                    bonus_label.setFixedWidth(160)
                    bonus_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    row_layout.addWidget(bonus_label)
                    self.stat_bonus_labels[label] = bonus_label
                    if label == "VIT":
                        self.input_fields["VIT"].editingFinished.connect(update_hp_sp_slider_display)
                    if label == "INT":
                        self.input_fields["INT"].editingFinished.connect(update_hp_sp_slider_display)
                
                if label == "JobLv":
                    bonus_label = QLabel(tr("label.reserved_unused"))
                    row_layout.addWidget(bonus_label)

                # ✅ 如果是 BaseLv，就加一個 QLabel 顯示素質點
                if label == "BaseLv":
                    self.stat_point_label = QLabel(tr("label.stat_points_empty"))
                    self.stat_point_label.setFixedWidth(180)
                    row_layout.addWidget(self.stat_point_label)

                    def update_stat_point():#取自ROCalculator
                        try:
                            lv = int(self.input_fields["BaseLv"].text())
                        except:
                            self.stat_point_label.setText(tr("label.stat_points_empty"))
                            return

                        # 直接從 JOB 下拉選單取得職業 ID
                        job_id = self.input_fields["JOB"].currentData()

                        # 計算素質點
                        total_pts = calculate_stat_points(lv, job_id)

                        used_pts = sum([
                            raising_stats(self.input_fields["STR"].text()),
                            raising_stats(self.input_fields["AGI"].text()),
                            raising_stats(self.input_fields["VIT"].text()),
                            raising_stats(self.input_fields["INT"].text()),
                            raising_stats(self.input_fields["DEX"].text()),
                            raising_stats(self.input_fields["LUK"].text())
                        ])
                        remain_pts = total_pts - used_pts
                        total_tpts = get_total_tstat_points(lv)
                        tstat_used = self.calculate_tstat_total_used()
                        tstat_remain = total_tpts - tstat_used

                        #self.stat_point_label.setText(f"（素質點：{total_pts} / 已用 {used_pts} / 剩餘 {remain_pts}｜特性點：{total_tpts} / 已用 {tstat_used} / 剩餘 {tstat_remain}）")
                        self.stat_point_label.setText(tr("label.remaining_stat_points", remain_pts=remain_pts, tstat_remain=tstat_remain))
                    # ❗ BaseLv 輸入時更新
                    field.textChanged.connect(update_stat_point)
                    self._update_stat_point_callback = update_stat_point  # ✅ 暫存回呼
                 # 🟣 隱藏「石碑」相關欄位
                if label in ["石碑開啟格數", "石碑精煉"]:
                    row_label.setVisible(False)
                    field.setVisible(False)
                    continue  # 不需要顯示在角色能力區     

            
            char_layout.addLayout(row_layout)
            char_layout.setAlignment(Qt.AlignTop)

        # 放在最後一個能力值 CRT 下方，各自獨立一行，不與標題列擠在一起。
        self.job_equip_checkbox = QCheckBox(tr("checkbox.merge_job_equipment_bonus"))
        self.job_equip_checkbox.toggled.connect(self.update_stat_bonus_display)
        char_layout.addWidget(self.job_equip_checkbox)

        # 職業加成預設套用；取消後，素質與傷害計算都只使用基礎值和裝備效果。
        self.include_job_bonus_checkbox = QCheckBox(
            tr("checkbox.include_job_stat_bonus", "套用職業加成素質")
        )
        self.include_job_bonus_checkbox.setChecked(True)
        self.include_job_bonus_checkbox.toggled.connect(self.update_stat_bonus_display)
        self.include_job_bonus_checkbox.toggled.connect(self.trigger_total_effect_update)
        char_layout.addWidget(self.include_job_bonus_checkbox)


        tab_widget.addTab(char_scroll, tr("tab.character_stats"))
        self.hpsp_checkbox.toggled.connect(update_hp_sp_slider_visibility)
        update_hp_sp_slider_visibility()
        
        def make_focus_func_focus(part_label, input_field, label_name):
            '''
            鎖定選擇的裝備、卡片、詞條欄位，如果為詞條就轉到函數分頁
            '''
            def focus(event):
                self.clear_current_edit()

                self.current_edit_part = f"{part_label} - {label_name}"
                self.current_edit_label.setText(tr("label.current_part_detail", part=part_label, label=label_name))
                self.unsync_button.setVisible(True)
                self.unsync_button2.setVisible(True)
                self.apply_to_note_button.setVisible(True)
                self.clear_field_button2.setVisible(True)
                self.apply_equip_button.setVisible(True)
                self.clear_field_button.setVisible(True)
                    
                self.set_edit_lock(part_label, label_name)
                input_field.setStyleSheet(
                    "background-color: palette(highlight); color: palette(highlighted-text);"
                )
                self._set_enchant_tool_target(
                    part_label, label_name, input_field.text().strip()
                )
                self._set_lapine_upgrade_tool_target(
                    part_label, label_name, input_field.text().strip()
                )
                self.search_input.setFocus()  # ✅ 把焦點移到搜尋欄
                # ✅ 若不是詞條，就切回裝備查詢分頁
                if label_name != "note":
                    self._activate_workspace_page(self.search_tab_page)

                text = input_field.text().strip()
                if text:
                    # 查詢欄保持空白；直接查看已裝備道具的完整 iteminfo，
                    # 候選清單仍依部位篩選，不把道具名稱寫入關鍵字。
                    self._select_item_in_search_by_name(text)
                else:
                    # 空欄位也要依新部位重建，不能沿用上一個欄位的候選清單。
                    if hasattr(self, "_item_search_timer"):
                        self._item_search_timer.stop()
                    was_blocked = self.search_input.blockSignals(True)
                    try:
                        self.search_input.clear()
                    finally:
                        self.search_input.blockSignals(was_blocked)

                    self.update_combobox()


                QLineEdit.mousePressEvent(input_field, event)
            return focus
                

        # === 分頁2：裝備設定 ===
        equip_page = QWidget()
        self.equip_page = equip_page
        equip_page_layout = QVBoxLayout(equip_page)
        equip_page_layout.setContentsMargins(0, 0, 0, 0)
        equip_page_layout.setSpacing(6)

        # ===== 上方固定快速定位列（不跟著捲）=====
        top_row = QHBoxLayout()

        title_label = QLabel(tr("label.equipment_card_settings"))
        top_row.addWidget(title_label)
        top_row.addStretch()

        self.part_nav_button = QToolButton()
        self.part_nav_button.setText(tr("button.quick_part_nav"))
        self.part_nav_button.setCursor(Qt.PointingHandCursor)
        self.part_nav_button.installEventFilter(self)
        top_row.addWidget(self.part_nav_button)

        equip_page_layout.addLayout(top_row)

        self.part_scroll_anim = None

        self.part_nav_hide_timer = QTimer(self)
        self.part_nav_hide_timer.setSingleShot(True)
        self.part_nav_hide_timer.timeout.connect(self._hide_part_nav_popup)

        # ===== 下方可捲動區 =====
        equip_scroll = QScrollArea()
        equip_scroll.setWidgetResizable(True)

        equip_inner = QWidget()
        equip_layout = QVBoxLayout(equip_inner)
        equip_scroll.setWidget(equip_inner)

        self.equip_scroll = equip_scroll
        self.refine_inputs_ui = {}
        visible_types = ["裝備", "影子", "服飾", "石碑", "寵物", "技能"]

        self._build_part_nav_popup(visible_types)

        equip_page_layout.addWidget(equip_scroll)

        for part_name, info in refine_parts.items():
            if info["type"] not in visible_types:
                continue

            slot_id = info["slot"]

            # =========================
            # 每個部位一個總容器
            # =========================
            part_container = QWidget()
            part_layout = QVBoxLayout(part_container)
            part_layout.setContentsMargins(0, 0, 0, 0)
            part_layout.setSpacing(4)

            part_ui = {}
            part_ui["container"] = part_container

            # 部位標題
            part_label = QLabel(part_name)
            part_layout.addWidget(part_label)
            part_ui["label"] = part_label

            # ▶️ 儲存 / 載入 / 下拉 / 刪除控制列
            preset_row = QHBoxLayout()

            preset_name_input = QLineEdit()
            preset_name_input.setPlaceholderText(tr("placeholder.save_name"))
            preset_name_input.setFixedWidth(160)

            save_btn = QPushButton(tr("button.save"))
            save_btn.setFixedWidth(40)
            save_btn.clicked.connect(lambda _, p=part_name: self.save_preset(p))

            manage_btn = QPushButton(tr("button.load_equipment"))
            manage_btn.clicked.connect(lambda _, p=part_name: self.open_save_manager(p))
            part_ui["manage_btn"] = manage_btn

            preset_row.addWidget(preset_name_input)
            preset_row.addWidget(save_btn)
            preset_row.addWidget(manage_btn)

            part_layout.addLayout(preset_row)

            part_ui["preset_input"] = preset_name_input

            # ▶️ 裝備欄位 + 清空
            equip_container = QWidget()
            equip_row_layout = QHBoxLayout(equip_container)
            equip_row_layout.setContentsMargins(0, 0, 0, 0)

            equip_input = QLineEdit()
            equip_input.setReadOnly(True)

            if part_name == "符文石碑":
                equip_input.setPlaceholderText(tr("placeholder.rune_name"))
            elif part_name == "寵物蛋":
                equip_input.setPlaceholderText(tr("placeholder.pet_name"))
            elif part_name == "投擲物品":
                equip_input.setPlaceholderText(tr("placeholder.throwable_name"))
            else:
                equip_input.setPlaceholderText(tr("placeholder.equipment_name"))

            equip_input.setMinimumWidth(100)
            equip_input.mousePressEvent = make_focus_func_focus(part_name, equip_input, "裝備")

            lapine_upgrade_btn = QPushButton(tr("button.enchant", "附魔"))
            lapine_upgrade_btn.setFixedWidth(40)
            lapine_upgrade_btn.setToolTip(
                "開啟 附加能力附魔資料"
            )
            lapine_upgrade_btn.setVisible(False)
            lapine_upgrade_btn.clicked.connect(
                lambda _, p=part_name: self.open_part_lapine_upgrade_tool(p)
            )

            clear_equip_btn = QPushButton(tr("button.clear"))
            clear_equip_btn.setFixedWidth(40)
            clear_equip_btn.clicked.connect(self.clear_global_state)
            clear_equip_btn.clicked.connect(lambda _, field=equip_input: [field.clear(), self.trigger_total_effect_update()])

            equip_row_layout.addWidget(equip_input)
            equip_row_layout.addWidget(clear_equip_btn)

            # ▶️ 精煉欄位
            refine_input = SelectAllOnFocusLineEdit()
            refine_input.setPlaceholderText(tr("placeholder.refine"))
            refine_input.setMaximumWidth(40)
            refine_input.setText("0")
            # 精煉值可能影響套裝門檻，輸入時就排程重算，不必等游標離開欄位。
            refine_input.textChanged.connect(self.trigger_total_effect_update)
            equip_row_layout.addWidget(refine_input)

            # ▶️ 階級下拉
            grade_combo = NoWheelComboBox()
            if part_name == "符文石碑":
                grade_combo.addItems(["0", "1", "2", "3", "4", "5", "6"])
                grade_combo.setMaximumWidth(50)
            elif part_name == "寵物蛋":
                grade_combo.addItems([tr("pet.intimacy.very_unfamiliar"), tr("pet.intimacy.slightly_unfamiliar"), tr("pet.intimacy.normal"), tr("pet.intimacy.slightly_close"), tr("pet.intimacy.very_close")])
                grade_combo.setMaximumWidth(95)
            else:
                grade_combo.addItems(["N", "D", "C", "B", "A"])
                grade_combo.setMaximumWidth(50)

            grade_combo.currentIndexChanged.connect(self.trigger_total_effect_update)
            equip_row_layout.addWidget(grade_combo)

            part_layout.addWidget(equip_container)

            part_ui["equip"] = equip_input
            part_ui["lapine_upgrade_button"] = lapine_upgrade_btn
            part_ui["equip_container"] = equip_container
            part_ui["refine"] = refine_input
            part_ui["grade"] = grade_combo

            self.input_fields[part_name] = refine_input
            self.input_fields[f"{part_name}_階級"] = grade_combo

            # 🟢 特例：符文石碑 → 同步階級與精煉到 stat_fields
            if part_name == "符文石碑":

                def sync_stone_slots_delayed():
                    val_field = self.refine_inputs_ui["符文石碑"]["grade"]
                    grade_text = val_field.currentText().strip()
                    try:
                        grade_val = int(grade_text)
                    except ValueError:
                        grade_val = val_field.currentIndex()

                    stone_slot_field = self.input_fields.get("石碑開啟格數")
                    if stone_slot_field:
                        stone_slot_field.blockSignals(True)
                        stone_slot_field.setText(str(grade_val))
                        stone_slot_field.blockSignals(False)
                    self.trigger_total_effect_update()

                def sync_stone_slots(*_):
                    QTimer.singleShot(0, sync_stone_slots_delayed)

                def sync_stone_refine():
                    val_field = self.refine_inputs_ui["符文石碑"]["refine"]
                    text_val = val_field.text().strip()
                    try:
                        val = int(text_val)
                    except ValueError:
                        val = 0

                    stone_refine_field = self.input_fields.get("石碑精煉")
                    if stone_refine_field:
                        stone_refine_field.blockSignals(True)
                        stone_refine_field.setText(str(val))
                        stone_refine_field.blockSignals(False)
                    self.trigger_total_effect_update()

                equip_input.textChanged.connect(lambda *_: QTimer.singleShot(0, self._sync_rune_grade_limit))
                grade_combo.currentIndexChanged.connect(sync_stone_slots)
                refine_input.textChanged.connect(sync_stone_refine)

            # ▶️ 卡片欄位們 + 清空按鈕
            card_inputs = []
            card_containers = []
            enchant_buttons = []

            for i in range(4):
                card_row_layout = QHBoxLayout()
                card_row_layout.setSpacing(0)
                card_row_layout.setContentsMargins(0, 0, 0, 0)

                card_input = QLineEdit()
                card_input.setReadOnly(True)
                card_input.setPlaceholderText(tr("placeholder.card", index=i+1))
                card_input.mousePressEvent = make_focus_func_focus(part_name, card_input, f"卡片{i+1}")

                enchant_slot_btn = QPushButton(tr("button.enchant", "附魔"))
                enchant_slot_btn.setFixedWidth(40)
                enchant_slot_btn.setToolTip(
                    tr(
                        "tooltip.open_equipment_enchant_slot",
                        "開啟此裝備第{slot}洞的附魔工具",
                        slot=i + 1,
                    )
                )
                enchant_slot_btn.setVisible(False)
                enchant_slot_btn.clicked.connect(
                    lambda _, p=part_name, sid=i: self.open_part_enchant_tool(p, sid)
                )

                clear_card_btn = QPushButton(tr("button.clear"))
                clear_card_btn.setFixedWidth(40)
                clear_card_btn.clicked.connect(self.clear_global_state)
                clear_card_btn.clicked.connect(lambda _, field=card_input: [field.clear(), self.trigger_total_effect_update()])

                card_row_layout.addWidget(card_input)
                card_row_layout.addWidget(enchant_slot_btn)
                card_row_layout.addWidget(clear_card_btn)

                card_container = QWidget()
                card_container.setLayout(card_row_layout)
                part_layout.addWidget(card_container)

                card_inputs.append(card_input)
                card_containers.append(card_container)
                enchant_buttons.append(enchant_slot_btn)

            # ▶️ 詞條欄位（多行文字）+ 清空
            note_text = QTextEdit()
            note_text.setPlaceholderText(tr("placeholder.lua_function"))
            note_text.setObjectName(f"{part_name}-函數")
            note_text.setFixedSize(260, 20)
            note_text.setContentsMargins(0, 0, 0, 0)
            note_text.setReadOnly(True)
            note_text.setVisible(False)
            note_text.textChanged.connect(self.on_function_text_changed)

            note_text_ui = QTextEdit()
            note_text_ui.setPlaceholderText(tr("placeholder.custom_option_effect"))
            note_text_ui.setObjectName(f"{part_name}-詞條")
            # 高度保留原有設定；寬度跟隨卡片列伸縮，緊貼右側操作按鈕。
            note_text_ui.setFixedHeight(20)
            note_text_ui.setMinimumWidth(0)
            note_text_ui.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            note_text_ui.setContentsMargins(0, 0, 0, 0)
            note_text_ui.setReadOnly(True)
            note_text_ui.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            note_text_ui.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            note_text_ui.mousePressEvent = lambda event, p=part_name, w=note_text_ui, u=note_text: self.handle_note_text_clicked(event, p, w, u)

            clear_note_btn = QPushButton(tr("button.clear"))
            clear_note_btn.setFixedWidth(40)
            clear_note_btn.clicked.connect(self.clear_global_state)
            clear_note_btn.clicked.connect(lambda _, field=note_text: [field.clear(), self.trigger_total_effect_update()])

            # 詞條區：
            # 左側 = 紅色詞條 BOX
            # 右側 = 按鈕上下排列：附魔在上、清空在下
            #
            #   ┌──────────────────────┐ [附魔]
            #   │ 詞條內容             │
            #   │                      │
            #   └──────────────────────┘ [清空]
            note_container = QWidget()
            note_container_layout = QHBoxLayout(note_container)
            note_container_layout.setContentsMargins(0, 0, 0, 0)
            note_container_layout.setSpacing(0)

            # 真正 Lua 文字欄仍保留，但本來就是隱藏的，不需要佔 layout 空間。
            note_container_layout.addWidget(note_text_ui, 1)

            note_button_column = QWidget()
            note_button_column.setFixedWidth(40)
            note_button_layout = QVBoxLayout(note_button_column)
            note_button_layout.setContentsMargins(0, 0, 0, 0)
            note_button_layout.setSpacing(3)

            note_button_layout.addWidget(lapine_upgrade_btn, 0, Qt.AlignTop)
            note_button_layout.addStretch(1)
            note_button_layout.addWidget(clear_note_btn, 0, Qt.AlignBottom)

            note_container_layout.addWidget(note_button_column, 0)
            note_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

            part_layout.addWidget(note_container)

            part_ui["note"] = note_text
            part_ui["note_ui"] = note_text_ui
            part_ui["note_container"] = note_container
            part_ui["note_button_column"] = note_button_column
            part_ui["cards"] = card_inputs
            part_ui["card_containers"] = card_containers
            part_ui["enchant_buttons"] = enchant_buttons

            # 最後再把整個部位丟進主 layout
            equip_layout.addWidget(part_container)

            self.refine_inputs_ui[part_name] = part_ui
            # 裝備、卡片及附魔共用原有的重算流程，也涵蓋直接清空欄位的情況。
            equip_input.textChanged.connect(self.trigger_total_effect_update)
            equip_input.textChanged.connect(self._schedule_item_search)
            equip_input.textChanged.connect(
                lambda text, p=part_name: self._update_enchant_button_for_part(p, text)
            )
            equip_input.textChanged.connect(
                lambda text, p=part_name: self._update_lapine_upgrade_button_for_part(p, text)
            )
            equip_input.textChanged.connect(
                lambda _text, p=part_name: self._sync_open_enchant_tool_context(p)
            )
            equip_input.textChanged.connect(
                lambda _text, p=part_name: self._sync_open_lapine_upgrade_tool_context(p)
            )
            for card_input in card_inputs:
                card_input.textChanged.connect(self.trigger_total_effect_update)
                card_input.textChanged.connect(
                    lambda _text, p=part_name: self._sync_open_enchant_tool_context(p)
                )
            self._update_enchant_button_for_part(part_name, equip_input.text())
            self._update_lapine_upgrade_button_for_part(part_name, equip_input.text())
            self.refresh_presets(part_name)

            # 🟢 特例：符文石碑 / 寵物蛋 / 投擲物品 → 隱藏卡片與詞條欄位
            if part_name in ("符文石碑", "寵物蛋", "投擲物品"):
                for w in part_ui["card_containers"]:
                    w.setVisible(False)

                if "note_container" in part_ui:
                    part_ui["note_container"].setVisible(False)

                if part_name == "投擲物品":
                    part_ui["refine"].setVisible(False)
                    part_ui["grade"].setVisible(False)

                if part_name == "寵物蛋" and "refine" in part_ui:
                    part_ui["refine"].setVisible(False)

            # 技能只顯示詞條
            if part_name == "技能":
                part_ui["equip_container"].setVisible(False)

                for w in part_ui["card_containers"]:
                    w.setVisible(False)

                part_ui["refine"].setVisible(False)
                part_ui["grade"].setVisible(False)

        tab_widget.addTab(equip_page, tr("tab.equipment_settings"))
        
        # 建立 UI 時保存部位設定
        self.refine_parts = refine_parts

        # === 新增技能分頁（含搜尋） ===
        skill_page = QWidget()
        skill_layout = QVBoxLayout(skill_page)

        # 搜尋欄位
        search_layout = QHBoxLayout()
        search_label = QLabel(tr("label.search_skill_food"))
        self.skill_search_bar = QLineEdit()
        self.skill_search_bar.setPlaceholderText(tr("placeholder.search_skill_food"))
        self.skill_search_bar.textChanged.connect(self.filter_skill_list)
        search_layout.addWidget(search_label)
        search_layout.addWidget(self.skill_search_bar)
        skill_layout.addLayout(search_layout)

        # 技能清單區塊（可滾動）
        self.skill_checkbox_area = QWidget()
        self.skill_checkbox_layout = QVBoxLayout(self.skill_checkbox_area)
        self.skill_checkbox_layout.setAlignment(Qt.AlignTop)

        self.rebuild_skill_tab()

            

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.skill_checkbox_area)

        # ✅ 讓技能清單填滿底部空間
        skill_layout.addWidget(scroll, stretch=1)

        # 加入主分頁，並保存分頁物件與索引供勾選數量即時更新。
        tab_widget.addTab(skill_page, tr("tab.buff_skill_food"))
        self.update_skill_food_tab_checked_count()


        # 先把 tab_widget 存起來（可選）
        self.left_tabs = tab_widget

        # ✅ 用一個容器把「tab + 狀態」上下包在一起
        left_panel = QWidget()
        left_panel.setObjectName("leftWorkspacePanel")
        left_panel.setMinimumWidth(290)

        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)

        # 上：三個分頁
        left_layout.addWidget(self.left_tabs, stretch=1)

        # 下：狀態區
        self.status_box = QGroupBox("攻速／詠唱資訊 [括弧內為技能需求秒數]")
        self.status_box.setObjectName("nextStatusSummary")
        self.status_box.setMinimumHeight(0)
        status_layout = QVBoxLayout(self.status_box)

        # 素質無詠固定顯示，永遠不受「長條／文字」選單影響。
        self.DEX_INT_265_label = QLabel(tr("label.instant_cast_calc"))
        status_layout.addWidget(self.DEX_INT_265_label)

        # 只有固／變詠、共通延遲／冷卻、ASPD 資訊參與模式切換。
        cast_mode_row = QHBoxLayout()
        cast_mode_row.setContentsMargins(0, 0, 0, 0)
        cast_mode_row.addWidget(QLabel("資訊顯示："))
        # 兩顆互斥切換按鈕；選中狀態會持續亮起，不使用下拉選單。
        self.cast_bar_mode_bar_button = QPushButton("長條")
        self.cast_bar_mode_text_button = QPushButton("文字")
        self.cast_bar_mode_button_group = QButtonGroup(self.status_box)
        self.cast_bar_mode_button_group.setExclusive(True)
        for mode, button in (("bar", self.cast_bar_mode_bar_button),
                             ("text", self.cast_bar_mode_text_button)):
            button.setCheckable(True)
            button.setMinimumWidth(55)
            button.setToolTip("顯示進度條" if mode == "bar" else "顯示原本的固／變詠、延遲／冷卻、ASPD 文字")
            self.cast_bar_mode_button_group.addButton(button)
            button.clicked.connect(lambda checked=False, m=mode: self._on_cast_bar_mode_changed(m))
            cast_mode_row.addWidget(button)
        cast_mode_row.addStretch(1)
        status_layout.addLayout(cast_mode_row)

        # 文字模式：僅顯示固／變詠、延遲／冷卻、ASPD 原有數值。
        # 保留 QLabel 參照，原本的計算／setText 更新入口不變。
        self.cast_status_text = QWidget(self.status_box)
        status_text_layout = QVBoxLayout(self.cast_status_text)
        status_text_layout.setContentsMargins(0, 0, 0, 0)
        status_text_layout.setSpacing(status_layout.spacing())
        self.fix_label = QLabel("fix")
        status_text_layout.addWidget(self.fix_label)
        self.Delay_label = QLabel("Delay")
        status_text_layout.addWidget(self.Delay_label)
        self.ASPD_label = QLabel("ASPD")
        status_text_layout.addWidget(self.ASPD_label)
        status_layout.addWidget(self.cast_status_text)

        # 長條模式：只列出非 0 秒的詠唱、共通延遲、技能冷卻、攻速。
        self.cast_bar = CastBarWidget(self)
        self.cast_bar._cast_info_host = self
        status_layout.addWidget(self.cast_bar)
        self.cast_bar_mode_bar_button.setChecked(self.cast_bar_display_mode == "bar")
        self.cast_bar_mode_text_button.setChecked(self.cast_bar_display_mode == "text")
        self._update_cast_info_visibility()
        left_layout.addWidget(self.status_box, stretch=0)

        # ✅ 只加 left_panel 進去
        self.workspace_splitter.addWidget(left_panel)


        

        # ===== 中間：裝備查詢區塊 =====
        # 建立 TabWidget
        self.tab_widget = MovableWorkspaceTabWidget()  # 保留既有程式中對中欄分頁的引用
        self.center_tabs = self.tab_widget
        self.center_tabs.setObjectName("centerWorkspaceTabs")

        # ====== 原本裝備查詢頁 ======
        middle_widget = QWidget()
        middle_layout = QVBoxLayout(middle_widget)
        # ...原本裝備查詢內容塞進 middle_layout...
        middle_scroll = QScrollArea()
        middle_scroll.setWidgetResizable(True)
        middle_scroll.setWidget(middle_widget)
        middle_scroll.setMinimumWidth(300)

        equip_tab = QWidget()
        equip_layout = QVBoxLayout(equip_tab)
        equip_layout.addWidget(middle_scroll)
        self.tab_widget.addTab(equip_tab, tr("tab.equipment_search"))


        # ▶️ 編輯狀態 + 解除同步按鈕 + 全域精煉選單
        edit_status_layout = QHBoxLayout()
        self.current_edit_label = QLabel(tr("label.current_part"))

        self.unsync_button = QPushButton(tr("button.unlock"))
        self.unsync_button.setVisible(False)
        self.unsync_button.clicked.connect(self.clear_global_state)
        self.unsync_button.clicked.connect(self.clear_current_edit)
        self.unsync_button.clicked.connect(lambda: (setattr(self, "_last_calc_state", None), self.trigger_total_effect_update()))
        # ▶️ 套用按鈕
        self.apply_equip_button = QPushButton(tr("button.apply"))
        self.apply_equip_button.clicked.connect(self.clear_global_state)
        self.apply_equip_button.clicked.connect(self.apply_selected_equip)     
        self.apply_equip_button.clicked.connect(lambda: (setattr(self, "_last_calc_state", None), self.trigger_total_effect_update()))
        self.apply_equip_button.setVisible(False)
        
        self.clear_field_button = QPushButton(tr("button.clear"))
        self.clear_field_button.clicked.connect(self.clear_global_state)
        self.clear_field_button.clicked.connect(self.clear_selected_field)  
        self.clear_field_button.clicked.connect(lambda: (setattr(self, "_last_calc_state", None), self.trigger_total_effect_update()))
        self.clear_field_button.setVisible(False)


        # ✅ 全域精煉與階級欄位
        self.global_refine_input = SelectAllOnFocusLineEdit()
        self.global_refine_input.setPlaceholderText(tr("placeholder.global_refine"))
        self.global_refine_input.setMaximumWidth(40)

        self.global_grade_combo = QComboBox()
        self.global_grade_combo.addItems(["N", "D", "C", "B", "A"])
        self.global_grade_combo.setMaximumWidth(50)
        self.global_refine_input.textChanged.connect(self.display_item_info)
        self.global_grade_combo.currentIndexChanged.connect(self.display_item_info)

        # 預設隱藏（只有在未編輯狀態時顯示）
        self.global_refine_input.setVisible(True)
        self.global_grade_combo.setVisible(True)

        
        # 擺進橫向排版
        edit_status_layout.addWidget(self.current_edit_label)
        edit_status_layout.addWidget(self.clear_field_button)
        edit_status_layout.addWidget(self.apply_equip_button)
        edit_status_layout.addWidget(self.unsync_button)
        edit_status_layout.addWidget(self.global_refine_input)
        edit_status_layout.addWidget(self.global_grade_combo)

        middle_layout.addLayout(edit_status_layout)
        def add_labeled_row(layout, label_text, widget, label_width=80):
            row = QHBoxLayout()
            label = QLabel(label_text)
            label.setFixedWidth(label_width)
            label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row.addWidget(label)
            row.addWidget(widget)
            layout.addLayout(row)

        # 使用函式新增橫向排列項目
        search_widget = QWidget()
        search_row = QHBoxLayout(search_widget)
        search_row.setContentsMargins(0, 0, 0, 0)
        search_row.addWidget(self.search_input, 1)
        self.force_all_items_checkbox = QCheckBox("搜尋全部物品並強制計算")
        self.force_all_items_checkbox.setChecked(bool(getattr(self, "load_kro_equipment_data", False)))
        if getattr(self, "load_kro_equipment_data", False):
            self.force_all_items_checkbox.setEnabled(False)
        self.force_all_items_checkbox.setToolTip("搜尋全部已載入物品並強制計算，略過部位、左右、寵物蛋與服飾石名稱限制。")
        self.force_all_items_checkbox.toggled.connect(self._on_force_all_items_toggled)
        search_row.addWidget(self.force_all_items_checkbox)
        add_labeled_row(middle_layout, "查詢關鍵字", search_widget)
        add_labeled_row(middle_layout, "符合項目", self.result_box)
        
        # 物品下拉選單右側提供 Divine Pride 外部資料連結。
        result_selector_widget = QWidget()
        result_selector_layout = QHBoxLayout(result_selector_widget)
        result_selector_layout.setContentsMargins(0, 0, 0, 0)
        result_selector_layout.setSpacing(6)
        result_selector_layout.addWidget(self.divine_pride_button)
        result_selector_layout.addWidget(self.translate_desc_button)
        middle_layout.addWidget(result_selector_widget)
        #add_labeled_row(middle_layout, "中文名稱", self.name_field)
        #add_labeled_row(middle_layout, "韓文名稱", self.kr_name_field)
        #add_labeled_row(middle_layout, "鑲嵌孔數", self.slot_field)
        #middle_layout.addWidget(QLabel("物品說明"))
        middle_layout.addWidget(self.desc_text)
        middle_layout.addWidget(QLabel(tr("label.set_list")))
        self.Combi_text.setFixedHeight(160)
        middle_layout.addWidget(self.Combi_text)
        self.btn_recompile = QPushButton(tr("button.recompile_items"))
        self.btn_recompile.clicked.connect(self.recompile)
        #middle_layout.addWidget(self.btn_recompile)
        #self.btn_recompile.setVisible(False)#重新編譯先隱藏

        # 限制寬度，但允許在範圍內隨視窗伸縮
        self.result_box.setMinimumWidth(220)
        self.result_box.setMaximumWidth(420)
        self.result_box.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Fixed
        )

        # 不要讓最長的項目決定 ComboBox 的寬度
        self.result_box.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.result_box.setMinimumContentsLength(20)

        # 下拉清單文字過長時顯示 ...
        self.result_box.view().setTextElideMode(Qt.ElideRight)


        # ====== 技能指令分頁 ======
        function_tab = QWidget()
        function_layout = QVBoxLayout(function_tab)

        # 建立第1個橫向 layout（標籤 + 解鎖）
        edit_function_layout = QHBoxLayout()

        self.function_selector = QComboBox()
        self.function_selector.setMaximumWidth(200)

        self.se_function = QLabel(tr("label.select_function"))
        self.unsync_button2 = QPushButton(tr("button.unlock"))
        self.unsync_button2.setVisible(False)
        self.unsync_button2.clicked.connect(self.clear_global_state)
        self.unsync_button2.clicked.connect(self.clear_current_edit)
        self.unsync_button2.clicked.connect(lambda: (setattr(self, "_last_calc_state", None), self.trigger_total_effect_update()))
        self.apply_to_note_button = QPushButton(tr("button.apply_to_option"))
        self.apply_to_note_button.setVisible(False)
        self.apply_to_note_button.clicked.connect(self.clear_global_state)
        self.apply_to_note_button.clicked.connect(self.apply_result_to_note)
        self.apply_to_note_button.clicked.connect(lambda: (setattr(self, "_last_calc_state", None), self.trigger_total_effect_update()))


        
        self.clear_field_button2 = QPushButton(tr("button.clear"))
        self.clear_field_button2.clicked.connect(self.clear_global_state)
        self.clear_field_button2.clicked.connect(self.clear_selected_field)
        self.clear_field_button2.clicked.connect(lambda: (setattr(self, "_last_calc_state", None), self.trigger_total_effect_update()))
        
        self.clear_field_button2.setVisible(False)

        # 🔍 建立全域技能搜尋欄位（放在你想要的位置）
        self.skill_search_input = QLineEdit()
        self.skill_search_input.setPlaceholderText(tr("placeholder.search_skill"))
        self.skill_search_input.setVisible(False)
        
        
        edit_function_layout.addWidget(self.se_function)
        edit_function_layout.addWidget(self.skill_search_input)
        edit_function_layout.addWidget(self.clear_field_button2)
        edit_function_layout.addWidget(self.apply_to_note_button)

        edit_function_layout.addWidget(self.unsync_button2)
        function_layout.addLayout(edit_function_layout)

        # ✅ 建立第2個橫向 layout（函數選單 + 參數欄位）
        edit_function_layout2 = QHBoxLayout()  # 你漏了這行

        edit_function_layout2.addWidget(self.function_selector)


        # ✅ 參數區改用 HBoxLayout
        self.param_layout = QHBoxLayout()
        self.param_widgets = []
        edit_function_layout2.addLayout(self.param_layout)

        function_layout.addLayout(edit_function_layout2)

        # ===== 條件產生器：與下方 FunctionSyntaxTextEdit 共用 CONDITION_* 定義 =====
        # 分成兩行，避免條件列把視窗橫向撐得太長。
        # 第一行：條件種類 + 左值
        # 第二行：比較運算子 + 右值 + 插入按鈕
        condition_layout = QVBoxLayout()
        condition_layout.setContentsMargins(0, 0, 0, 0)
        condition_layout.setSpacing(3)

        condition_row1 = QHBoxLayout()
        condition_row1.addWidget(QLabel("條件："))

        self.condition_kind_combo = QComboBox()
        self.condition_kind_combo.setFixedWidth(95)
        self.condition_kind_combo.addItem("IF", "if")
        self.condition_kind_combo.addItem("ELIF / ELSEIF", "elseif")
        self.condition_kind_combo.addItem("ELSE", "else")
        self.condition_kind_combo.addItem("END", "end")
        condition_row1.addWidget(self.condition_kind_combo)

        self.condition_left_combo = QComboBox()
        self.condition_left_combo.setEditable(True)
        self.condition_left_combo.setMinimumWidth(260)
        self.condition_left_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.condition_left_combo.setMinimumContentsLength(24)
        for spec in CONDITION_VALUE_DEFS.values():
            self.condition_left_combo.addItem(spec["label"], spec["syntax"])
        if self.condition_left_combo.count() > 0:
            self.condition_left_combo.setEditText(str(self.condition_left_combo.itemData(0)))
        condition_row1.addWidget(self.condition_left_combo, 1)
        #condition_layout.addLayout(condition_row1)#先隱藏 ui調整後再開啟

        # 從 == / >= / <= ... 開始換到第二行。
        condition_row2 = QHBoxLayout()

        self.condition_operator_combo = QComboBox()
        self.condition_operator_combo.setFixedWidth(115)
        for op, label in CONDITION_OPERATORS.items():
            self.condition_operator_combo.addItem(f"{op}  {label}", op)
        condition_row2.addWidget(self.condition_operator_combo)

        self.condition_right_input = QLineEdit()
        self.condition_right_input.setPlaceholderText("數值 / 變數 / 公式")
        self.condition_right_input.setMinimumWidth(120)
        condition_row2.addWidget(self.condition_right_input, 1)

        self.condition_gen_button = QPushButton("插入條件")
        condition_row2.addWidget(self.condition_gen_button)
        condition_layout.addLayout(condition_row2)

        #function_layout.addLayout(condition_layout)#先隱藏 ui調整後再開啟

        # 按鈕
        self.gen_button = QPushButton(tr("button.generate"))
        function_layout.addWidget(self.gen_button)
        # 結果輸出
        self.result_output = FunctionSyntaxTextEdit()
        self.result_output.set_function_defs(function_defs)
        self.update_function_autocomplete_maps()
        #self.result_output.setReadOnly(True)
        function_layout.addWidget(QLabel(tr("label.generated_syntax")))
        function_layout.addWidget(self.result_output)

        # 加入這段到合適 layout 中（中間區塊）
        self.syntax_result_label = QLabel(tr("label.syntax_parse_result"))
        self.syntax_result_box = QTextEdit()
        self.syntax_result_box.setReadOnly(True)

        function_layout.addWidget(self.syntax_result_label)
        function_layout.addWidget(self.syntax_result_box)

        # 分頁加入
        self.tab_widget.addTab(function_tab, tr("tab.function_commands"))
        self.tab_widget.addTab(self._build_trigger_tab(), "觸發能力 (0)")

        # # ===== 中間：RO 傷害視覺化（本機 GRF，唯讀） =====
        # # 僅在首次開啟分頁時建立 GRF 索引，避免拖慢主畫面初始化。
        # self.damage_visualizer = DamageVisualizer(get_app_base_dir(), self)
        # self.damage_visualizer_scroll = QScrollArea(self)
        # self.damage_visualizer_scroll.setWidgetResizable(True)
        # self.damage_visualizer_scroll.setFrameShape(QFrame.Shape.NoFrame)
        # self.damage_visualizer_scroll.setWidget(self.damage_visualizer)
        # self.damage_visualizer_tab_index = self.tab_widget.addTab(
        #     self.damage_visualizer_scroll, "傷害視覺化"
        # )
        # self.center_tabs.currentChanged.connect(self._on_damage_visualizer_tab_changed)
        self.workspace_splitter.addWidget(self.center_tabs)

        # 預先初始化一次

        


        # ===== 右側：模擬結果 + 裝備原始屬性 =====
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)

        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setWidget(right_widget)
        right_scroll.setObjectName("rightWorkspacePanel")
        right_scroll.setMinimumWidth(300)


        # ===== Timer =====
        self._calc_timer = QTimer(self)
        self._calc_timer.setSingleShot(True)
        self._calc_timer.setInterval(80)
        self._calc_timer.timeout.connect(self._start_background_equipment_update)


        # ===== 裝備原始內容 =====
        self.equip_text_label = QLabel(tr("label.raw_equipment_text"))
        right_layout.addWidget(self.equip_text_label)

        right_layout.addWidget(self.equip_text)
        self.equip_text.setFixedHeight(160)

        right_layout.addWidget(self.combi_raw_text)
        self.combi_raw_text.setFixedHeight(160)


        # ===== 效果解析 + 計算狀態，同一列 =====
        sim_effect_title_layout = QHBoxLayout()

        sim_effect_title_layout.addWidget(self.sim_effect_label)

        sim_effect_title_layout.addStretch()

        self.calc_status_label = CalculationStatusLabel("")
        self.calc_status_label.setMinimumWidth(120)
        self.calc_status_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        sim_effect_title_layout.addWidget(self.calc_status_label)

        right_layout.addLayout(sim_effect_title_layout)


        # === 效果解析分頁（兩個頁籤） ===
        self.sim_tabs = MovableWorkspaceTabWidget()
        right_layout.addWidget(self.sim_tabs)

        # 分頁1：單件裝備效果
        self.sim_effect_text = QTextEdit()
        self.sim_effect_text.setReadOnly(True)
        self.sim_tabs.addTab(self.sim_effect_text, tr("tab.current_equipment_effect"))

        # 分頁2：總合套裝效果
        self.combo_effect_text = QTextEdit()
        self.combo_effect_text.setReadOnly(True)
        self.sim_tabs.addTab(self.combo_effect_text, tr("tab.overall_set_effect"))
        
        
        # 建立 總效果分頁 的容器
        total_tab_layout = QVBoxLayout()
        total_filter_input_sort_mode_combo = QHBoxLayout()

        # 🔍 篩選輸入欄
        self.total_filter_input = QLineEdit()
        self.total_filter_input.setPlaceholderText(tr("placeholder.filter_total_effect"))
        self.total_filter_input.textChanged.connect(self.update_total_effect_display)        
        total_filter_input_sort_mode_combo.addWidget(self.total_filter_input)
        
        # 排序方式下拉選單
        self.sort_mode_combo = QComboBox()
        self.sort_mode_combo.addItems([
            "來源順序",          
            "依名稱",
            "增傷詞條",
            "ROCalculator輸入"
        ])
        self.sort_mode_combo.setCurrentText("增傷詞條")  # ✅ 預設選這個
        self.sort_mode_combo.currentIndexChanged.connect(self.trigger_total_effect_update)
        total_filter_input_sort_mode_combo.addWidget(self.sort_mode_combo)
        total_tab_layout.addLayout(total_filter_input_sort_mode_combo)
        
        # 📄 整體總效果文字框
        self.total_effect_text = QTextEdit()
        self.total_effect_text.setReadOnly(True)        
        total_tab_layout.addWidget(self.total_effect_text)

        # 將 layout 放進 QWidget，再加進分頁
        total_tab_widget = QWidget()
        total_tab_widget.setLayout(total_tab_layout)
        self.sim_tabs.addTab(total_tab_widget, tr("tab.overall_total_effect"))


        # 模擬效果隱藏選項
        self.hide_unrecognized_checkbox = QCheckBox(tr("checkbox.hide_unrecognized"))
        self.hide_unrecognized_checkbox.setChecked(True)  # 預設勾選
        
        # 「隱藏辨識內容」會改變 parser 診斷輸出，所以仍然要完整重算。
        # 同時刷新「目前裝備效果」，避免該頁停在切換前的內容。
        self.hide_unrecognized_checkbox.stateChanged.connect(self.trigger_total_effect_update)
        self.hide_unrecognized_checkbox.stateChanged.connect(
            self.refresh_current_item_effect_preview
        )
        #不控制裝備屬性原始內容顯示就註解掉下面那行
        self.hide_unrecognized_checkbox.stateChanged.connect(self.toggle_equip_text_visibility)
        right_layout.addWidget(self.hide_unrecognized_checkbox)
        
        # 效果解析下方
        self.hide_physical_checkbox = QCheckBox(tr("checkbox.hide_physical"))
        self.hide_magical_checkbox = QCheckBox(tr("checkbox.hide_magical"))
        
        # 純顯示選項：不重算 effect_dict / 傷害。
        # 整體效果與「目前裝備效果」預覽都同步刷新。
        self.hide_physical_checkbox.stateChanged.connect(self.update_effect_visibility_display)
        self.hide_magical_checkbox.stateChanged.connect(self.update_effect_visibility_display)
        self.hide_physical_checkbox.stateChanged.connect(
            self.refresh_current_item_effect_preview
        )
        self.hide_magical_checkbox.stateChanged.connect(
            self.refresh_current_item_effect_preview
        )
        # ✅ 套裝來源顯示勾選框
        self.show_combo_source_checkbox = QCheckBox(tr("checkbox.show_source"))
        self.show_combo_source_checkbox.setChecked(True)  # 預設勾選
        
        self.show_combo_source_checkbox.stateChanged.connect(self.trigger_total_effect_update)
        #self.show_combo_source_checkbox.stateChanged.connect(self.display_all_effects)

        # 減傷倍率下拉選單
        self.damage_reduction_label = QLabel(tr("label.damage_reduction"))
        self.damage_reduction_combobox = QComboBox()
        self.damage_reduction_combobox.addItems(["100%" ,"10%", "1%", "0.1%"])
        self.damage_reduction_combobox.setCurrentIndex(0)
        self.damage_reduction_combobox.currentIndexChanged.connect(self.trigger_total_effect_update)  # 有需要就綁定 signal

        
        

        checkbox_layout = QHBoxLayout()
        checkbox_layout.addWidget(self.hide_unrecognized_checkbox)
        checkbox_layout.addWidget(self.show_combo_source_checkbox)
        checkbox_layout.addWidget(self.hide_physical_checkbox)
        checkbox_layout.addWidget(self.hide_magical_checkbox)
        checkbox_layout.addWidget(self.damage_reduction_label)
        checkbox_layout.addWidget(self.damage_reduction_combobox)
        
        right_layout.addLayout(checkbox_layout)

        # 建立新分頁：傷害計算
        self.custom_calc_tab = QWidget()
        layout = QVBoxLayout(self.custom_calc_tab)
        margins = layout.contentsMargins()
        margins.setTop(2)
        layout.setContentsMargins(margins)

        # 多行文字框
        #self.custom_calc_box = QTextEdit()
        #layout.addWidget(self.custom_calc_box)
        
        # 多行文字框
        self.custom_calc_box = QTextEdit()
        monospace_font = QFont("MingLiU")  # 或你喜歡的等寬字體，例如 "Courier New"
        monospace_font.setStyleHint(QFont.Monospace)
        #monospace_font.setPointSize(11)  # 依你的 UI 調整字體大小
        self.custom_calc_box.setFont(monospace_font)

        layout.addWidget(self.custom_calc_box)

        
        
        
        def filter_skills():
            text = self.skill_filter_input.text().strip().lower()
            self.skill_box.blockSignals(True)  # 暫時停止訊號，避免重複觸發

            self.skill_box.clear()

            for key, display_name in skill_map.items():
                skill_data = skill_map_all.get(key)
                slv = skill_data.get("Slv") if skill_data else None
                code = skill_data.get("Code") if skill_data else None
                job_id = self.input_fields["JOB"].currentData()#取得職業ID
                skill_job_box = job_dict[job_id]["selectskill"]#取得職業ID技能代號(過濾用)

                # 以 '/' 分隔出多個職業前綴
                job_prefixes = set(skill_job_box.split('/'))
                #print(f"過濾的前置:{job_prefixes}，取得職業代號:{skill_job_box}，取得職業ID:{job_id}，取得code:{code}")
                # 無搜尋文字時，只顯示有 Slv 的技能
                if text == "":
                    # 過濾 Slv 為空、空字串、None、NaN 
                    #if pd.notna(slv) and str(slv).strip() != "":
                    #   self.skill_box.addItem(skill_map[key], key)

                    # 只過濾skill_job_box
                    #if code and '_' in code:
                    #    code_prefix = code.split('_')[0]
                    #    if code_prefix in job_prefixes:
                    #        self.skill_box.addItem(skill_map[key], key)

                    # 1. Slv 不能為空、空字串、None、NaN
                    # 2. code 必須有，且 '_' 分割後的前綴必須在職業前綴清單裡
                    if pd.notna(slv) and str(slv).strip() != "":
                        if code and '_' in code:
                            code_prefix = code.split('_')[0]
                            if code_prefix in job_prefixes:
                                self.skill_box.addItem(skill_map[key], key)
                else:
                    # 有搜尋時顯示所有技能（包含沒有 Slv）
                    if text in display_name.lower():
                        self.skill_box.addItem(display_name, key)

            self.skill_box.blockSignals(False)
            self.filter_skills = filter_skills

            # 若有項目，自動選第一個並更新顯示
            if self.skill_box.count() > 0:
                self.skill_box.setCurrentIndex(0)
                update_skill_formula_display()
            else:
                # 清空顯示
                self.skill_formula_result_input.setText("0%")
                self.skill_LV_input.setText("0")
                self.skill_hits_input.setText("")

        combo.currentIndexChanged.connect(filter_skills)#註冊JOB變更時過濾技能列表
        combo.currentIndexChanged.connect(update_stat_point)  # 更新職業是否擴充判斷總素質點
        combo.currentIndexChanged.connect(update_hp_sp_slider_visibility)#更新HPSP滑桿顯示

        
        skill_select_layout_top = QHBoxLayout()
        skill_select_layout_top.setContentsMargins(0, 0, 0, 0)
        skill_select_layout_top.setSpacing(6)
        skill_select_layout_top.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        skill_select_layout_bottom = QHBoxLayout()
        skill_select_layout_bottom.setContentsMargins(0, 0, 0, 0)
        skill_select_layout_bottom.setSpacing(6)
        skill_select_layout_bottom.setAlignment(Qt.AlignmentFlag.AlignLeft)

        def add_skill_field(widget, label):
            column = QVBoxLayout()
            column.setSpacing(0)
            column.addWidget(QLabel(label))
            column.addWidget(widget)
            skill_select_layout_top.addLayout(column)

        # 技能過濾輸入欄
        self.skill_filter_input = QLineEdit()
        self.skill_filter_input.setPlaceholderText(tr("placeholder.filter_skill"))
        self.skill_filter_input.setFixedWidth(80)
        add_skill_field(self.skill_filter_input, "技能過濾")

        # 🔹 清空按鈕
        self.clear_filter_button = QPushButton(tr("button.clear"))
        self.clear_filter_button.setFixedWidth(50)
        self.clear_filter_button.setToolTip(tr("tooltip.clear_filter"))
        self.clear_filter_button.clicked.connect(self.skill_filter_input.clear)
        add_skill_field(self.clear_filter_button, " ")

        # 綁定過濾事件
        self.skill_filter_input.textChanged.connect(filter_skills)
        


        def update_skill_formula_display():
            current_data = self.skill_box.currentData()
            skill_data = skill_map_all.get(current_data)

            # 沒有資料時清空
            if not skill_data or not skill_data.get("Calculation"):
                self.skill_formula_result_input.setText("0%")
                self.skill_LV_input.setText("0")
                self.skill_hits_input.setText("")
                return

            # 技能公式
            formula = skill_data.get("Calculation", "")
            self.skill_formula_input.setText(str(formula))

            # 技能等級
            skill_lv_raw = skill_data.get("Slv", "")
            try:
                lv = float(skill_lv_raw)
                self.skill_LV_input.setText(f"{lv:.0f}")
            except:
                lv = 1
                self.skill_LV_input.setText("")

            # 打擊次數（支援公式 + 負數）
            skill_hits = skill_data.get("hits", "")
            try:
                expr = sympify(str(skill_hits))
                hits_result = int(expr.evalf(subs={"Sklv": lv}))
                self.skill_hits_input.setText(f"{hits_result}")
            except:
                self.skill_hits_input.setText(str(skill_hits))


            # 設定屬性下拉
            element_key = skill_data.get("element", "")
            index = self.attack_element_box.findData(element_key)
            if index != -1:
                self.attack_element_box.blockSignals(True)
                try:
                    self.attack_element_box.setCurrentIndex(index)
                finally:
                    self.attack_element_box.blockSignals(False)

            # 統一走 debounce 排程，只保留最後一次計算結果。
            self._refresh_auto_attack_element(force=True)
            self.trigger_total_effect_update()

        # 技能下拉選單
        self.skill_box = QComboBox()
        self.skill_box.setFixedWidth(160)

        for key in skill_map:
            skill_data = skill_map_all.get(key)
            slv = skill_data.get("Slv") if skill_data else None
            code = skill_data.get("Code") if skill_data else None
            job_id = self.input_fields["JOB"].currentData()#取得職業ID
            skill_job_box = job_dict[job_id]["selectskill"]#取得職業ID技能代號(過濾用)

            # 以 '/' 分隔出多個職業前綴
            job_prefixes = set(skill_job_box.split('/'))

            # 過濾 Slv 為空、空字串、None、NaN 
            #if pd.notna(slv) and str(slv).strip() != "":
            #   self.skill_box.addItem(skill_map[key], key)

            #過濾職業技能
            #if code and '_' in code:
            #    code_prefix = code.split('_')[0]
            #    if code_prefix in job_prefixes:
            #        self.skill_box.addItem(skill_map[key], key)

            # 1. Slv 不能為空、空字串、None、NaN
            # 2. code 必須有，且 '_' 分割後的前綴必須在職業前綴清單裡
            if pd.notna(slv) and str(slv).strip() != "":
                if code and '_' in code:
                    code_prefix = code.split('_')[0]
                    if code_prefix in job_prefixes:
                        self.skill_box.addItem(skill_map[key], key)

        # 綁定更新函式
        self.skill_box.currentIndexChanged.connect(update_skill_formula_display)


        add_skill_field(self.skill_box, "技能")

        # 技能等級
        self.skill_LV_input = QLineEdit()
        self.skill_LV_input.setPlaceholderText(tr("placeholder.skill_level"))
        #self.skill_LV_input.setReadOnly(True)
        self.skill_LV_input.setFixedWidth(40)
        add_skill_field(self.skill_LV_input, "等級")

        # 攻擊屬性
        self.attack_element_box = QComboBox()
        for key in range(0, 10):
            self.attack_element_box.addItem(element_map[key], key)
        self.attack_element_box.setFixedWidth(80)
        self.attack_element_box.activated.connect(lambda *_: setattr(self, "_attack_element_auto", False))
        add_skill_field(self.attack_element_box, "攻擊屬性")
        
        # 公式結果欄
        
        self.skill_hits_input = QLineEdit()
        self.skill_hits_input.setPlaceholderText(tr("placeholder.hit_count"))
        self.skill_hits_input.setText("1")
        self.skill_hits_input.setReadOnly(True)
        self.skill_hits_input.setFixedWidth(120)
        add_skill_field(self.skill_hits_input, "傷害次數")


        # 技能公式欄
        self.skill_formula_input = QLineEdit()
        self.skill_formula_input.setPlaceholderText(tr("placeholder.skill_formula"))
        self.skill_formula_input.setFixedWidth(520)
        formula_column = QVBoxLayout()
        formula_column.setSpacing(0)
        formula_column.addWidget(QLabel("技能公式"))
        formula_column.addWidget(self.skill_formula_input)
        skill_select_layout_bottom.addLayout(formula_column)

        # 公式結果欄
        self.skill_formula_result_input = QLineEdit()
        self.skill_formula_result_input.setPlaceholderText(tr("placeholder.formula_result"))
        self.skill_formula_result_input.setReadOnly(True)
        self.skill_formula_result_input.setFixedWidth(120)
        result_column = QVBoxLayout()
        result_column.setSpacing(0)
        result_column.addWidget(QLabel("技能 %"))
        result_column.addWidget(self.skill_formula_result_input)
        skill_select_layout_bottom.addLayout(result_column)
        

        
        skill_row = QWidget()
        skill_row.setLayout(skill_select_layout_top)
        skill_scroll = QScrollArea()
        skill_scroll.setFrameShape(QFrame.Shape.NoFrame)
        skill_scroll.setWidgetResizable(True)
        skill_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        skill_scroll.setWidget(skill_row)
        layout.insertWidget(0, skill_scroll)
        layout.insertLayout(1, skill_select_layout_bottom)
        weight_layout = QHBoxLayout()
        weight_layout.setContentsMargins(0, 0, 0, 0)
        weight_layout.setSpacing(6)
        weight_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        weight_row = QWidget()
        weight_row.setLayout(weight_layout)
        skill_select_layout_top.addWidget(weight_row)
        self.skill_weight_inputs = {}
        self.skill_weight_labels = {}
        weight_columns = {}
        for key, label in (("weapon", "武器重量"), ("shield", "盾牌重量"), ("cart", "手推車重量")):
            caption = QLabel(label)
            field = QLineEdit("0")
            field.setValidator(QIntValidator(0, 1000000, field))
            field.setFixedWidth(80)
            field.editingFinished.connect(self.trigger_total_effect_update)
            column_widget = QWidget()
            column = QVBoxLayout(column_widget)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(0)
            column.addWidget(caption)
            column.addWidget(field)
            weight_layout.addWidget(column_widget)
            weight_columns[key] = column_widget
            self.skill_weight_labels[key] = caption
            self.skill_weight_inputs[key] = field

        def update_weight_fields(*_args):
            row = skill_map_all.get(self.skill_box.currentData(), {}) or {}
            formulas = " ".join(str(value) for key, value in row.items()
                                if "Calculation" in key and value is not None)
            formulas += " " + self.skill_formula_input.text()
            formulas = _normalize_skill_formula(formulas)
            visible_weights = 0
            for key, variable in (("weapon", "WeaponWeight"),
                                  ("cart", "CartWeight"),
                                  ("shield", "ShieldWeight")):
                visible = bool(re.search(r"\b" + variable + r"\b", formulas))
                weight_columns[key].setVisible(visible)
                visible_weights += int(visible)
            weight_row.setVisible(visible_weights > 0)
            extra_width = 0 if visible_weights else 80 + skill_select_layout_top.spacing()
            fields = (
                (self.skill_filter_input, 80),
                (self.skill_box, 160),
                (self.skill_LV_input, 40),
                (self.attack_element_box, 80),
                (self.skill_hits_input, 120),
            )
            share, remainder = divmod(extra_width, len(fields))
            for index, (field, base_width) in enumerate(fields):
                field.setFixedWidth(base_width + share + (index < remainder))

        self.skill_box.currentIndexChanged.connect(update_weight_fields)
        self.skill_formula_input.textChanged.connect(update_weight_fields)
        self._update_skill_weight_fields = update_weight_fields
        update_weight_fields()
        def update_skill_scroll_height(_minimum=0, maximum=0):
            scrollbar_height = (
                skill_scroll.horizontalScrollBar().sizeHint().height() if maximum > 0 else 0
            )
            skill_scroll.setFixedHeight(skill_select_layout_top.sizeHint().height() + scrollbar_height)

        skill_scroll.horizontalScrollBar().rangeChanged.connect(update_skill_scroll_height)
        update_skill_scroll_height(maximum=skill_scroll.horizontalScrollBar().maximum())
        
        # 建立水平區塊
        button_row = QHBoxLayout()

        # 多裝備比對
        self.multi_compare_button = QPushButton("多裝備比對")
        self.multi_compare_button.clicked.connect(self.open_multi_compare)
        button_row.addWidget(self.multi_compare_button)
        self.score_optimizer_button = QPushButton("增傷配裝")
        self.score_optimizer_button.setToolTip("在背景比對裝備、卡片、附魔與套裝的增傷總分，並驗算整身傷害")
        self.score_optimizer_button.clicked.connect(self.open_score_optimizer)
        button_row.addWidget(self.score_optimizer_button)


        self.save_compare_button = QPushButton(tr("button.save_compare_baseline"))
        self.save_compare_button.clicked.connect(self.save_compare_base)

        button_row.addWidget(self.save_compare_button)

        # 中間新增勾選框
        self.auto_compare_checkbox = QCheckBox(tr("checkbox.continuous_compare"))
        button_row.addWidget(self.auto_compare_checkbox)
        

        self.compare_button = QPushButton(tr("button.run_compare"))
        self.compare_button.clicked.connect(self.compare_with_base)
        button_row.addWidget(self.compare_button)
        
        # self.reskill_map_button = QPushButton("重新載入技能表")
        # self.reskill_map_button.clicked.connect(load_skill_map)
        # self.reskill_map_button.clicked.connect(filter_skills)
        
        # button_row.addWidget(self.reskill_map_button)
        self.skillEditor_button = QPushButton(tr("button.edit_skill"))
        self.skillEditor_button.clicked.connect(lambda: open_skill_editor(self))
        button_row.addWidget(self.skillEditor_button)

        # 把這整排按鈕加進主 layout（通常是 QVBoxLayout）
        layout.addLayout(button_row)


        # 插入分隔線（放在第 2 行之後）
        separator = QFrame()
        separator.setFrameShape(QFrame.HLine)
        separator.setFrameShadow(QFrame.Sunken)
        layout.insertWidget(2, separator)
        separator = QFrame()
        separator.setFrameShape(QFrame.HLine)
        separator.setFrameShadow(QFrame.Sunken)
        layout.insertWidget(4, separator)

        # === 特殊效果勾選區塊 ===

        # 使用 QGridLayout 來自動排版，每行最多放 4 個
        special_checkbox_layout = QGridLayout()
        
        # 特殊效果增傷處理區
        self.special_checkboxes = {
            "wanzih_checkbox": QCheckBox(tr("buff.wanzih_peak4")),
            "poison_weak_checkbox": QCheckBox(tr("buff.poison_weak")),
            "magic_poison_checkbox": QCheckBox(tr("buff.magic_poison")),
            "attribute_seal_checkbox": QCheckBox(tr("buff.attribute_seal")),
            "sneak_attack_checkbox": QCheckBox(tr("buff.sneak_attack")),
            "SPORE_attack_checkbox": QCheckBox(tr("buff.spore_attack")),            
            "DARKCROW_attack_checkbox": QCheckBox(tr("buff.darkcrow_attack")),
            "RUSH_attack_checkbox": QCheckBox(tr("buff.rush_attack")),            
            "OLEUM_attack_checkbox": QCheckBox(tr("buff.oleum_attack")),
            "PR_LEXAETERNA_checkbox": QCheckBox(tr("buff.lexaeterna")),
            #"SH_HOWLING_OF_CHUL_HO_checkbox": QCheckBox("鐵虎咆嘯"),


            # 可在這裡繼續新增更多項目
        }


        # 加入 layout（最多每行 4 個）
        max_per_row = 5
        for index, (key, checkbox) in enumerate(self.special_checkboxes.items()):
            row = index // max_per_row
            col = index % max_per_row
            special_checkbox_layout.addWidget(checkbox, row, col)

        layout.addLayout(special_checkbox_layout)
        
        # ✅ 在這裡綁定觸發
        for checkbox in self.special_checkboxes.values():
            checkbox.stateChanged.connect(self.trigger_total_effect_update)

        separator = QFrame()
        separator.setFrameShape(QFrame.HLine)
        separator.setFrameShadow(QFrame.Sunken)
        layout.insertWidget(6, separator)


        # === 建立目標設定區塊 ===
        target_layout = QHBoxLayout()

        # 建立下拉選單函式
        def make_combobox(label_text, options, visible_keys=None):
            sub_layout = QVBoxLayout()
            label = QLabel(label_text)
            box = QComboBox()
            
            if visible_keys is None:
                visible_keys = options.keys()
            
            for key in visible_keys:
                box.addItem(options[key], key)
            
            sub_layout.addWidget(label)
            sub_layout.addWidget(box)
            return sub_layout, box

        # 體型
        size_layout, self.size_box = make_combobox("體型", size_map)
        target_layout.addLayout(size_layout)

        # 屬性
        # 只顯示 element_map 前 10 個 key（0~9）
        visible_element_keys = [k for k in element_map if k <= 9]
        element_layout, self.element_box = make_combobox("屬性", element_map, visible_element_keys)
        target_layout.addLayout(element_layout)
        
        element_lv_input_layout = QVBoxLayout()
        element_lv_input_label = QLabel(tr("label.level"))
        self.element_lv_input = QLineEdit()
        self.element_lv_input.setFixedWidth(30)
        self.element_lv_input.setPlaceholderText("1")
        validator = QIntValidator(1, 4, self)
        self.element_lv_input.setValidator(validator)
        element_lv_input_layout.addWidget(element_lv_input_label)
        element_lv_input_layout.addWidget(self.element_lv_input)
        target_layout.addLayout(element_lv_input_layout)

        # 同樣方式套用在 race_map（假設你也要限制）
        visible_race_keys = [k for k in race_map if k <= 9]
        race_layout, self.race_box = make_combobox("種族", race_map, visible_race_keys)
        target_layout.addLayout(race_layout)


        # 階級
        visible_class_keys = [k for k in class_map if k <= 1]  # 依你需求調整
        class_layout, self.class_box = make_combobox("階級", class_map, visible_class_keys)
        target_layout.addLayout(class_layout)

        # MDEF / MRES 輸入欄

        
        defc_layout = QVBoxLayout()
        self.defc_label = QLabel(tr("label.front_def"))
        self.defc_input = QLineEdit()
        self.defc_input.setFixedWidth(60)
        self.defc_input.setPlaceholderText("0")
        self.mdefc_label = QLabel(tr("label.front_mdef"))
        self.mdefc_input = QLineEdit()
        self.mdefc_input.setFixedWidth(60)
        self.mdefc_input.setPlaceholderText("0")
        defc_layout.addWidget(self.defc_label)
        defc_layout.addWidget(self.defc_input)
        defc_layout.addWidget(self.mdefc_label)
        defc_layout.addWidget(self.mdefc_input)
        target_layout.addLayout(defc_layout)

        def_layout = QVBoxLayout()
        self.def_label = QLabel(tr("label.back_def"))
        self.def_input = QLineEdit()
        self.def_input.setFixedWidth(60)
        self.def_input.setPlaceholderText("0")
        self.mdef_label = QLabel(tr("label.back_mdef"))
        self.mdef_input = QLineEdit()
        self.mdef_input.setFixedWidth(60)
        self.mdef_input.setPlaceholderText("0")
        def_layout.addWidget(self.def_label)
        def_layout.addWidget(self.def_input)        
        def_layout.addWidget(self.mdef_label)
        def_layout.addWidget(self.mdef_input)
        target_layout.addLayout(def_layout)


        res_layout = QVBoxLayout()
        self.res_label = QLabel("RES")
        self.res_input = QLineEdit()
        self.res_input.setFixedWidth(60)
        self.res_input.setPlaceholderText("0")
        self.mres_label = QLabel("MRES")
        self.mres_input = QLineEdit()
        self.mres_input.setFixedWidth(60)
        self.mres_input.setPlaceholderText("0")
        res_layout.addWidget(self.res_label)
        res_layout.addWidget(self.res_input)
        res_layout.addWidget(self.mres_label)
        res_layout.addWidget(self.mres_input)
        target_layout.addLayout(res_layout)

        luk_layout = QVBoxLayout()
        luk_layout.addWidget(QLabel("怪物 LUK"))
        self.monster_luk_input = QLineEdit("0")
        self.monster_luk_input.setFixedWidth(70)
        self.monster_luk_input.setValidator(QIntValidator(0, 1000000, self.monster_luk_input))
        self.monster_luk_input.editingFinished.connect(self._on_monster_luk_changed)
        luk_layout.addWidget(self.monster_luk_input)
        target_layout.addLayout(luk_layout)
        
        self.def_label.setVisible(False)
        self.def_input.setVisible(False)
        self.defc_label.setVisible(False)
        self.defc_input.setVisible(False)
        self.res_label.setVisible(False)
        self.res_input.setVisible(False)
        
        # 把整排放到主要 layout
        
        layout.addLayout(target_layout)
        
        # ComboBox 的綁定 修改觸發計算；同時同步到「減傷計算」分頁
        self.size_box.currentIndexChanged.connect(self._on_damage_target_fields_changed)
        self.element_box.currentIndexChanged.connect(self._on_damage_target_fields_changed)
        self.race_box.currentIndexChanged.connect(self._on_damage_target_fields_changed)
        self.class_box.currentIndexChanged.connect(self._on_damage_target_fields_changed)
        self.attack_element_box.currentIndexChanged.connect(self.trigger_total_effect_update)

        # LineEdit 的綁定（使用 editingFinished 避免每次打字都觸發）
        #self.monsterDamage_input.editingFinished.connect(self.replace_custom_calc_content)#指定魔物增傷UI
        self.element_lv_input.editingFinished.connect(self._on_damage_target_fields_changed)
        self.def_input.editingFinished.connect(self.trigger_total_effect_update)
        self.defc_input.editingFinished.connect(self.trigger_total_effect_update)
        self.res_input.editingFinished.connect(self.trigger_total_effect_update)
        self.mdef_input.editingFinished.connect(self.trigger_total_effect_update)
        self.mdefc_input.editingFinished.connect(self.trigger_total_effect_update)
        self.mres_input.editingFinished.connect(self.trigger_total_effect_update)

        MD_BETELGEUSE = QHBoxLayout()

        # 防禦星數
        self.MD_BETELGEUSE_label_def = QLabel(tr("label.betelgeuse_def_stars"))
        self.MD_BETELGEUSE_combo_def = QComboBox()
        self.MD_BETELGEUSE_combo_def.addItems([str(i) for i in range(0, 6)])   # 1~5
        self.MD_BETELGEUSE_label_def.setVisible(False)
        self.MD_BETELGEUSE_combo_def.setVisible(False)

        # 亡魂顆數
        self.MD_BETELGEUSE_label_soul = QLabel(tr("label.betelgeuse_souls"))
        self.MD_BETELGEUSE_combo_soul = QComboBox()
        self.MD_BETELGEUSE_combo_soul.addItems([str(i) for i in range(0, 11)])  # 1~10
        self.MD_BETELGEUSE_label_soul.setVisible(False)
        self.MD_BETELGEUSE_combo_soul.setVisible(False)

        # 總和顯示
        self.MD_BETELGEUSE_label_total_title = QLabel(tr("label.reduction_percent"))
        self.MD_BETELGEUSE_label_total = QLabel("0")   # 預設0
        self.MD_BETELGEUSE_label_total_title.setVisible(False)
        self.MD_BETELGEUSE_label_total.setVisible(False)

        def update_MD_BETELGEUSE_total():
            star = int(self.MD_BETELGEUSE_combo_def.currentText())
            soul = int(self.MD_BETELGEUSE_combo_soul.currentText())
            total = (star + soul) * 10
            self.MD_BETELGEUSE_total = min(total, 99)   # 最大值 99
            self.MD_BETELGEUSE_label_total.setText(f"{int(self.MD_BETELGEUSE_total)}%")

        # 綁定事件
        self.MD_BETELGEUSE_combo_def.currentIndexChanged.connect(update_MD_BETELGEUSE_total)
        self.MD_BETELGEUSE_combo_def.currentIndexChanged.connect(self.trigger_total_effect_update)

        self.MD_BETELGEUSE_combo_soul.currentIndexChanged.connect(update_MD_BETELGEUSE_total)
        self.MD_BETELGEUSE_combo_soul.currentIndexChanged.connect(self.trigger_total_effect_update)


        # 加到橫向排列
        MD_BETELGEUSE.addWidget(self.MD_BETELGEUSE_label_def)
        MD_BETELGEUSE.addWidget(self.MD_BETELGEUSE_combo_def)
        MD_BETELGEUSE.addSpacing(20)

        MD_BETELGEUSE.addWidget(self.MD_BETELGEUSE_label_soul)
        MD_BETELGEUSE.addWidget(self.MD_BETELGEUSE_combo_soul)
        MD_BETELGEUSE.addSpacing(20)

        MD_BETELGEUSE.addWidget(self.MD_BETELGEUSE_label_total_title)
        MD_BETELGEUSE.addWidget(self.MD_BETELGEUSE_label_total)

        # 加進主 layout
        layout.addLayout(MD_BETELGEUSE)

        # 初始化一次
        update_MD_BETELGEUSE_total()


        self.btn_open_monster_lookup = QPushButton(tr("button.lookup_monster"))
        self.btn_open_monster_lookup.clicked.connect(self.open_monster_lookup)
        layout.addWidget(self.btn_open_monster_lookup)
        # 新增按鈕
        self.replace_calc_button = QPushButton(tr("button.calculate"))
        self.replace_calc_button.clicked.connect(lambda: (setattr(self, "_last_calc_state", None), self.trigger_total_effect_update()))
        calc_action_row = QHBoxLayout()
        self.open_rotation_button = QPushButton('開啟多技能連段視窗…')
        self.open_rotation_button.setToolTip('獨立開啟連段時間軸與多技能傷害試算；所有角色、裝備、增傷、減傷選項沿用目前設定。')
        self.open_rotation_button.clicked.connect(self.open_multi_skill_rotation_window)
        calc_action_row.addWidget(self.open_rotation_button)
        calc_action_row.addWidget(self.replace_calc_button)
        layout.addLayout(calc_action_row)

        self.sim_tabs.addTab(self.custom_calc_tab, tr("tab.damage_calculation"))

        # 建立新分頁：減傷計算（與傷害計算目標欄位連動）
        # 初始化魔物攻擊值
        self.monster_f_atk = 0
        self.monster_c_atk = 0
        self.monster_f_matk = 0
        self.monster_c_matk = 0
        self.monster_LUK = 0

        self.body_custom_calc_tab = QWidget()
        body_layout = QVBoxLayout(self.body_custom_calc_tab)
        self.btn_open_monster_lookup_2 = QPushButton(tr("button.lookup_monster"))
        self.btn_open_monster_lookup_2.clicked.connect(self.open_monster_lookup)
        body_layout.addWidget(self.btn_open_monster_lookup_2)
        self._update_monster_lookup_buttons()

        body_target_layout = QHBoxLayout()

        body_size_layout, self.body_size_box = make_combobox("體型", size_map)
        body_target_layout.addLayout(body_size_layout)

        body_element_layout, self.body_element_box = make_combobox("屬性", element_map, visible_element_keys)
        body_target_layout.addLayout(body_element_layout)

        body_element_lv_input_layout = QVBoxLayout()
        body_element_lv_input_label = QLabel(tr("label.level"))
        self.body_element_lv_input = QLineEdit()
        self.body_element_lv_input.setFixedWidth(30)
        self.body_element_lv_input.setPlaceholderText("1")
        self.body_element_lv_input.setValidator(QIntValidator(1, 4, self))
        body_element_lv_input_layout.addWidget(body_element_lv_input_label)
        body_element_lv_input_layout.addWidget(self.body_element_lv_input)
        #body_target_layout.addLayout(body_element_lv_input_layout)

        body_race_layout, self.body_race_box = make_combobox("種族", race_map, visible_race_keys)
        body_target_layout.addLayout(body_race_layout)

        body_class_layout, self.body_class_box = make_combobox("階級", class_map, visible_class_keys)
        body_target_layout.addLayout(body_class_layout)

        monster_body_element_layout, self.monster_body_element_box = make_combobox("受攻擊屬性", element_map, visible_element_keys)
        body_target_layout.addLayout(monster_body_element_layout)

        body_layout.addLayout(body_target_layout)

        # 多行文字框：減傷計算輸出
        self.body_custom_calc_box = QTextEdit()
        self.body_custom_calc_box.setFont(monospace_font)
        body_layout.addWidget(self.body_custom_calc_box)

        # 初始化同步，並允許在減傷計算分頁修改後反向同步到傷害計算。
        self._sync_damage_to_body_target_fields()
        self.body_size_box.currentIndexChanged.connect(self._on_body_target_fields_changed)
        self.body_element_box.currentIndexChanged.connect(self._on_body_target_fields_changed)
        self.monster_body_element_box.currentIndexChanged.connect(self._on_body_target_fields_changed)
        self.body_race_box.currentIndexChanged.connect(self._on_body_target_fields_changed)
        self.body_class_box.currentIndexChanged.connect(self._on_body_target_fields_changed)
        self.body_element_lv_input.editingFinished.connect(self._on_body_target_fields_changed)

        self.sim_tabs.addTab(self.body_custom_calc_tab, tr("tab.damage_reduction", "減傷計算"))

        # 獨立視窗採延遲建立：主程式仍只有原本五個分頁，避免額外負擔。
        self.rotation_window = None
        self.rotation_widget = None
        # 換職業時更新獨立視窗的選單；搜尋加入的跨職業技能不清除。
        self.input_fields["JOB"].currentIndexChanged.connect(
            lambda _index: self.rotation_widget.refresh_catalog()
            if self.rotation_widget is not None else None
        )


        # ===== 合併三欄 =====
        #main_layout.addWidget(left_scroll, 2)#已分頁取代
        #main_layout.addWidget(middle_scroll, 3)
        self.workspace_splitter.addWidget(right_scroll)
        self.workspace_splitter.setStretchFactor(0, 27)
        self.workspace_splitter.setStretchFactor(1, 38)
        self.workspace_splitter.setStretchFactor(2, 35)
        self.setLayout(main_layout)
        self.function_tab_page = function_tab
        self.search_tab_page = equip_tab
        self.skill_food_tab_page = skill_page
        self._initialize_workspace_tabs({
            "character": char_scroll,
            "equipment": equip_page,
            "buff": skill_page,
            "triggers": self.trigger_page,
            "search": equip_tab,
            "function": function_tab,
            "current_effect": self.sim_effect_text,
            "set_effect": self.combo_effect_text,
            "total_effect": total_tab_widget,
            "damage": self.custom_calc_tab,
            "defense": self.body_custom_calc_tab,
        })
        # 分頁位置先還原完成，再依穩定 ID 選回三欄上次關閉時顯示的頁面。
        self._restore_workspace_tab_focus()
        self.update_skill_food_tab_checked_count()
        self._apply_workspace_style()
        # V4: explanatory tooltips preserve tab labels and existing connections.
        tab_hints = {
            "character": "角色屬性及狀態設定",
            "equipment": "裝備與卡片配置",
            "buff": "技能、料理與輔助效果",
            "triggers": "模擬攻擊觸發，查看目前生效的被動觸發能力",
            "search": "查找與檢視裝備資料",
            "function": "函數語法與效果編輯",
            "current_effect": "檢視效果解析",
            "set_effect": "檢視套裝效果",
            "total_effect": "檢視總效果",
            "damage": "傷害試算（可另開多技能連段視窗）",
            "defense": "減傷試算",
        }
        for tab_id, hint in tab_hints.items():
            tabs, index, _page = self._find_workspace_tab(tab_id)
            if tabs is not None:
                tabs.setTabToolTip(
                    index,
                    f"{hint}\n可拖曳到左、中、右欄；也可按右鍵選擇位置。",
                )
        # 介面初次完成佈局後再還原大小，避免早期 resize 覆蓋分隔設定。
        QTimer.singleShot(0, self._restore_workspace_sizes)



        # 初始化下拉選單
        self.update_combobox(initial=True)
        self.current_edit_part = None  # 用來追蹤目前編輯哪個欄位

        #根據 checkbox 狀態隱藏或顯示
        self.toggle_equip_text_visibility()


        #讀取.json存檔 250611更動工具列讀取
        #self.load_saved_inputs()
        


        #讀取完先計算一次        
        
        #self.display_all_effects()
        


        # 初始顯示一次
        
        #self.update_dex_int_half_note()
        self.result_output.textChanged.connect(self.on_result_output_changed)
        self.gen_button.clicked.connect(self.on_generate)
        self.condition_gen_button.clicked.connect(self.on_generate_condition)
        self.condition_kind_combo.currentIndexChanged.connect(self.on_condition_kind_changed)
        self.condition_left_combo.activated.connect(self.on_condition_left_activated)
        self.on_condition_kind_changed()
        self.function_selector.currentIndexChanged.connect(self.on_function_changed)
        self.on_function_changed()
        # 綁定輸入欄事件（動態更新）
        #self.input_fields["DEX"].editingFinished.connect(self.update_dex_int_half_note)
        #self.input_fields["INT"].editingFinished.connect(self.update_dex_int_half_note)
        #self.hp_slider.valueChanged.connect(self.replace_custom_calc_content)                
        #self.sp_slider.valueChanged.connect(self.replace_custom_calc_content)
        self.hp_slider.valueChanged.connect(self.trigger_total_effect_update)
        self.sp_slider.valueChanged.connect(self.trigger_total_effect_update)
        self.unsync_button.clicked.connect(update_hp_sp_slider_display)
        self.unsync_button2.clicked.connect(update_hp_sp_slider_display)        
        self.apply_equip_button.clicked.connect(update_hp_sp_slider_display)
        self.apply_to_note_button.clicked.connect(update_hp_sp_slider_display)

        #開啟選單欄 
        self.update_window_title()
        self.setup_menu()
        self._create_next_quick_toolbar()
        self._shortcut_notice_label = QLabel(self)
        self._shortcut_notice_label.setMargin(9)
        self._shortcut_notice_label.setOpenExternalLinks(False)
        self._shortcut_notice_label.linkActivated.connect(self._open_saved_project_image)
        self._shortcut_notice_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._shortcut_notice_label.setStyleSheet(
            "QLabel { background: palette(window); color: palette(window-text); "
            "border: 1px solid palette(mid); border-radius: 6px; }"
        )
        self._shortcut_notice_label.hide()
        self._shortcut_notice_flash = QVariantAnimation(self)
        self._shortcut_notice_flash.setDuration(360)
        self._shortcut_notice_flash.setStartValue(0.0)
        self._shortcut_notice_flash.setKeyValueAt(0.5, 1.0)
        self._shortcut_notice_flash.setEndValue(0.0)
        self._shortcut_notice_flash.valueChanged.connect(self._set_shortcut_notice_border)
        self._shortcut_notice_animation = QPropertyAnimation(self._shortcut_notice_label, b"pos", self)
        self._shortcut_notice_animation.setDuration(300)
        self._shortcut_notice_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._shortcut_notice_animation.finished.connect(self._finish_shortcut_notice_animation)
        self._shortcut_notice_closing = False
        self._shortcut_notice_timer = QTimer(self)
        self._shortcut_notice_timer.setSingleShot(True)
        self._shortcut_notice_timer.timeout.connect(self._hide_shortcut_notice)
        # A retry can reuse function definitions registered by the first attempt.
        # Populate only after the selector's dependent widgets all exist.
        self.update_function_selector()
        # 文字欄位優先處理自己的復原／重做；其他焦點使用配置歷史。
        QApplication.instance().installEventFilter(self)
        self._workspace_shortcuts = []
        for sequence, action_name, callback in (("Ctrl+Z", "配置復原", self._workspace_undo),
                                                ("Ctrl+Y", "配置重做", self._workspace_redo),
                                                ("Ctrl+Shift+Z", "配置重做", self._workspace_redo)):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(
                lambda seq=sequence, name=action_name, action=callback:
                (self._show_shortcut_notice(seq, name), action())
            )
            self._workspace_shortcuts.append(shortcut)
        
    def _show_shortcut_notice(self, sequence, action_name, image_path=None):
        label = getattr(self, "_shortcut_notice_label", None)
        if label is not None:
            was_visible = label.isVisible()
            self._shortcut_notice_animation.stop()
            self._shortcut_notice_flash.stop()
            self._set_shortcut_notice_border(0.0)
            self._shortcut_notice_closing = False
            from html import escape
            self._shortcut_notice_last_action = (sequence, action_name)
            message = f"快捷鍵 {sequence}：{action_name}" if sequence else action_name
            label.setProperty("savedImagePath", os.path.abspath(image_path) if image_path else None)
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not bool(image_path))
            label.setToolTip(os.path.abspath(image_path) if image_path else "")
            if image_path:
                label.setTextFormat(Qt.TextFormat.RichText)
                label.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
                label.setText(escape(message) + '　<a href="open-image">點這裡可以開啟圖片</a>')
            else:
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
                label.setText(message)
            label.adjustSize()
            menu_bar = self.layout().menuBar()
            top = menu_bar.geometry().bottom() + 8 if menu_bar is not None else 8
            center_x = max(0, (self.width() - label.width()) // 2)
            end = QPoint(center_x, top)
            start = label.pos() if was_visible else QPoint(center_x, -label.height())
            label.move(start)
            label.show()
            label.raise_()
            self._shortcut_notice_animation.setStartValue(start)
            self._shortcut_notice_animation.setEndValue(end)
            self._shortcut_notice_animation.start()
            self._shortcut_notice_timer.start(12000 if image_path else 4000)

    def _hide_shortcut_notice(self):
        self._shortcut_notice_animation.stop()
        self._shortcut_notice_flash.stop()
        self._set_shortcut_notice_border(0.0)
        self._shortcut_notice_closing = True
        self._shortcut_notice_animation.setStartValue(self._shortcut_notice_label.pos())
        self._shortcut_notice_animation.setEndValue(
            QPoint(self._shortcut_notice_label.x(), -self._shortcut_notice_label.height())
        )
        self._shortcut_notice_animation.start()

    def _finish_shortcut_notice_animation(self):
        if self._shortcut_notice_closing:
            self._shortcut_notice_label.hide()
        else:
            self._shortcut_notice_flash.start()

    def _set_shortcut_notice_border(self, strength):
        border = "highlight" if strength >= 0.5 else "mid"
        self._shortcut_notice_label.setStyleSheet(
            "QLabel { background: palette(window); color: palette(window-text); "
            f"border: 1px solid palette({border}); border-radius: 6px; }}"
        )
    
    def setup_menu(self):
        menubar = QMenuBar(self)
        self._shortcut_notice_actions = {}

        # === 檔案選單 ===
        file_menu = menubar.addMenu(tr("menu.file"))

        open_action = QAction(tr("menu.open"), self)
        open_action.setShortcut("Ctrl+O")
        open_action.triggered.connect(self.open_project_file)
        file_menu.addAction(open_action)        

        open_rrf_action = QAction(tr("menu.import_rrf"), self)
        open_rrf_action.triggered.connect(self.open_rrf_and_import)
        file_menu.addAction(open_rrf_action)        

        save_action = QAction(tr("menu.save"), self)
        save_action.setShortcut("Ctrl+S")
        save_action.triggered.connect(self.save_file)
        file_menu.addAction(save_action)

        save_as_action = QAction(tr("menu.save_as"), self)
        save_as_action.setShortcut("Ctrl+Shift+S")
        save_as_action.triggered.connect(self.save_as_file)
        file_menu.addAction(save_as_action)

        for action, sequence, name in ((open_action, "Ctrl+O", "開啟檔案"),
                                       (save_action, "Ctrl+S", "儲存"),
                                       (save_as_action, "Ctrl+Shift+S", "另存新檔")):
            self._shortcut_notice_actions[action] = (sequence, name)

        ROC_save_as_action = QAction(tr("menu.save_as_roc"), self)
        ROC_save_as_action.triggered.connect(
            lambda checked=False: self.add_effects_from_variables("data/default.txt", equipid_mapping, status_mapping)
        )   

        file_menu.addAction(ROC_save_as_action)
        


        gamedata_menu = menubar.addMenu(tr("menu.tools"))
        # === 建立選單：傷害表 ===
        action_open_damage = QAction(tr("menu.damage_replay_tool"), self)
        action_open_damage.triggered.connect(self.open_rrfdamage_view)
        gamedata_menu.addAction(action_open_damage)


        # === 建立選單：附魔工具 ===
        enchant_action = QAction(tr("menu.enchant_tool"), self)
        enchant_action.triggered.connect(self.open_enchant_tool)

        gamedata_menu.addAction(enchant_action)

        # === 建立選單：Lapine 附魔工具 ===
        lapine_upgrade_action = QAction(
            tr("menu.lapine_upgrade_tool", "附加能力附魔工具"), self
        )
        lapine_upgrade_action.triggered.connect(self.open_lapine_upgrade_tool)
        gamedata_menu.addAction(lapine_upgrade_action)

        # === 建立選單：改造工具 ===
        reform_action = QAction(tr("menu.reform_tool"), self)
        reform_action.triggered.connect(self.open_reform_tool)

        gamedata_menu.addAction(reform_action)

        rune_material_action = QAction("石碑／符文材料查詢", self)
        rune_material_action.triggered.connect(self.open_rune_material_tool)
        gamedata_menu.addAction(rune_material_action)

        #多裝備比對
        multi_compare_action = QAction("多裝備比對工具", self)
        multi_compare_action.triggered.connect(self.open_multi_compare)
        gamedata_menu.addAction(multi_compare_action)

        # === 設定選單 ===
        settings_menu = menubar.addMenu(tr("menu.settings"))

        ui_settings_action = QAction(tr("menu.ui_settings", "UI 設定"), self)
        ui_settings_action.triggered.connect(self.open_ui_settings)
        settings_menu.addAction(ui_settings_action)

        preferences_action = QAction(tr("menu.preferences"), self)
        preferences_action.triggered.connect(self.open_compile_set)
        settings_menu.addAction(preferences_action)
        
        menu_update = menubar.addMenu(tr("menu.update"))

        self.action_check_update = QAction(tr("menu.check_update"), self)
        self.action_do_update = QAction(tr("menu.update_now"), self)
        self.action_do_update.setEnabled(False)  # 預設不能按

        menu_update.addAction(self.action_check_update)
        # 允許隨時由頂部「更新」選單重新檢視公告。
        show_notes_action = QAction("顯示更新內容", self)
        show_notes_action.triggered.connect(self.show_update_notes)
        menu_update.addAction(show_notes_action)
        #menu_update.addAction(self.action_do_update)

        self.action_check_update.triggered.connect(self.check_update)
        self.action_do_update.triggered.connect(self.do_update)

        Damage_view_action = QAction(tr("menu.damage_history"), self)
        Damage_view_action.triggered.connect(self.open_damage_calculator)
        menubar.addAction(Damage_view_action)
        self.action_calculation_history = Damage_view_action

        menu_debug = menubar.addMenu(tr("menu.debug"))
        self.action_restart_app = QAction("重新啟動", self)
        self.action_restart_app.triggered.connect(self.restart_app)
        menu_debug.addAction(self.action_restart_app)

        self.action_force_update_all = QAction("強制更新主程式與全部資料", self)
        self.action_force_update_all.setCheckable(True)
        self.action_force_update_all.setChecked(False)
        self.action_force_update_all.setToolTip("勾選後再選擇檢查更新，不判斷版本或內容差異；下次啟動不保留勾選。")
        menu_debug.addAction(self.action_force_update_all)

        self._remote_version = None  # 存檢查到的遠端版本
        # # === 說明選單 ===
        # help_menu = menubar.addMenu("說明")

        # help_action = QAction("使用說明", self)
        # help_action.triggered.connect#(self.show_help)
        # help_menu.addAction(help_action)

        # about_action = QAction("關於", self)
        # about_action.triggered.connect#(self.show_about)
        # help_menu.addAction(about_action)
        
        # 復原／重做快捷控制置於最上方主選單列右側。
        # QWidget 使用 QMenuBar.setCornerWidget，不改動專案列或三欄布局。
        history_panel = QWidget(menubar)
        history_panel.setObjectName("historyMenuControls")
        history_row = QHBoxLayout(history_panel)
        history_row.setContentsMargins(2, 0, 7, 0)
        history_row.setSpacing(5)

        # Skin 與色彩模式各自獨立，且不改動原本三欄布局。
        skin_button = QToolButton(history_panel)
        skin_button.setObjectName("quickSkinButton")
        skin_button.setCursor(Qt.PointingHandCursor)
        skin_button.setPopupMode(QToolButton.InstantPopup)
        skin_menu = QMenu(skin_button)
        skin_actions = {}
        for skin_value, spec in available_ui_skins().items():
            action = skin_menu.addAction(str(spec.get("name") or skin_value))
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked=False, value=skin_value: self._set_quick_ui_skin(value)
            )
            skin_actions[skin_value] = action
        def _reload_skin_menu():
            skin_menu.clear()
            skin_actions.clear()
            for skin_value, spec in available_ui_skins().items():
                action = skin_menu.addAction(str(spec.get("name") or skin_value))
                action.setCheckable(True)
                action.setChecked(skin_value == normalize_ui_skin(getattr(self, "ui_skin", UI_SKIN_FLUENT)))
                action.triggered.connect(
                    lambda checked=False, value=skin_value: self._set_quick_ui_skin(value)
                )
                skin_actions[skin_value] = action
            skin_menu.addSeparator()
            editor_action = skin_menu.addAction("🎨 自訂 Skin／另存新檔...")
            editor_action.triggered.connect(self._open_skin_editor)
        skin_menu.aboutToShow.connect(_reload_skin_menu)
        skin_button.setMenu(skin_menu)
        history_row.addWidget(skin_button)
        self._quick_skin_button = skin_button
        self._quick_skin_actions = skin_actions
        self._refresh_quick_skin_button()

        # 主題切換位於復原／重做左側，沿用 UI 設定與 config.json。
        theme_button = QToolButton(history_panel)
        theme_button.setObjectName("quickThemeButton")
        theme_button.setCursor(Qt.PointingHandCursor)
        theme_button.setPopupMode(QToolButton.InstantPopup)
        theme_menu = QMenu(theme_button)
        theme_actions = {}
        for theme_value, label in (
            (UI_THEME_AUTO, "自動（跟隨系統）"),
            (UI_THEME_LIGHT, "明亮"),
            (UI_THEME_DARK, "暗黑"),
        ):
            action = theme_menu.addAction(label)
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked=False, value=theme_value: self._set_quick_ui_theme(value)
            )
            theme_actions[theme_value] = action
        theme_button.setMenu(theme_menu)
        history_row.addWidget(theme_button)
        self._quick_theme_button = theme_button
        self._quick_theme_actions = theme_actions
        self._refresh_quick_theme_button()

        undo_button = QToolButton(history_panel)
        undo_button.setObjectName("historyUndoButton")
        undo_button.setText("↶ 復原 0")
        undo_button.setToolTip("回復上一個配置狀態 (Ctrl+Z)")
        undo_button.clicked.connect(self._workspace_undo)
        history_row.addWidget(undo_button)

        redo_button = QToolButton(history_panel)
        redo_button.setObjectName("historyRedoButton")
        redo_button.setText("↷ 重做 0")
        redo_button.setToolTip("重做配置狀態 (Ctrl+Y / Ctrl+Shift+Z)")
        redo_button.clicked.connect(self._workspace_redo)
        history_row.addWidget(redo_button)

        history_panel.setStyleSheet("""
            QToolButton#quickSkinButton, QToolButton#quickThemeButton, QToolButton#historyUndoButton, QToolButton#historyRedoButton {
                color: palette(button-text);
                background: palette(button);
                border: 1px solid palette(mid);
                border-radius: 5px;
                padding: 2px 7px;
            }
            QToolButton#quickSkinButton, QToolButton#quickThemeButton {
                background: palette(alternate-base);
                border: 1px solid palette(mid);
                border-radius: 6px;
                padding: 3px 10px;
                font-weight: 600;
            }
            QToolButton#quickSkinButton:pressed, QToolButton#quickThemeButton:pressed {
                background: palette(midlight);
                border-color: palette(highlight);
            }
            QToolButton#quickSkinButton:hover:!disabled,
            QToolButton#quickThemeButton:hover:!disabled,
            QToolButton#historyUndoButton:hover:!disabled,
            QToolButton#historyRedoButton:hover:!disabled {
                background: palette(alternate-base);
                border-color: palette(highlight);
            }
            QToolButton#historyUndoButton:disabled,
            QToolButton#historyRedoButton:disabled {
                color: palette(mid);
            }
        """)
        menubar.setCornerWidget(history_panel, Qt.TopRightCorner)
        self._history_menu_controls = history_panel
        self._undo_button = undo_button
        self._redo_button = redo_button
        self._update_history_controls()

        # === 加入選單到主 layout ===
        self.layout().setMenuBar(menubar)
        


    def _open_skin_editor(self):
        dialog = SkinEditorDialog(getattr(self, "ui_skin", UI_SKIN_FLUENT), self)
        result = dialog.exec()
        deleted = getattr(dialog, "deleted_skin_ids", [])
        if deleted and getattr(self, "ui_skin", None) in deleted:
            self._set_quick_ui_skin(UI_SKIN_FLUENT)
        if result == QDialog.Accepted and dialog.saved_skin_id:
            # A saved custom skin may keep the same ID while its palette changed.
            # Force repaint even when the selection did not change.
            self._set_quick_ui_skin(dialog.saved_skin_id)
            apply_ui_appearance(QApplication.instance(), self.ui_theme, self.ui_skin, refresh=True)
        elif deleted:
            self._refresh_quick_skin_button()

    def _refresh_quick_skin_button(self):
        button = getattr(self, "_quick_skin_button", None)
        if button is None:
            return
        skin = normalize_ui_skin(getattr(self, "ui_skin", UI_SKIN_FLUENT))
        spec = available_ui_skins().get(skin, {})
        full_name = str(spec.get("name") or skin)
        label = f"◈ {full_name} ▾"
        button.setText(label)
        # Qt can otherwise elide the text because the menu bar's corner widget
        # is initially measured using the previous shorter skin name.
        button.setMinimumWidth(button.fontMetrics().horizontalAdvance(label) + 34)
        button.setToolTip(f"目前 Skin：{full_name}\n點擊切換介面 Skin")
        container = getattr(self, "_history_menu_controls", None)
        if container is not None:
            container.layout().invalidate()
            container.adjustSize()
            container.updateGeometry()
        for value, action in getattr(self, "_quick_skin_actions", {}).items():
            action.setChecked(value == skin)

    def _set_quick_ui_skin(self, skin):
        skin = normalize_ui_skin(skin)
        previous = normalize_ui_skin(getattr(self, "ui_skin", UI_SKIN_FLUENT))
        self.ui_skin = skin
        self.save_config()
        self._refresh_quick_skin_button()
        if skin != previous:
            apply_ui_appearance(QApplication.instance(), self.ui_theme, skin, refresh=True)

    def _refresh_quick_theme_button(self):
        """讓主題快捷按鈕與 UI 設定視窗顯示相同狀態。"""
        button = getattr(self, "_quick_theme_button", None)
        if button is None:
            return
        theme = normalize_ui_theme(getattr(self, "ui_theme", UI_THEME_AUTO))
        labels = {
            UI_THEME_AUTO: "◐ 自動 ▾",
            UI_THEME_LIGHT: "☀ 明亮 ▾",
            UI_THEME_DARK: "☾ 暗黑 ▾",
        }
        button.setText(labels[theme])
        button.setToolTip("切換介面主題：自動／明亮／暗黑")
        for value, action in getattr(self, "_quick_theme_actions", {}).items():
            action.setChecked(value == theme)

    def _set_quick_ui_theme(self, theme):
        """切換並保存主題，沿用既有的 Qt 主題套用流程。"""
        theme = normalize_ui_theme(theme)
        previous = normalize_ui_theme(getattr(self, "ui_theme", UI_THEME_AUTO))
        self.ui_theme = theme
        self.save_config()
        self._refresh_quick_theme_button()
        if theme != previous:
            apply_ui_appearance(QApplication.instance(), theme, self.ui_skin, refresh=True)
            QTimer.singleShot(0, self.trigger_total_effect_update)

    def show_update_notes(self):
        """手動開啟更新內容；安全處理重複點擊與已釋放的 Qt worker。"""
        url = UPDATE_NOTES_HTML_URL.strip()
        if not url:
            return

        existing = getattr(self, "_manual_notes_dialog", None)
        if existing is not None:
            try:
                if existing.isVisible():
                    existing.raise_()
                    existing.activateWindow()
                    return
            except RuntimeError:
                # Python wrapper 尚在，但 Qt C++ 視窗已被刪除。
                self._manual_notes_dialog = None

        # 網頁探測或 Qt WebEngine 準備階段，都不允許再建立第二組工作。
        if getattr(self, "_manual_notes_loading", False):
            return

        # 工作執行緒可能已完成並由 deleteLater() 刪除；不能直接 isRunning()。
        previous_worker = getattr(self, "_manual_notes_worker", None)
        if previous_worker is not None:
            try:
                if previous_worker.isRunning():
                    return
            except RuntimeError:
                pass
            self._manual_notes_worker = None

        self._manual_notes_loading = True
        self._manual_notes_page_found = False
        worker = UpdateNotesPageCheckWorker(url, self)
        self._manual_notes_worker = worker

        def on_page_ready(page_url):
            self._manual_notes_page_found = True

            def on_dialog_ready(dialog):
                self._manual_notes_loading = False
                self._manual_pending_notes_dialog = None
                if dialog is None:
                    return
                def present(ready_dialog):
                    self._manual_notes_dialog = ready_dialog

                    def on_dialog_closed(_result):
                        if getattr(self, "_manual_notes_dialog", None) is ready_dialog:
                            self._manual_notes_dialog = None

                    ready_dialog.finished.connect(on_dialog_closed)
                    ready_dialog.show()
                    ready_dialog.raise_()
                    ready_dialog.activateWindow()

                self._present_update_notes_when_ready(dialog, present)

            self._manual_pending_notes_dialog = prepare_update_notes_dialog(self, page_url, on_dialog_ready)

        def on_worker_finished():
            # 先解除 Python 參照，再排入 C++ 物件刪除，避免下次開啟時碰到已刪除物件。
            if getattr(self, "_manual_notes_worker", None) is worker:
                self._manual_notes_worker = None
            if not self._manual_notes_page_found:
                self._manual_notes_loading = False
            worker.deleteLater()

        worker.page_ready.connect(on_page_ready)
        worker.finished.connect(on_worker_finished)
        worker.start()

    def add_effects_from_variables(self, template_path, equipid_mapping, status_mapping):  # 直接輸出 .ROC
        import json, copy, os, base64

        # === 擷取類別或全域變數 ===
        context = globals()

        # === 讀取模板 JSON ===
        with open(template_path, "r", encoding="utf-8") as f:
            template = json.load(f)
        new_data = copy.deepcopy(template)

        # === 找到主手裝備的 effectlist ===
        equip_list = new_data.get("Equip", [])
        if not equip_list:
            QMessageBox.warning(self, tr("message.title.error"), tr("message.template_missing_equip"))
            return
        effect_list = equip_list[0].get("effectlist", [])

        # === 根據 equipid_mapping 新增效果到 Equip ===
        for var_name, effect_id in equipid_mapping.items():
            if var_name in context:
                value = context[var_name]
                if value == 0:
                    continue  # value 是 0 就略過，不輸出也不新增
                new_effect = {
                    "EffectNumber": value,
                    "EffectType": {"id": effect_id},
                    "Enable": True
                }
                effect_list.append(new_effect)
                print(f"✅ 已新增效果：{effect_id} = {value}")
            else:
                print(f"⚠️ 找不到變數：{var_name}，略過。")

        # === 根據 status_mapping 更新 Status ===
        status_data = new_data.get("Status", {})
        if status_data:
            for var_name, status_key in status_mapping.items():
                if var_name in context:
                    new_value = context[var_name]
                    old_value = status_data.get(status_key, None)
                    status_data[status_key] = new_value
                    print(f"🔄 Status[{status_key}] 從 {old_value} → {new_value}")
                else:
                    print(f"⚠️ 找不到變數：{var_name}（對應 Status[{status_key}]），略過。")
        else:
            print("⚠️ 模板中沒有 Status 區塊。")

        # === 根據 SkillOption_mapping 更新 SkillOption ===
        skillopt_data = new_data.get("SkillOption", None)
        if skillopt_data is None:
            # 模板沒有就建立
            new_data["SkillOption"] = {}
            skillopt_data = new_data["SkillOption"]

        if skillopt_data is not None:
            for var_name, skillopt_key in SkillOption_mapping.items():
                if var_name in context:
                    new_value = context[var_name]
                    old_value = skillopt_data.get(skillopt_key, None)
                    skillopt_data[skillopt_key] = new_value
                    print(f"🔄 SkillOption[{skillopt_key}] 從 {old_value} → {new_value}")
                else:
                    print(f"⚠️ 找不到變數：{var_name}（對應 SkillOption[{skillopt_key}]），略過。")
        else:
            print("⚠️ 模板中沒有 SkillOption 區塊。")

        # === 更新技能code ===
        if "Skill" in new_data and isinstance(new_data["Skill"], dict):
            old_value = new_data["Skill"].get("id", None)
            new_data["Skill"]["id"] = SkillCode
            print(f"🔄 Skill['id'] 從 {old_value} → {SkillCode}")
        else:
            print("⚠️ 模板中沒有 Skill 區塊或格式不正確")

        # === 根據 weapon_mapping 更新 Weapon===
        weapon_data = new_data.get("Weapon", {})
        if weapon_data:
            for var_name, weapon_key in weapon_mapping.items():
                if var_name in context:
                    new_value = context[var_name]

                    # 正規化成多層鍵列表
                    if isinstance(weapon_key, (tuple, list)):
                        keys = list(weapon_key)
                    else:
                        keys = [weapon_key]

                    # 先取舊值（不建立缺失的中間層）
                    cur = weapon_data
                    old_value = None
                    found = True
                    for k in keys[:-1]:
                        if isinstance(cur, dict) and k in cur:
                            cur = cur[k]
                        else:
                            found = False
                            break
                    if found and isinstance(cur, dict) and keys[-1] in cur:
                        old_value = cur[keys[-1]]

                    # 設定新值（必要時建立中間層）
                    cur = weapon_data
                    for k in keys[:-1]:
                        if k not in cur or not isinstance(cur[k], dict):
                            cur[k] = {}
                        cur = cur[k]
                    cur[keys[-1]] = new_value

                    path_str = "][".join(map(str, keys))
                    print(f"🔄 Weapon[{path_str}] 從 {old_value} → {new_value}")
                else:
                    print(f"⚠️ 找不到變數：{var_name}（對應 Weapon[{weapon_key}]），略過。")
        else:
            print("⚠️ 模板中沒有 Weapon 區塊。")


        # === 根據 SubWeapon_mapping 更新 SubWeapon ===
        subweapon_data = new_data.get("SubWeapon", {})
        if subweapon_data:
            for var_name, subweapon_key in SubWeapon_mapping.items():
                if var_name in context:
                    new_value = context[var_name]

                    # subweapon_key 可能是單層或雙層 key
                    if isinstance(subweapon_key, tuple) and len(subweapon_key) == 2:
                        first, second = subweapon_key
                        if first in subweapon_data and isinstance(subweapon_data[first], dict):
                            old_value = subweapon_data[first].get(second, None)
                            subweapon_data[first][second] = new_value
                            print(f"🔄 SubWeapon[{first}][{second}] 從 {old_value} → {new_value}")
                        else:
                            print(f"⚠️ SubWeapon 中沒有 {first} 層級，略過。")
                    else:
                        old_value = subweapon_data.get(subweapon_key, None)
                        subweapon_data[subweapon_key] = new_value
                        print(f"🔄 SubWeapon[{subweapon_key}] 從 {old_value} → {new_value}")
                else:
                    print(f"⚠️ 找不到變數：{var_name}（對應 SubWeapon[{subweapon_key}]），略過。")
        else:
            print("⚠️ 模板中沒有 SubWeapon 區塊。")


        # === 從視窗標題推斷檔名 ===
        full_title = self.windowTitle().strip() or tr("window.main_unnamed")
        if " - " in full_title:
            filename_part = full_title.split(" - ", 1)[1]
        else:
            filename_part = tr("filename.unnamed")

        for bad_char in '\\/:*?"<>|':
            filename_part = filename_part.replace(bad_char, "_")

        filename_part = os.path.splitext(filename_part)[0]
        suggested_filename = f"{filename_part}.roc"

        # === 顯示另存新檔 ===
        app = QApplication.instance() or QApplication([])
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            tr("dialog.save_roc_file"),
            suggested_filename,
            tr("dialog.filter_roc_file")
        )

        if not file_path:
            return

        # 確保副檔名正確
        if not file_path.lower().endswith(".roc"):
            file_path += ".roc"

        # === 直接轉成 base64 並寫出 ROC 檔 ===
        try:
            encoded = base64.b64encode(json.dumps(new_data, ensure_ascii=False).encode("utf-8")).decode("utf-8")
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(encoded)
            print(f"✅ 已新增效果並更新 Status，直接輸出 ROC 檔：{file_path}")
        except Exception as e:
            QMessageBox.critical(self, tr("message.title.error"), tr("message.roc_save_failed", error=e))
            print(f"❌ 轉換失敗：{e}")


        
        
    def save_as_file(self):
        # 預設資料夾
        default_dir = os.path.join(os.getcwd(), "裝備")

        # 預設檔名
        full_title = self.windowTitle().strip() or tr("window.main_unnamed")
        if " - " in full_title:
            filename_part = full_title.split(" - ", 1)[1]
        else:
            filename_part = tr("filename.unnamed")

        # 路徑 + 檔名
        default_path = os.path.join(default_dir, filename_part)
        current = getattr(self, "current_file", None)
        if current and needs_format_confirmation(current):
            default_path = os.path.splitext(current)[0] + "_v3.json"

        file_path, selected_filter = QFileDialog.getSaveFileName(
            self, tr("dialog.save_as"), default_path,
            "JSON Files (*.json);;PNG 專案圖片 (*.png)"
        )
        if file_path:
            if not file_path.lower().endswith((".json", ".png")):
                file_path += ".png" if "*.png" in selected_filter else ".json"
            self.save_to_file(file_path)

    # === CORE DEDUP PHASE 8: CHARACTER BUILD ADAPTER ===
    def collect_character_build(self):
        data = {}

        # 儲存 input_fields
        for key, field in self.input_fields.items():
            if isinstance(field, QComboBox):
                if key == "JOB":
                    data[key] = field.currentData() if field.currentData() is not None else field.currentText()
                elif key == "寵物蛋_階級":
                    data[key] = PET_GRADES[field.currentIndex()]
                else:
                    data[key] = field.currentText()
            else:
                data[key] = field.text()

        # 儲存裝備與卡片欄位
        for part, info in self.refine_inputs_ui.items():
            data[f"{part}_equip"] = info["equip"].text()
            for i, card_input in enumerate(info["cards"]):
                data[f"{part}_card{i+1}"] = card_input.text()
            if "note" in info:
                data[f"{part}_note"] = info["note"].toPlainText()

        # 技能與怪物資訊整合
        data["skill_name"] = self.skill_box.currentText()
        data["size"] = self.size_box.currentIndex()
        data["element"] = self.element_box.currentIndex()
        data["race"] = self.race_box.currentIndex()
        data["class"] = self.class_box.currentIndex()
        data["mdef"] = self.mdef_input.text()
        data["mdefc"] = self.mdefc_input.text()
        data["mres"] = self.mres_input.text()
        data["monster_luk"] = self.monster_luk_input.text()
        data["def"] = self.def_input.text()
        data["defc"] = self.defc_input.text()
        data["res"] = self.res_input.text()
        data["element_lv"] = self.element_lv_input.text()

        # 技能 buff（把目前勾選的技能轉回 buff id）
        buff_ids = []
        for name, checkbox in self.skill_checkboxes.items():
            if not checkbox.isChecked():
                continue

            entry = all_skill_entries.get(name, {})
            raw_buff = entry.get("buff")
            buff_ids.extend(sorted(self._parse_buff_ids(raw_buff)))

        # 去重後存回字串
        data["buff"] = ",".join(sorted(set(buff_ids), key=lambda x: int(x) if x.isdigit() else x))

        build = CoreCharacterBuild.from_dict(data)
        self.last_character_build = build
        combat_state = self.collect_character_calculation_runtime()
        # 沒有 buff ID 的項目另存，保留上方舊版 buff 字串的格式。
        self._skill_buffs.save(
            {name for name, cb in self.skill_checkboxes.items() if cb.isChecked()}, combat_state)
        selections = self._collect_project_triggers()
        if selections:
            combat_state["attack_trigger_selections"] = selections
        build = build.with_combat_state(combat_state)
        self.last_character_build = build
        return build

    def save_to_file(self, file_path):
        try:
            if needs_format_confirmation(file_path) and not confirm_action(
                self, "確認覆蓋舊版存檔",
                f"確定要覆蓋「{os.path.basename(file_path)}」嗎？\n"
                "確認後將以新的 Rust v3 格式儲存，舊版程式可能無法開啟。\n"
                "若要保留原檔，請取消並使用「另存新檔」。",
                action="覆蓋並儲存",
            ):
                return
            if file_path.lower().endswith(".png"):
                self._project_image_damage_lines = None
                self._calc_timer.stop()
                if not self._perform_total_effect_update() or self._project_image_damage_lines is None:
                    raise ValueError("傷害計算未完成，無法儲存專案圖片")
            build = self.collect_character_build()
            data = self._build_storage().encode(self._project_snapshot(build))
            self.last_character_build = build
            if file_path.lower().endswith(".png"):
                title = os.path.splitext(os.path.basename(file_path))[0]
                request = self.last_core_effect_request
                notes = {}
                for slot in request.slots:
                    if not slot.note.strip():
                        continue
                    try:
                        parsed = parse_lua_effects_with_variables(
                            slot.note, request.refine_inputs, request.get_values, slot.grade,
                            unit_map, size_map, effect_map, hide_unrecognized=False,
                            current_location_slot=slot.slot_id,
                        )
                        notes[slot.part_name] = "\n".join(str(line) for line in parsed if str(line).strip()) or slot.note
                    except Exception:
                        notes[slot.part_name] = slot.note
                project_image.save_project(file_path, data, project_image.build_report(self, title, self._project_image_damage_lines, notes, app_version=Version, region=Server_area))
            else:
                self._atomic_json_write(file_path, data)
            self.current_file = file_path
            self.update_window_title()
            self._workspace_mark_saved(file_path)
            if file_path.lower().endswith(".png"):
                self._show_project_image_saved_notice(file_path)
        except Exception as e:
            QMessageBox.critical(self, tr("message.title.save_failed"), tr("message.file_save_failed", error=e))


    def _show_project_image_saved_notice(self, file_path):
        label = getattr(self, "_shortcut_notice_label", None)
        if label is None:
            return
        sequence, name = getattr(self, "_shortcut_notice_last_action", ("", ""))
        if label.isHidden() or getattr(self, "_shortcut_notice_closing", False) or sequence not in ("Ctrl+S", "Ctrl+Shift+S"):
            sequence, name = "", "圖片已儲存"
        self._show_shortcut_notice(sequence, name, image_path=file_path)

    def _open_saved_project_image(self, link):
        label = getattr(self, "_shortcut_notice_label", None)
        path = label.property("savedImagePath") if label is not None else None
        if link == "open-image" and path:
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
                QMessageBox.warning(self, "開啟圖片失敗", "無法開啟圖片，請至儲存位置查看。")

    def save_file(self):
        if not self.current_file:
            self.save_as_file()  # 如果還沒指定檔案，就當成另存新檔
        else:
            self.save_to_file(self.current_file)


    def load_json_direct(self, file_path, *, temporary=False):
        try:
            self.skill_filter_input.clear()
            self.load_saved_inputs(file_path)
            #self.update_window_title()
            self.refresh_skill_list()
            if getattr(self, "last_character_build", None) is not None:
                self.apply_character_combat_state(self.last_character_build)
            self.trigger_total_effect_update()
        except Exception as e:
            QMessageBox.critical(self, tr("message.title.error"), tr("message.load_failed", error=str(e)))
            return
        if not temporary:
            return
        # Only remove the unique temporary file created by this RRF import.
        try:
            os.remove(file_path)
            print(f"已刪除暫存 JSON：{file_path}")
            name = file_path.replace("tmp", "").replace("\\", "")
            self.setWindowTitle(tr("window.main_with_file", version=Version, filename=name, Server_area=Server_area))
            self.current_file = None
        except Exception as e:
            print(f"刪除 JSON 失敗：{e}")

    def open_rrf_and_import(self):
        import subprocess, os, json
        from rrf_to_App_raw_v4 import run_rrf_main

        # 執行 rrf_to_App.py
        #subprocess.run(["python", "rrf_to_App.py"])
        json_path = run_rrf_main(
            iteminfo_dict=self.parsed_items,
            sequipment_data=self.equipment_data,
            parent=self,
        )
        if not json_path:
            return
        if not os.path.exists(json_path):
            QMessageBox.warning(self, tr("message.title.error"), tr("message.json_file_not_found", path=json_path))
            return

        # ★ 自動載入 JSON（不跳視窗）
        self.load_json_direct(json_path, temporary=True)


    def open_project_file(self):
        """一次開啟多份角色 JSON；每份對應一個獨立工作空間。

        不覆寫任何既有分頁或原始專案檔案。已開啟的路徑直接沿用。
        """
        default_dir = os.path.join(os.getcwd(), "裝備")
        file_paths, _ = QFileDialog.getOpenFileNames(
            self,
            tr("dialog.select_project_file"),
            default_dir,
            "專案檔 (*.json *.png);;JSON Files (*.json);;PNG 專案圖片 (*.png)",
        )
        if not file_paths:
            return

        def normalized_path(path):
            return os.path.normcase(os.path.realpath(os.path.abspath(path)))

        # 先讀取及驗證，失敗的檔案不建立分頁，其他檔案繼續處理。
        opened_paths = {
            normalized_path(record["file"]): index
            for index, record in enumerate(self._project_records)
            if record.get("file")
        }
        pending = []
        failures = []
        seen = set()
        last_existing_index = None
        for path in file_paths:
            key = normalized_path(path)
            if key in seen:
                continue
            seen.add(key)
            if key in opened_paths:
                last_existing_index = opened_paths[key]
                continue
            try:
                raw_data = project_image.read_project(path)
                if not isinstance(raw_data, dict):
                    raise ValueError("JSON 根節點必須是物件")
                build = CoreCharacterBuild.from_dict(raw_data)
                snapshot = build.to_dict(include_metadata=True)
                if not isinstance(snapshot, dict):
                    raise ValueError("專案內容無法轉換為角色配置")
                pending.append((os.path.abspath(path), snapshot))
            except Exception as exc:
                failures.append(f"{os.path.basename(path)}：{exc}")

        if pending:
            # 建立分頁前保存當前尚未存檔的狀態，避免分頁切換遺失修改。
            try:
                self._capture_workspace_project()
            except Exception as exc:
                QMessageBox.warning(self, "開啟專案失敗", f"目前工作空間無法暫存：{exc}")
                return

            first_new_index = len(self._project_records)
            self._project_switching = True
            try:
                for path, snapshot in pending:
                    self._project_records.append({
                        "data": snapshot,
                        "file": path,
                        "name": os.path.basename(path),
                        "undo": [], "redo": [],
                        "saved_hash": self._workspace_fingerprint(snapshot),
                    })
                    index = self.project_tabs.addTab("")
                    self._refresh_workspace_tab_label(index)
            finally:
                self._project_switching = False
            # 切換至第一個新專案；其餘已全部開在工作空間分頁。
            self.project_tabs.setCurrentIndex(first_new_index)
        elif last_existing_index is not None:
            self.project_tabs.setCurrentIndex(last_existing_index)

        # 同步暫存工作階段，下次重新開啟程式仍可恢復分頁。
        if pending:
            try:
                self._persist_workspace_session()
            except Exception as exc:
                QMessageBox.warning(self, "暫存工作空間失敗", str(exc))
        if failures:
            QMessageBox.warning(self, "部分專案無法開啟", "以下檔案未開啟：\n" + "\n".join(failures))


    def clear_current_edit(self):
        self.current_edit_part = None
        self.current_edit_label.setText(tr("label.current_part"))
        self.unsync_button.setVisible(False)
        self.apply_equip_button.setVisible(False)
        self.unsync_button2.setVisible(False)
        self.apply_to_note_button.setVisible(False)
        self.clear_field_button2.setVisible(False)
        self.clear_field_button.setVisible(False)

        for part_name, widgets in self.refine_inputs_ui.items():
            widgets["equip"].setEnabled(True)
            widgets["refine"].setEnabled(True)
            widgets["grade"].setEnabled(True)
            for card_input in widgets["cards"]:
                card_input.setEnabled(True)
            # ✅ 移除所有欄位的背景色
            widgets["equip"].setStyleSheet("")
            for card_input in widgets["cards"]:
                card_input.setStyleSheet("")
            widgets["note"].setStyleSheet("")
            widgets["note_ui"].setStyleSheet("")
            
        #self.display_item_info()
        #self.display_all_effects()
        #self.replace_custom_calc_content()

        self.global_refine_input.setVisible(True)
        self.global_grade_combo.setVisible(True)
        self._set_enchant_tool_target()
        self._set_lapine_upgrade_tool_target()
        self._schedule_item_search()
        self._last_calc_state = None
        self.trigger_total_effect_update()


    def set_edit_lock(self, part_name, field_name):


        #self.display_item_info()
        self.global_refine_input.setVisible(False)
        self.global_grade_combo.setVisible(False)
        self.trigger_total_effect_update()
        self._schedule_item_search()


    def _description_translation_cache_path(self) -> str:
        data_dir = os.path.join(get_app_base_dir(), "data")
        os.makedirs(data_dir, exist_ok=True)
        return os.path.join(data_dir, "kro_description_translation_cache.json")

    def _load_description_translation_cache(self) -> dict:
        try:
            with open(self._description_translation_cache_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_description_translation_cache(self):
        path = self._description_translation_cache_path()
        tmp_path = path + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(
                    self._description_translation_cache,
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
            os.replace(tmp_path, path)
        except OSError as exc:
            print(f"⚠️ 翻譯快取儲存失敗：{exc}")
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass

    @staticmethod
    def _description_text_for_translation(item: dict) -> str:
        lines = item.get("description", []) if isinstance(item, dict) else []
        text = "\n".join(str(line) for line in lines)
        # 只用於判斷是否有可翻譯的韓文；顯示用資料仍保留原始 ^RRGGBB 色碼與換行。
        text = re.sub(r"\^[0-9A-Fa-f]{6}", "", text)
        return text.strip()

    @staticmethod
    def _description_translation_key(item: dict) -> str:
        lines = item.get("description", []) if isinstance(item, dict) else []
        raw_text = "\n".join(str(line) for line in lines)
        # v2：快取內容包含原始色碼與逐行結構，避免讀到舊版純文字快取。
        payload = ("ko>zh-TW:ro-desc-v2\n" + raw_text).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    @staticmethod
    def _set_translated_description_html(widget: QTextEdit, translated_ro_text: str):
        # split('\n') 會保留中間與尾端空白行；再沿用原本 RO 色碼 HTML 轉換器。
        widget.setHtml(convert_description_to_html(str(translated_ro_text).split("\n")))

    def _set_translate_button_state(self, state: str, text: str, *, enabled: bool):
        """統一設定翻譯按鈕的文字、可用狀態與視覺強度。"""
        if not hasattr(self, "translate_desc_button"):
            return

        button = self.translate_desc_button
        button.setText(text)
        button.setEnabled(bool(enabled))

        # 翻譯中的 disabled 按鈕若沿用系統樣式通常會變成很淡的灰字。
        # busy 狀態改用目前系統 Highlight / HighlightedText，深淺色主題都能保持醒目。
        if state == "busy":
            button.setStyleSheet(
                "QPushButton {"
                "  background-color: palette(highlight);"
                "  color: palette(highlighted-text);"
                "  border: 2px solid palette(highlight);"
                "  border-radius: 4px;"
                "  font-weight: 700;"
                "  padding: 2px 5px;"
                "}"
                "QPushButton:disabled {"
                "  background-color: palette(highlight);"
                "  color: palette(highlighted-text);"
                "  border: 2px solid palette(highlight);"
                "  font-weight: 700;"
                "}"
            )
        elif state == "done":
            button.setStyleSheet(
                "QPushButton { font-weight: 700; border-width: 2px; }"
            )
        elif state == "error":
            button.setStyleSheet(
                "QPushButton { font-weight: 700; border-width: 2px; }"
            )
        elif state == "cached":
            button.setStyleSheet("QPushButton { font-weight: 600; }")
        else:
            button.setStyleSheet("")

    def _clear_translation_complete_state(self):
        self._translation_complete_item_id = None
        self.update_translate_description_button()

    def _on_description_translation_status(self, item_id: int, status: str):
        if self._translation_in_progress_item_id != int(item_id):
            return

        status_text = {
            "connecting": tr("button.translation_connecting", "連線中..."),
            "saving": tr("button.translation_saving", "儲存中..."),
        }.get(str(status), tr("button.translating_description", "翻譯中..."))
        self._translation_busy_text = status_text
        self.update_translate_description_button()

    def _on_description_translation_progress(self, item_id: int, current: int, total: int):
        if self._translation_in_progress_item_id != int(item_id):
            return
        current = max(0, int(current))
        total = max(1, int(total))
        self._translation_busy_text = f"翻譯 {current}/{total}"
        self.update_translate_description_button()

    def _description_item_id(self):
        """Description actions follow the inspected item, not a filtered candidate."""
        return getattr(self, "_last_displayed_item_id", self.result_box.currentData())

    def update_translate_description_button(self, *_):
        if not hasattr(self, "translate_desc_button"):
            return

        item_id = self._description_item_id()
        try:
            item_id = int(item_id)
        except (TypeError, ValueError):
            item_id = 0

        item = getattr(self, "parsed_items", {}).get(item_id, {})
        source_text = self._description_text_for_translation(item)
        has_korean = bool(re.search(r"[\u1100-\u11FF\u3130-\u318F\uAC00-\uD7A3]", source_text))
        showing_translation = getattr(self, "_translated_item_id", None) == item_id

        # 1) 執行中的工作優先顯示，目前會依階段變成：連線中 / 翻譯 n/N / 儲存中。
        if self._translation_in_progress_item_id is not None:
            busy_text = self._translation_busy_text or tr(
                "button.translating_description", "翻譯中..."
            )
            self._set_translate_button_state("busy", busy_text, enabled=False)
            self.translate_desc_button.setToolTip(
                tr("tooltip.translation_in_progress", "正在翻譯目前物品說明，請稍候。")
            )
            return

        # 2) 剛完成時短暫顯示完成狀態，之後自動切回可操作的「顯示原文」。
        if self._translation_complete_item_id == item_id:
            self._set_translate_button_state(
                "done",
                tr("button.translation_complete", "翻譯完成"),
                enabled=True,
            )
            self.translate_desc_button.setToolTip(
                tr("tooltip.translation_complete", "翻譯完成；按下可切回韓文原文。")
            )
            return

        # 3) 已顯示翻譯時，按鈕改成切回原文。
        if showing_translation:
            self._set_translate_button_state(
                "normal",
                tr("button.show_original_description", "顯示原文"),
                enabled=True,
            )
            self.translate_desc_button.setToolTip(
                tr("tooltip.show_original_description", "切回目前物品的韓文原始說明。")
            )
            return

        # 4) 無選取 / 沒有可翻文字。
        if not item_id or not source_text:
            self._set_translate_button_state(
                "normal", tr("button.translate_description", "翻譯說明"), enabled=False
            )
            self.translate_desc_button.setToolTip(
                tr("tooltip.translate_description_empty", "目前沒有可翻譯的物品說明。")
            )
            return

        if not has_korean:
            self._set_translate_button_state(
                "normal", tr("button.translation_not_needed", "無需翻譯"), enabled=False
            )
            self.translate_desc_button.setToolTip(
                tr("tooltip.translate_description_no_korean", "目前物品說明沒有偵測到韓文。")
            )
            return

        # 5) 失敗狀態保留在按鈕上；按一次即可重試。
        error_message = self._translation_error_by_item.get(item_id)
        if error_message:
            self._set_translate_button_state(
                "error", tr("button.translation_failed", "翻譯失敗"), enabled=True
            )
            self.translate_desc_button.setToolTip(
                tr(
                    "tooltip.translation_failed_retry",
                    "上次翻譯失敗，按下可重試。\n{error}",
                    error=error_message,
                )
            )
            return

        # 6) 有本機快取時不需要再連 Google，明確顯示「已有翻譯」。
        cache_key = self._description_translation_key(item)
        cached = self._description_translation_cache.get(cache_key)
        if isinstance(cached, str) and cached.strip():
            self._set_translate_button_state(
                "cached", tr("button.translation_cached", "已有翻譯"), enabled=True
            )
            self.translate_desc_button.setToolTip(
                tr("tooltip.translation_cached", "已有本機翻譯快取，按下可立即顯示。")
            )
            return

        self._set_translate_button_state(
            "normal", tr("button.translate_description", "翻譯說明"), enabled=True
        )
        self.translate_desc_button.setToolTip(
            tr(
                "tooltip.translate_description",
                "將目前物品的韓文說明翻譯為繁體中文（免 API Key）。",
            )
        )

    def toggle_translate_selected_description(self):
        item_id = self._description_item_id()
        try:
            item_id = int(item_id)
        except (TypeError, ValueError):
            return

        item = getattr(self, "parsed_items", {}).get(item_id)
        if not item:
            return

        # 已在顯示翻譯時，再按一次就回到原始 KRO 說明。
        if getattr(self, "_translated_item_id", None) == item_id:
            self._translated_item_id = None
            self._translation_complete_item_id = None
            self._translation_complete_timer.stop()
            self.desc_text.setHtml(convert_description_to_html(item.get("description", [])))
            self.update_translate_description_button()
            return

        source_text = self._description_text_for_translation(item)
        if not source_text:
            return

        if not re.search(r"[\u1100-\u11FF\u3130-\u318F\uAC00-\uD7A3]", source_text):
            QMessageBox.information(
                self,
                tr("message.title.notice", "提示"),
                tr("message.no_korean_description", "目前物品說明沒有偵測到韓文。"),
            )
            return

        cache_key = self._description_translation_key(item)
        # 再次按下即代表使用者要重試；先清除上一筆失敗狀態。
        self._translation_error_by_item.pop(item_id, None)
        cached = self._description_translation_cache.get(cache_key)
        if isinstance(cached, str) and cached.strip():
            self._translated_item_id = item_id
            self._set_translated_description_html(self.desc_text, cached)
            self.update_translate_description_button()
            return

        # 同時間只允許一個翻譯工作，避免連點造成重複請求。
        if self._translate_worker is not None and self._translate_worker.isRunning():
            return

        description_lines = [str(line) for line in item.get("description", [])]
        worker = GoogleTranslateWorker(item_id, description_lines, cache_key, self)
        worker.translated_signal.connect(self._on_description_translated)
        worker.error_signal.connect(self._on_description_translation_error)
        worker.status_signal.connect(self._on_description_translation_status)
        worker.progress_signal.connect(self._on_description_translation_progress)
        worker.finished.connect(self._on_description_translation_finished)
        self._translate_worker = worker
        self._translation_in_progress_item_id = item_id
        self._translation_busy_text = tr("button.translation_preparing", "準備中...")
        self._translation_complete_item_id = None
        self._translation_complete_timer.stop()
        # 先更新狀態再啟動，按下去會立即看到醒目的「準備中...」。
        self.update_translate_description_button()
        worker.start()

    def _on_description_translated(self, item_id: int, cache_key: str, translated: str):
        self._translation_error_by_item.pop(int(item_id), None)
        self._description_translation_cache[cache_key] = translated
        self._save_description_translation_cache()

        current_item_id = self._description_item_id()
        try:
            current_item_id = int(current_item_id)
        except (TypeError, ValueError):
            current_item_id = 0

        # 使用者翻譯途中若已切到別件，只存快取，不覆蓋目前畫面。
        if current_item_id == int(item_id):
            self._translated_item_id = int(item_id)
            self._set_translated_description_html(self.desc_text, translated)

    def _on_description_translation_error(self, item_id: int, message: str):
        self._translation_error_by_item[int(item_id)] = str(message)
        current_item_id = self._description_item_id()
        try:
            current_item_id = int(current_item_id)
        except (TypeError, ValueError):
            current_item_id = 0

        if current_item_id == int(item_id):
            QMessageBox.warning(
                self,
                tr("message.title.notice", "提示"),
                tr(
                    "message.translate_description_failed",
                    "Google 翻譯失敗，已保留原始說明。\n{error}",
                    error=message,
                ),
            )

    def _on_description_translation_finished(self):
        worker = self._translate_worker
        finished_item_id = self._translation_in_progress_item_id
        self._translate_worker = None
        self._translation_in_progress_item_id = None
        self._translation_busy_text = ""
        if worker is not None:
            worker.deleteLater()

        # 成功時先保留約 1.2 秒「翻譯完成」，讓狀態真的看得到；
        # 失敗則由 update_translate_description_button() 顯示「翻譯失敗」。
        if (
            finished_item_id is not None
            and finished_item_id == getattr(self, "_translated_item_id", None)
            and finished_item_id not in self._translation_error_by_item
        ):
            self._translation_complete_item_id = int(finished_item_id)
            self._translation_complete_timer.start()
        else:
            self._translation_complete_item_id = None

        self.update_translate_description_button()


    def update_divine_pride_button(self, *_):
        """依目前下拉選項更新 Divine Pride 按鈕狀態。"""
        if not hasattr(self, "divine_pride_button"):
            return

        item_id = self._description_item_id()
        try:
            item_id = int(item_id)
        except (TypeError, ValueError):
            item_id = 0

        enabled = item_id > 0
        self.divine_pride_button.setEnabled(enabled)

        if enabled:
            self.divine_pride_button.setToolTip(
                f"開啟物品 ID {item_id} 的 Divine Pride 資料頁"
            )
        else:
            self.divine_pride_button.setToolTip(
                tr("tooltip.open_divine_pride", "請先選擇一個物品")
            )

    def open_selected_item_on_divine_pride(self):
        """使用系統預設瀏覽器開啟目前物品的 Divine Pride 頁面。"""
        item_id = self._description_item_id()
        try:
            item_id = int(item_id)
        except (TypeError, ValueError):
            QMessageBox.information(
                self,
                tr("message.title.notice", "提示"),
                tr("message.select_item_first", "請先選擇一個有效物品。"),
            )
            return

        url = QUrl(
            f"https://www.divine-pride.net/database/item/{item_id}"
        )
        if not QDesktopServices.openUrl(url):
            QMessageBox.warning(
                self,
                tr("message.title.notice", "提示"),
                tr(
                    "message.open_link_failed",
                    "無法開啟瀏覽器連結：{url}",
                    url=url.toString(),
                ),
            )

    def _force_all_items_enabled(self):
        if getattr(self, "load_kro_equipment_data", False):
            return True
        checkbox = getattr(self, "force_all_items_checkbox", None)
        return checkbox is not None and checkbox.isChecked()

    def _on_force_all_items_toggled(self, checked):
        if hasattr(self, "_item_search_timer"):
            self._item_search_timer.stop()
        self._last_calc_state = None
        try:
            # Search selection only updates the preview. The complete pipeline
            # below must own validation and its calculation-error card.
            self.update_combobox(initial=True, refresh_total_effects=False)
        finally:
            self.clear_global_state()
            self.trigger_total_effect_update()

    def _schedule_item_search(self, *_args):
        """延遲物品搜尋，快速輸入 / Backspace 時只執行最後一次查詢。"""
        if hasattr(self, "_item_search_timer"):
            self._item_search_timer.start()

    def _item_search_source_signature_value(self):
        """取得搜尋來源的輕量版本標記，資料被重載時自動讓索引失效。"""
        parsed_items = getattr(self, "parsed_items", {}) or {}
        equipment_data = getattr(self, "equipment_data", {}) or {}
        return (
            id(parsed_items),
            len(parsed_items),
            id(equipment_data),
            len(equipment_data),
        )

    def rebuild_item_search_index(self):
        """預先建立物品搜尋字串，避免每個按鍵都重新 join description。"""
        parsed_items = getattr(self, "parsed_items", {}) or {}
        equipment_data = getattr(self, "equipment_data", {}) or {}

        self._item_search_index = build_item_search_index(parsed_items, equipment_data)
        self._all_item_search_index = self._item_search_index
        self._item_search_index_signature = self._item_search_source_signature_value()
        self._all_item_search_index_signature = self._item_search_index_signature
        self._last_item_search_text = None
        self._last_item_search_target = None
        self._last_item_search_force_all = None

    def _item_search_edit_target(self):
        if self._force_all_items_enabled():
            return None
        current = getattr(self, "current_edit_part", None)
        if not current or " - " not in current:
            return None
        part, field = current.rsplit(" - ", 1)
        if part not in refine_parts or part == "技能":
            return None
        if part == "寵物蛋" and field != "裝備":
            return None
        if field != "裝備" and not field.startswith("卡片"):
            return None
        if part in ("左手(盾牌)", "飾品左", "飾品右") and field.startswith("卡片"):
            equip_input = getattr(self, "refine_inputs_ui", {}).get(part, {}).get("equip")
            equipment_name = equip_input.text().strip() if equip_input is not None else ""
            equipped_item = next((item for item in getattr(self, "parsed_items", {}).values()
                                  if str(item.get("name", "")).strip() == equipment_name), None)
            if part in ("飾品左", "飾品右") and equipped_item:
                return part, field, equipped_item
            part = iteminfo_card_target_part(part, equipped_item)
        return part, field

    def _item_matches_search_target(self, item, target):
        if target is None:
            return True
        part, field = target[:2]
        equipped = target[2] if len(target) > 2 else None
        return not iteminfo_search_slot_error(item, part, field, equipped_item=equipped)

    def _ensure_item_search_index(self):
        current_signature = self._item_search_source_signature_value()
        if (
            getattr(self, "_item_search_index_signature", None) != current_signature
            or not hasattr(self, "_item_search_index")
        ):
            self.rebuild_item_search_index()
        if (self._force_all_items_enabled()
                and getattr(self, "_all_item_search_index_signature", None) != current_signature):
            parsed_items = getattr(self, "parsed_items", {}) or {}
            self._all_item_search_index = self._item_search_index
            self._all_item_search_index_signature = current_signature

    def _select_item_in_search_by_name(self, item_name):
        """Inspect a worn item from all iteminfo, independently of candidates/effects."""
        name = str(item_name or "").strip()
        if not name:
            return False

        self._ensure_item_search_index()

        # 若前面有使用者輸入造成的 debounce，先取消，避免稍後覆蓋本次定位。
        if hasattr(self, "_item_search_timer"):
            self._item_search_timer.stop()

        target_item_id = None
        name_folded = name.casefold()

        # Existing projects can contain misplaced items or items without an
        # equipment effect block. Neither condition prevents reading iteminfo.
        for item_id, item in getattr(self, "parsed_items", {}).items():
            if str(item.get("name", "")).strip().casefold() == name_folded:
                target_item_id = item_id
                break

        # 維持舊版 UX：點已裝備欄位時搜尋欄是空白，不顯示物品名稱。
        search_was_blocked = self.search_input.blockSignals(True)
        try:
            self.search_input.clear()
        finally:
            self.search_input.blockSignals(search_was_blocked)

        self.update_combobox(initial=True, preferred_item_id=target_item_id, refresh_total_effects=False)
        if target_item_id is None:
            return False
        if self.result_box.findData(target_item_id) < 0:
            # Show the worn item as a placeholder, never as a selectable search
            # candidate. Applying it still uses the normal slot validation.
            was_blocked = self.result_box.blockSignals(True)
            try:
                self.result_box.setPlaceholderText(f"{target_item_id} - {name}（目前裝備）")
                self.result_box.setCurrentIndex(-1)
            finally:
                self.result_box.blockSignals(was_blocked)
            self.display_item_info(item_id=target_item_id, refresh_total_effects=False)
            self.update_divine_pride_button()
            self.update_translate_description_button()
        return True

    def update_combobox(self, initial=False, preferred_item_id=None, *, refresh_total_effects=False):
        """使用預建索引搜尋，並整批更新 QComboBox，避免逐字輸入造成 UI 卡頓。

        preferred_item_id 用於程式主動定位某件裝備時，確保搜尋結果完成後
        直接選中指定物品，而不是先跳到第一筆或沿用舊選擇。
        """
        self._ensure_item_search_index()

        keyword_text = self.search_input.text().strip().casefold()
        target = self._item_search_edit_target()
        force_all = self._force_all_items_enabled()

        # 相同關鍵字不重建結果；initial=True 用於資料重載/初始化時強制刷新。
        if (
            not initial
            and getattr(self, "_last_item_search_text", None) == keyword_text
            and getattr(self, "_last_item_search_target", None) == target
            and getattr(self, "_last_item_search_force_all", None) == force_all
        ):
            if preferred_item_id is not None:
                index = self.result_box.findData(preferred_item_id)
                if index >= 0:
                    self.result_box.setCurrentIndex(index)
            return
        self._last_item_search_text = keyword_text
        self._last_item_search_target = target
        self._last_item_search_force_all = force_all

        keywords = keyword_text.split()
        previous_item_id = self.result_box.currentData()
        matches = []

        # 無論搜尋欄是否為空，都從完整索引建立結果；不限制前 500 筆。
        # 搜尋字串本身已在 rebuild_item_search_index() 預先建立，避免每次重組 description。
        search_index = self._all_item_search_index if force_all else self._item_search_index
        for item_id, item, searchable_text, display_text in search_index:
            if keywords and not all(keyword in searchable_text for keyword in keywords):
                continue
            if not self._item_matches_search_target(item, target):
                continue

            matches.append((item_id, item, display_text))

        self.filtered_items = {item_id: item for item_id, item, _ in matches}

        # clear()/addItem()/setCurrentIndex() 都可能觸發 currentIndexChanged；
        # 搜尋結果建置期間暫停 signal 與 repaint，完成後只刷新一次詳細資訊。
        was_blocked = self.result_box.blockSignals(True)
        updates_enabled = self.result_box.updatesEnabled()
        self.result_box.setUpdatesEnabled(False)

        try:
            self.result_box.setPlaceholderText("")
            self.result_box.clear()

            for item_id, _item, display_text in matches:
                self.result_box.addItem(display_text, item_id)

            if self.result_box.count() > 0:
                index = -1

                # 程式主動要求定位特定裝備時，以指定物品優先。
                if preferred_item_id is not None:
                    index = self.result_box.findData(preferred_item_id)

                # 一般文字搜尋則盡量保留使用者原本選取。
                if index < 0:
                    index = self.result_box.findData(previous_item_id)
                if index < 0:
                    index = 0

                self.result_box.setCurrentIndex(index)
        finally:
            self.result_box.blockSignals(was_blocked)
            self.result_box.setUpdatesEnabled(updates_enabled)
            self.result_box.update()

        # 批次更新完成後，只執行一次原本由 currentIndexChanged 負責的 UI 更新。
        if self.result_box.count() > 0:
            self.display_item_info(refresh_total_effects=refresh_total_effects)
            self.update_total_effect_display()
            self.update_divine_pride_button()
            self.update_translate_description_button()
        else:
            # Do not leave a previously selected (now disallowed) item available
            # in the Apply field when this slot has no matching candidates.
            for name in ("name_field", "kr_name_field", "slot_field", "desc_text",
                         "equip_text", "sim_effect_text"):
                field = getattr(self, name, None)
                if field is not None:
                    field.clear()
            self._last_displayed_item_id = None
            self.update_divine_pride_button()
            self.update_translate_description_button()


    def display_item_info(
        self,
        refine_override=None,
        grade_override=None,
        *,
        refresh_total_effects=False,
        item_id=None,
    ):
        '''
        根據目前選取的物品，顯示其詳細資訊。

        refresh_total_effects=False 時只刷新「目前裝備效果」預覽，
        不重算整套裝備 / 傷害。
        '''
        if item_id is None:
            if self.result_box.currentIndex() == -1:
                return
            item_id = self.result_box.currentData()
            item = self.filtered_items.get(item_id)
        else:
            item = getattr(self, "parsed_items", {}).get(item_id)
        if not item:
            return
        self.name_field.setText(item['name'])
        self.kr_name_field.setText(item.get('kr_name', ''))
        self.slot_field.setText(str(item.get('slot', 0)))

        # 換物品時回到原文；同一物品因精煉/階級刷新時則保留目前翻譯檢視。
        if getattr(self, "_last_displayed_item_id", None) != item_id:
            self._translated_item_id = None
        self._last_displayed_item_id = item_id

        source_text = self._description_text_for_translation(item)
        cache_key = self._description_translation_key(item) if source_text else ""
        cached_translation = self._description_translation_cache.get(cache_key) if cache_key else None
        if (
            getattr(self, "_translated_item_id", None) == item_id
            and isinstance(cached_translation, str)
            and cached_translation.strip()
        ):
            self._set_translated_description_html(self.desc_text, cached_translation)
        else:
            html = convert_description_to_html(item['description'])
            self.desc_text.setHtml(html)
            if getattr(self, "_translated_item_id", None) == item_id:
                self._translated_item_id = None

        self.update_translate_description_button()
        # 顯示裝備原始資料區塊（若有）
        if item_id in self.equipment_data:
            block_text = self.equipment_data[item_id]
            # === Combiitem → 顯示套裝需求（裝備名稱） ===
            # 需求：使用 Combiitem 裡的「套裝ID」去找對應套裝區塊，並解析其中 Item={...} 的需求裝備。
            def _extract_combi_ids(_block_text: str) -> list[int]:
                m = re.search(r"Combiitem\s*=\s*\{([^}]*)\}", _block_text)
                if not m:
                    return []
                ids: list[int] = []
                for x in m.group(1).split(','):
                    x = x.strip()
                    if x.isdigit():
                        ids.append(int(x))
                return ids

            def _extract_combo_items(_combo_text: str) -> list[int]:
                m = re.search(r"Item\s*=\s*\{([^}]*)\}", _combo_text)
                if not m:
                    return []
                out: list[int] = []
                for x in m.group(1).split(','):
                    x = x.strip()
                    if x.isdigit():
                        out.append(int(x))
                # 去重但保留順序
                seen = set()
                uniq = []
                for i in out:
                    if i not in seen:
                        seen.add(i)
                        uniq.append(i)
                return uniq

            combi_ids = _extract_combi_ids(block_text)
            combi_lines: list[str] = []
            if combi_ids:
                #combi_lines.append("========= Combiitem 套裝需求 =========")
                for combi_id in combi_ids:
                    combo_block = self.equipment_data.get(combi_id, "")
                    need_ids = _extract_combo_items(combo_block)

                    combo_name = self.parsed_items.get(combi_id, {}).get("name", f"套裝ID {combi_id}")
                    if not need_ids:
                        #combi_lines.append(f"🧩 {combo_name}（{combi_id}）：（找不到 Item={{...}}）")
                        combi_lines.append(f"🧩 {combo_name}：（找不到 Item={{...}}）")
                        continue

                    need_names = [self.parsed_items.get(iid, {}).get("name", f"ID:{iid}") for iid in need_ids]
                    #combi_lines.append(f"🧩 {combo_name}（{combi_id}）")
                    combi_lines.append(f"🧩 {combo_name}")
                    combi_lines.append("↳  需求：" + "、".join(need_names))
            if not combi_ids:
                self.combi_raw_text.clear()
            else:
                raw_blocks = []
                for cid in combi_ids:
                    combo_block = self.equipment_data.get(cid, "")
                    if combo_block:
                        raw_blocks.append(f"[{cid}] = {{\n{combo_block}\n}}")
                    else:
                        raw_blocks.append(f"[{cid}] 找不到資料")

                self.combi_raw_text.setPlainText("\n\n".join(raw_blocks))


            fullCombi_text = ("\n".join(combi_lines) if combi_lines else "")
            self.Combi_text.setPlainText(fullCombi_text)


            full_text = f"[{item_id}] = {{\n{block_text}\n}}"
            self.equip_text.setPlainText(full_text)
        else:
            self.equip_text.setPlainText("（此物品無對應裝備屬性資料）")
            self.combi_raw_text.clear()
            self.Combi_text.clear()
        # 模擬效果解析
        if item_id in self.equipment_data:
            # 偵測是否需要精煉欄位
            #self.refine_input.setVisible("GetRefineLevel(" in block_text)

            # 整理 get(...) 對應值
            get_values = {}
            for gid, label in stat_fields.items():
                widget = self.input_fields[label]
                if isinstance(widget, QComboBox):
                    get_values[gid] = widget.currentData()
                else:
                    try:
                        get_values[gid] = int(widget.text())
                    except ValueError:
                        get_values[gid] = 0

            # 整理 GetRefineLevel(...) 對應值
            refine_inputs = {}
            for label, info in refine_parts.items():
                slot_id = info["slot"]
                # 如果你原本使用 slot_id 做什麼，照樣用

                text = self.input_fields[label].text()
                try:
                    refine_inputs[slot_id] = int(text)
                except ValueError:
                    refine_inputs[slot_id] = 0

            # 裝備階級 GetEquipGradeLevel
            grade = 0
            if hasattr(self, "current_edit_part") and self.current_edit_part:
                part_name = self.current_edit_part.split(" - ")[0]
                key = f"{part_name}_階級"
                if key in self.input_fields:
                    grade = self.input_fields[key].currentIndex()
            
            hide_physical = self.hide_physical_checkbox.isChecked()
            hide_magical = self.hide_magical_checkbox.isChecked()
            hide_unrecognized = self.hide_unrecognized_checkbox.isChecked()
            # 抓目前裝備部位的 slot ID
            current_slot = None
            if self.current_edit_part:
                part_name = self.current_edit_part.split(" - ")[0]
                current_slot = refine_parts.get(part_name, {}).get("slot")
                grade = self.input_fields.get(f"{part_name}_階級", self.global_grade_combo).currentIndex()
            else:
                # ⬅️ 若沒選部位就用全域
                current_slot = None
                try:
                    refine_inputs[99] = int(self.global_refine_input.text())  # slot=99 為假設值
                except:
                    refine_inputs[99] = 0
                grade = self.global_grade_combo.currentIndex()


            # 呼叫新模擬效果解析器
            effects = parse_lua_effects_with_variables(
                block_text,
                refine_inputs,
                get_values,
                grade,
                unit_map,
                size_map,
                effect_map,
                hide_unrecognized,
                current_location_slot=current_slot or 99
            )


            hide_keywords = []
            if hide_physical:
                hide_keywords.append("物理")
            if hide_magical:
                hide_keywords.append("魔法")
                
            filtered_effects = self.filter_effects(effects)
            effect_dict = {}
            for line in filtered_effects:
                parsed = self.try_extract_effect(line)
                if parsed:
                    key, value, unit = parsed
                    key = self.normalize_effect_key(key)
                    #source_label = part_name  # or 卡片名稱 or 套裝來源

                    # 建立效果來源清單
                    #effect_dict.setdefault((key, unit), []).append((value, source_label))


                else:
                    continue  # 無法解析就略過，不佔用空間


            combined = []
            show_source = self.show_combo_source_checkbox.isChecked()
            for (key, unit), entries in sorted(effect_dict.items(), key=lambda x: x[0][0]):
                total = sum(val for val, _ in entries)
                if unit == "秒":
                    total = round(total, 1)
                    value_str = f"{total:+.1f}{unit}"
                else:
                    value_str = f"{total:+g}{unit}"

                if show_source:
                    for val, source in entries:
                        val_str = f"{val:+.1f}{unit}" if unit == "秒" else f"{val:+d}{unit}"
                        combined.append(f"{key} {val_str}  ← 〔{source}〕")
                    combined.append(f"🧮↳ {key} {value_str}  ← 〔總和〕🧮")
                else:
                    combined.append(f"{key} {value_str}")
    


            self.sim_effect_text.setPlainText("\n".join(combined))
            # 顯示結果
            self.sim_effect_text.setPlainText("\n".join(filtered_effects))
            
            if refresh_total_effects:
                self.display_all_effects()
            
            
        else:
            self.sim_effect_text.setPlainText("（無可解析效果）")
            


class UpdateNotesPageCheckWorker(QThread):
    """Verify the HTML page exists before loading it with Qt WebEngine."""
    page_ready = Signal(str)

    def __init__(self, url, parent=None):
        super().__init__(parent)
        self.url = url

    def run(self):
        try:
            from urllib.parse import urlparse
            parsed = urlparse(self.url)
            if parsed.scheme != "https" or not parsed.netloc or not parsed.path.lower().endswith(".html"):
                return
            # Verify the actual HTML page is reachable; do not use HEAD because some servers deny it.
            with requests.get(self.url, timeout=(4, 7), allow_redirects=True, stream=True,
                              headers={"Accept": "text/html"}) as response:
                response.raise_for_status()
                content_type = response.headers.get("Content-Type", "").lower()
                if content_type and not ("text/html" in content_type or "application/xhtml+xml" in content_type):
                    return
                preview = next(response.iter_content(chunk_size=4096), b"")
                if not preview.strip():
                    return
                self.page_ready.emit(response.url)
        except Exception:
            # Optional release notes must never prevent startup.
            return


class UpdateNotesVersionWorker(QThread):
    """背景檢查主程式版本，並用刪除資料畫面的規則掃描資料檔。"""
    newer_version = Signal(str)

    def __init__(self, data_folder, data_items, parent=None):
        super().__init__(parent)
        self.data_folder = data_folder
        self.data_items = list(data_items)

    def run(self):
        notices = []

        try:
            remote_version = read_remote_version_github(timeout=6)
            if remote_version and compare_versions(remote_version, Version) > 0:
                notices.append(
                    f"有新版本主程式：{Version} → {remote_version}，請檢查更新。"
                )
        except Exception as exc:
            print(f"[更新公告] 主程式版本檢查略過：{exc}")

        try:
            checked_files = find_outdated_data_files(
                data_folder=self.data_folder,
                items=self.data_items,
                owner=GITHUB_OWNER,
                repo=GITHUB_REPO,
                branch="main",
            )
            outdated_count = sum(
                1 for _filename, is_outdated in checked_files if is_outdated
            )
            if outdated_count:
                notices.append(
                    f"有 {outdated_count} 個過時的資料檔，請檢查資料更新。"
                )
        except Exception as exc:
            print(f"[更新公告] 資料檔新舊檢查略過：{exc}")

        if notices:
            self.newer_version.emit("\n".join(notices))


class UpdateNotesVersionLabel(QLabel):
    """只有確實偵測到新版本才顯示提示。"""

    def show_notice(self, message):
        self.setText(message)
        self.show()


def prepare_update_notes_dialog(parent, url, on_finished):
    """Load notes invisibly, then report a ready dialog or None (Qt GUI thread).

    Main window is displayed independently; only show the notes dialog after
    QWebEngineView reports a successful load. Once shown, the dialog is modal
    within this application and remains above every window opened by it.
    """
    try:
        from PySide6.QtWebEngineWidgets import QWebEngineView
        from PySide6.QtWebEngineCore import QWebEnginePage
    except ImportError as exc:
        print(f"[更新公告] QtWebEngine 無法載入，略過：{exc}")
        on_finished(None)
        return None

    class UpdateNotesDialog(QDialog):
        """公告顯示時固定在本程式最上層，但不設成全系統置頂。"""

        def __init__(self, owner=None):
            # WebEngine 載入期間仍維持獨立 top-level，避免建立瀏覽器原生視窗時
            # 讓主畫面發生 hide/show；透過 transient parent 建立原生擁有關係。
            super().__init__(None)
            self._notes_owner = owner
            self._front_raise_pending = False
            self._application_filter_installed = False
            self._attention_flash_serial = 0
            self.setObjectName("updateNotesDialog")
            self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            # 外框永遠保留相同寬度，閃爍時只換顏色，不會讓內容左右跳動。
            self.setStyleSheet("""
                QDialog#updateNotesDialog {
                    border: 4px solid transparent;
                }
                QDialog#updateNotesDialog[attentionFlash="true"] {
                    border-color: palette(highlight);
                }
            """)
            # 由全域事件篩選器實作「應用程式內模態」。若使用 Qt 原生
            # ApplicationModal，背景點擊會在到達事件篩選器前被丟棄，
            # 因而無法依需求讓公告閃爍提示。
            self.setWindowModality(Qt.WindowModality.NonModal)

            if owner is not None:
                try:
                    owner.winId()
                    self.winId()
                    owner_handle = owner.windowHandle()
                    dialog_handle = self.windowHandle()
                    if owner_handle is not None and dialog_handle is not None:
                        dialog_handle.setTransientParent(owner_handle)
                except (AttributeError, RuntimeError):
                    pass

        def _keep_in_front(self):
            self._front_raise_pending = False
            if (not self.isVisible() or
                    getattr(self._notes_owner, "_close_confirmation_active", False) or
                    getattr(self._notes_owner, "_workspace_closing", False)):
                return
            self.raise_()
            self.activateWindow()

        def _schedule_keep_in_front(self):
            if (self._front_raise_pending or not self.isVisible() or
                    getattr(self._notes_owner, "_close_confirmation_active", False) or
                    getattr(self._notes_owner, "_workspace_closing", False)):
                return
            self._front_raise_pending = True
            QTimer.singleShot(0, self._keep_in_front)

        def _set_attention_border(self, serial, active):
            if serial != self._attention_flash_serial or not self.isVisible():
                return
            self.setProperty("attentionFlash", bool(active))
            style = self.style()
            style.unpolish(self)
            style.polish(self)
            self.update()

        def _flash_attention(self):
            """點到公告以外的程式區域時，讓公告本身短暫閃爍。"""
            if not self.isVisible():
                return
            self._attention_flash_serial += 1
            serial = self._attention_flash_serial
            self._schedule_keep_in_front()
            # 只閃爍視窗四周的主題高亮框；網頁與文字內容維持原樣。
            for delay, active in (
                    (0, True), (120, False),
                    (240, True), (360, False),
                    (480, True), (650, False)):
                QTimer.singleShot(
                    delay,
                    lambda s=serial, value=active:
                    self._set_attention_border(s, value),
                )

        def eventFilter(self, watched, event):
            # 若程式在公告顯示期間建立或嘗試啟用另一個 top-level 視窗，
            # 下一輪事件立即把公告放回最上層。外部應用程式不受影響。
            if (self.isVisible() and isinstance(watched, QWidget) and
                    not getattr(self._notes_owner, "_close_confirmation_active", False) and
                    not getattr(self._notes_owner, "_workspace_closing", False)):
                watched_window = watched.window()
                outside_dialog = watched_window is not self
                event_type = event.type()
                pointer_attention_events = (
                        QEvent.Type.MouseButtonPress,
                        QEvent.Type.MouseButtonDblClick,
                        QEvent.Type.NonClientAreaMouseButtonPress,
                )
                if outside_dialog and event_type in pointer_attention_events:
                    self._flash_attention()
                    # 公告為應用程式內模態；不要讓背景點擊觸發原功能。
                    return True
                blocked_background_events = (
                    QEvent.Type.MouseButtonRelease,
                    QEvent.Type.MouseMove,
                    QEvent.Type.Wheel,
                    QEvent.Type.KeyPress,
                    QEvent.Type.KeyRelease,
                    QEvent.Type.Shortcut,
                    QEvent.Type.ShortcutOverride,
                    QEvent.Type.TouchBegin,
                    QEvent.Type.TouchUpdate,
                    QEvent.Type.TouchEnd,
                )
                if outside_dialog and event_type in blocked_background_events:
                    return True
                if (outside_dialog and watched.isWindow() and
                        event_type in (QEvent.Type.Show, QEvent.Type.WindowActivate)):
                    self._flash_attention()
            return False

        def showEvent(self, event):
            super().showEvent(event)
            app = QApplication.instance()
            if app is not None and not self._application_filter_installed:
                app.installEventFilter(self)
                self._application_filter_installed = True
            self._schedule_keep_in_front()
            if not getattr(self, "_version_check_started", False):
                self._version_check_started = True
                QTimer.singleShot(0, start_version_check)

        def done(self, result):
            self._attention_flash_serial += 1
            self.setProperty("attentionFlash", False)
            app = QApplication.instance()
            if app is not None and self._application_filter_installed:
                app.removeEventFilter(self)
                self._application_filter_installed = False
            super().done(result)

    # WebEngine 在隱藏狀態完成載入；顯示時才啟用應用程式內模態與最上層保護。
    # 不使用 WindowStaysOnTopHint，避免公告壓在其他應用程式之上。
    dialog = UpdateNotesDialog(parent)
    dialog.setWindowTitle("更新內容")
    dialog.resize(760, 580)
    layout = QVBoxLayout(dialog)
    # Only user-clicked links open in the OS browser. The announcement itself,
    # Markdown fetch, scripts and other page resources remain inside WebEngine.
    # Also handle target="_blank" / window.open without creating empty Qt windows.
    class AnnouncementPage(QWebEnginePage):
        def _open_external(self, target):
            if target.scheme().lower() in ("http", "https") and target.host():
                QDesktopServices.openUrl(target)

        def acceptNavigationRequest(self, target, nav_type, is_main_frame):
            if nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
                # In-document anchors should still scroll inside the release notes.
                current = self.url()
                same_document = (
                    target.hasFragment()
                    and target.adjusted(QUrl.UrlFormattingOption.RemoveFragment)
                    == current.adjusted(QUrl.UrlFormattingOption.RemoveFragment)
                )
                if not same_document:
                    self._open_external(target)
                    return False
            return super().acceptNavigationRequest(target, nav_type, is_main_frame)

        def createWindow(self, window_type):
            # WebEngine requests a new page for target=_blank links.
            popup = QWebEnginePage(self.profile(), self)
            handled = {"done": False}

            def redirect(target):
                if handled["done"] or target.isEmpty():
                    return
                handled["done"] = True
                self._open_external(target)
                QTimer.singleShot(0, popup.deleteLater)

            popup.urlChanged.connect(redirect)
            return popup

    browser = QWebEngineView(dialog)
    browser.setPage(AnnouncementPage(browser))
    layout.addWidget(browser)
    bottom = QHBoxLayout()
    update_notice = UpdateNotesVersionLabel(dialog)
    update_notice.setObjectName("updateNotesVersionNotice")
    update_notice.setWordWrap(True)
    update_notice.setStyleSheet(
        "QLabel#updateNotesVersionNotice { color: palette(highlight); "
        "font-weight: 600; padding: 3px 4px; }"
    )
    update_notice.hide()
    bottom.addWidget(update_notice, 1)
    bottom.addStretch()
    acknowledge = QPushButton("我知道了！", dialog)
    acknowledge.clicked.connect(dialog.accept)
    bottom.addWidget(acknowledge)
    layout.addLayout(bottom)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

    # 公告已成功載入、且視窗實際顯示後，才在背景分別檢查主程式與資料版本。
    # 兩項互不影響；都沒有新版本或查詢失敗時，底部提示維持隱藏。
    def start_version_check():
        if not dialog.isVisible():
            return
        # QApplication 作為執行緒 parent，公告提前關閉亦不會銷毀執行中的 QThread。
        owner = dialog._notes_owner
        include_kro = bool(
            owner is not None
            and hasattr(owner, "should_load_kro_equipment_data")
            and owner.should_load_kro_equipment_data()
        )
        version_worker = UpdateNotesVersionWorker(
            os.path.join(os.getcwd(), "data"),
            build_data_update_items(
                include_kro,
                owner.get_update_mode() if owner is not None
                and hasattr(owner, "get_update_mode") else "online_only",
            ),
            QApplication.instance(),
        )
        version_worker.newer_version.connect(update_notice.show_notice)
        version_worker.finished.connect(version_worker.deleteLater)
        dialog._version_worker = version_worker
        version_worker.start()

    state = {"finished": False}
    load_timeout = QTimer(dialog)
    load_timeout.setSingleShot(True)

    def finish(ok=False):
        if state["finished"]:
            return
        state["finished"] = True
        load_timeout.stop()
        try:
            browser.loadFinished.disconnect(finish)
        except (RuntimeError, TypeError):
            pass
        if ok:
            on_finished(dialog)
        else:
            # Cancel loading before deleting WebEngine objects.
            browser.stop()
            dialog.close()
            on_finished(None)

    dialog._browser = browser
    browser.loadFinished.connect(finish)
    load_timeout.timeout.connect(lambda: finish(False))
    load_timeout.start(9000)
    browser.load(QUrl(url))
    return dialog


class _NextUIWindowVisibilityTrace(QObject):
    """Log real main-window show/hide transitions without changing their behavior."""

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.WindowStateChange):
            name = {QEvent.Type.Show: "SHOW", QEvent.Type.Hide: "HIDE",
                    QEvent.Type.WindowStateChange: "WINDOW_STATE"}.get(kind)
            print(f"[NextUI window trace] main {name}; visible={watched.isVisible()} "
                  f"state={int(watched.windowState().value)}")
        return False


class StartupWelcomeController(QObject):
    """Preload the welcome page while application data is loading."""

    def __init__(self, url, parent=None):
        super().__init__(parent)
        self.url = url.strip()
        self.worker = None
        self.pending = None
        self.dialog = None
        self.visible_dialog = None
        self.window = None
        self.started = False
        self.presented = False
        self.stopped = False

    @Slot()
    def start(self):
        if self.started or not self.url or self.stopped:
            return
        self.started = True
        self.worker = UpdateNotesPageCheckWorker(self.url, self)
        self.worker.page_ready.connect(self._page_ready)
        self.worker.finished.connect(self._check_finished)
        self.worker.start()

    @Slot(str)
    def _page_ready(self, url):
        if not self.stopped:
            self.pending = prepare_update_notes_dialog(None, url, self._loaded)
            if self.window is not None:
                self.window._startup_pending_notes_dialog = self.pending

    @Slot()
    def _check_finished(self):
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def _loaded(self, dialog):
        self.pending = None
        if self.stopped:
            if dialog is not None:
                dialog.close()
            return
        self.dialog = dialog
        self._present()

    @Slot(object)
    def attach_window(self, window):
        self.window = window
        window._startup_pending_notes_dialog = self.pending
        self._present()

    def _present(self):
        if (self.stopped or self.presented or self.dialog is None
                or self.window is None or not self.window.isVisible()):
            return
        dialog, window = self.dialog, self.window
        self.dialog = None
        self.visible_dialog = dialog
        dialog.destroyed.connect(lambda: setattr(self, "visible_dialog", None))
        self.presented = True
        window._startup_pending_notes_dialog = None
        dialog._notes_owner = window
        window.winId()
        dialog.winId()
        if dialog.windowHandle() is not None and window.windowHandle() is not None:
            dialog.windowHandle().setTransientParent(window.windowHandle())
        window._present_update_notes_when_ready(dialog, lambda ready: ready.show())

    @Slot()
    def shutdown(self):
        self.stopped = True
        if self.worker is not None:
            self.worker.requestInterruption()
            self.worker.wait()
        for dialog in (self.pending, self.dialog, self.visible_dialog):
            if dialog is not None:
                dialog.close()
        self.pending = self.dialog = None


class DesktopStartupController(QObject):
    """Own startup threads and perform every widget operation on the GUI thread."""
    window_ready = Signal(object)
    window_shown = Signal(object)

    def __init__(self, loading, config, *, worker_factory=InitWorker,
                 window_factory=ItemSearchApp):
        super().__init__(loading)
        self.loading = loading
        self.config = dict(config)
        if "--complete-data-update" in sys.argv:
            self.config["update_mode"] = "online_only"
        self.worker_factory = worker_factory
        self.window_factory = window_factory
        self.worker = None
        self.window = None
        self._data = None
        self._error = None
        self._cancelled = False
        self._handoff_timer = QTimer(self)
        self._handoff_timer.setSingleShot(True)
        self._handoff_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._handoff_timer.timeout.connect(self._finish_handoff)
        add_download_source_selector(loading)
        show_download_source = self.config.get("update_mode", "online_only") != "local_only"
        loading.download_source_label.setVisible(show_download_source)
        loading.download_source_combo.setVisible(show_download_source)
        loading.download_source_combo.currentIndexChanged.connect(self._select_download_source)
        self.download_rows = {}
        self.download_status = {}
        self._download_collapsed_size = None
        self.download_table = QTableWidget(0, 3, loading)
        self.download_table.setHorizontalHeaderLabels(["檔案", "進度", "狀態"])
        self.download_table.verticalHeader().hide()
        self.download_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        header = self.download_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.resizeSection(1, 120)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.download_table.setFixedHeight(210)
        loading.layout().addWidget(self.download_table)
        self.download_table.hide()
        self.failure_actions = QWidget(loading)
        actions = QHBoxLayout(self.failure_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        self.copy_error_button = QPushButton("複製全部紀錄", self.failure_actions)
        self.retry_button = QPushButton("重試載入", self.failure_actions)
        self.close_button = QPushButton("關閉程式", self.failure_actions)
        actions.addWidget(self.copy_error_button)
        actions.addStretch()
        actions.addWidget(self.retry_button)
        actions.addWidget(self.close_button)
        self.copy_error_button.clicked.connect(
            lambda: QApplication.clipboard().setText(loading.text.toPlainText()))
        self.retry_button.clicked.connect(self.start)
        self.close_button.clicked.connect(loading.close)
        loading.layout().addWidget(self.failure_actions)
        self.failure_actions.hide()
        loading.installEventFilter(self)

    @Slot(str, object, object, str)
    def _file_progress(self, filename, downloaded, total, status):
        self.download_status[filename] = status
        if filename not in self.download_rows:
            row = self.download_table.rowCount()
            self.download_table.insertRow(row)
            self.download_table.setItem(row, 0, DownloadFileItem(filename, len(self.download_rows)))
            self.download_table.item(row, 0).setToolTip(filename)
            bar = QProgressBar()
            bar.setRange(0, 100)
            self.download_table.setCellWidget(row, 1, bar)
            self.download_table.setItem(row, 2, QTableWidgetItem())
            self.download_rows[filename] = row
        row = self.download_rows[filename]
        bar = self.download_table.cellWidget(row, 1)
        terminal = status == "完成" or status == "已取消" or status.startswith("失敗")
        if status == "完成":
            bar.setRange(0, 100)
            bar.setValue(100)
        elif total > 0:
            bar.setRange(0, 100)
            bar.setValue(min(99, int(downloaded * 100 / total)))
        elif not terminal and (status.startswith("連線中") or status.startswith("下載中") or status == "驗證中"):
            bar.setRange(0, 0)
        else:
            bar.setRange(0, 100)
            bar.setValue(0)
        details = status
        if downloaded:
            details += f"｜{downloaded / 1024:,.1f} KB"
            if total:
                details += f" / {total / 1024:,.1f} KB"
        item = self.download_table.item(row, 2)
        item.setText(details)
        item.setToolTip(details)
        file_item = self.download_table.item(row, 0)
        priority = (3 if status == "完成" else 2 if terminal
                    else 1 if status == "等待下載" else 0)
        sort_key = (priority, file_item.order)
        if file_item.sort_key != sort_key:
            file_item.sort_key = sort_key
            self.download_table.sortItems(0, Qt.AscendingOrder)
            self.download_rows = {self.download_table.item(index, 0).text(): index
                                  for index in range(self.download_table.rowCount())}
        if self.download_table.isHidden():
            self._download_collapsed_size = self.loading.size()
            self.download_table.show()
            self.loading.resize(self._download_collapsed_size.width(),
                                self._download_collapsed_size.height() + self.download_table.height()
                                + self.loading.layout().spacing())

    def _collapse_download_progress(self):
        self.download_table.hide()
        if self._download_collapsed_size is not None:
            self.loading.layout().activate()
            self.loading.resize(self._download_collapsed_size)
            self._download_collapsed_size = None

    @Slot(bool)
    def _set_downloading(self, active):
        self.loading.download_source_combo.setEnabled(active)
        if not active and self.download_status and all(
                status == "完成" for status in self.download_status.values()):
            self._collapse_download_progress()

    @Slot(int)
    def _select_download_source(self, index):
        if self.worker is not None:
            self.worker.download_source.select(self.loading.download_source_combo.itemData(index))
            self.loading.append_text(
                f"下載來源已選擇：{self.loading.download_source_combo.itemText(index)}"
            )

    @Slot()
    def start(self):
        if self.worker is not None or self.window is not None:
            return
        self._data = None
        self._error = None
        self._cancelled = False
        self.failure_actions.hide()
        self.download_rows.clear()
        self.download_status.clear()
        self.download_table.setRowCount(0)
        self._collapse_download_progress()
        self.loading.download_source_combo.setEnabled(False)
        self.loading.update_progress("正在檢查並載入必要資料...")
        self.loading.append_text("正在檢查並載入必要資料...")
        self.worker = self.worker_factory(config=self.config)
        self.worker.download_source.select(self.loading.download_source_combo.currentData())
        self.worker.setParent(self)
        self.worker.downloading_signal.connect(self._set_downloading)
        self.worker.file_progress_signal.connect(self._file_progress)
        self.worker.log_signal.connect(self.loading.append_text)
        self.worker.progress_signal.connect(self.loading.update_progress)
        self.worker.done_signal.connect(self._store_data)
        self.worker.error_signal.connect(self._store_error)
        self.worker.finished.connect(self._worker_finished)
        self.worker.start()

    @Slot(object)
    def _store_data(self, data):
        self._data = data

    @Slot(str)
    def _store_error(self, error):
        self._error = error

    @Slot()
    def _worker_finished(self):
        # Wait for finished before allowing retry/exit or deleting the QThread.
        self.worker.deleteLater()
        self.worker = None
        self.loading.download_source_combo.setEnabled(False)
        if self._cancelled:
            QApplication.instance().quit()
            return
        if self._error or self._data is None:
            self._fail(self._error or "初始化未傳回完整資料。")
            return
        self.loading.replay_button.setEnabled(False)
        try:
            if self.loading.replay_button.isChecked():
                self._open_replay_viewer()
            else:
                self._build_window(self._data)
        except Exception as exc:
            self._fail(str(exc))
        finally:
            self._data = None

    def _open_replay_viewer(self):
        # Import only after InitWorker has finished updating the skill and item files.
        self.loading.update_progress("資料載入完成，正在開啟重播檔傷害表…")
        self.loading.repaint()
        from RRF_compile_damage_view_raw_v4 import MainUI
        viewer = MainUI()
        viewer.show()
        self.window = viewer
        # window_shown is reserved for the editor's welcome dialog.
        self._finish_handoff()

    def _build_window(self, data):
        self.loading.update_progress("正在建立主程式介面...")
        self.loading.repaint()
        DataRegistry.publish(data.registry)
        publish_skill_table(data.skill_frame)
        self.window = self.window_factory()
        window = self.window
        window._visibility_trace = _NextUIWindowVisibilityTrace(window)
        window.installEventFilter(window._visibility_trace)
        DataRegistry.window = window
        window.parsed_items = data.parsed_items
        window.equipment_data = data.equipment_data
        window.lua_text = data.lua_text
        window._item_search_index = data.search_index
        window._item_search_index_signature = window._item_search_source_signature_value()
        window._last_item_search_text = None
        window.update_function_autocomplete_maps()
        window.update_combobox(initial=True)

        self.loading.update_progress("正在還原工作階段並完成首次計算...")
        self.loading.repaint()
        window._startup_initializing = True
        initial_calculation_ok = False
        try:
            restored_configuration = bool(window._restore_workspace_session())
            window._calc_timer.stop()
            try:
                initial_calculation_ok = bool(window._perform_total_effect_update())
            except Exception as exc:
                if not restored_configuration:
                    raise
                # The inputs were restored successfully. Keep the editor open
                # with its error card so this configuration can be fixed/saved.
                self.loading.append_text(f"工作階段已完整還原；目前配置計算失敗：{exc}")
            if not initial_calculation_ok and not restored_configuration:
                raise RuntimeError("首次計算未完成，請檢查角色與技能資料。")
        finally:
            window._startup_initializing = False
        window._workspace_startup_ready = True
        if initial_calculation_ok:
            window._track_workspace_history()
        window.resize(1650, 900)
        window._restore_workspace_sizes()
        # Keep one visible top-level window throughout the handoff.
        window.show()
        self.loading.update_progress("載入完成")
        self.loading.append_text("載入完成")
        self._handoff_timer.start(1000)
        self.window_shown.emit(window)

    @Slot()
    def _finish_handoff(self):
        self._collapse_download_progress()
        self.loading.hide()
        self.loading.removeEventFilter(self)
        if self.window is not None and self.window.isVisible():
            self.window_ready.emit(self.window)

    def _fail(self, error):
        self._handoff_timer.stop()
        self.loading.replay_button.setEnabled(True)
        self._error = str(error)
        if self.window is not None:
            self.window._workspace_startup_ready = False
            self.window._calc_timer.stop()
            self.window.hide()
            self.window.deleteLater()
            self.window = None
        DataRegistry.window = None
        self.loading.update_progress("啟動失敗")
        self.loading.append_text(f"啟動失敗：{error}")
        self.loading.append_text("可選取並複製錯誤文字，或按「複製全部紀錄」；檢查完成後再重試或關閉程式。")
        self.failure_actions.show()
        self.loading.download_source_combo.setEnabled(
            self.config.get("update_mode", "online_only") != "local_only")
        self.loading.show()
        self.loading.text.setFocus()

    def eventFilter(self, watched, event):
        if watched is self.loading and event.type() == QEvent.Type.Close and self.worker:
            self._cancelled = True
            self.worker.requestInterruption()
            self.loading.update_progress("正在取消載入，請稍候...")
            event.ignore()
            return True
        if watched is self.loading and event.type() == QEvent.Type.Close:
            self._collapse_download_progress()
        return super().eventFilter(watched, event)


if __name__ == "__main__":
    # Windows frozen executable + multiprocessing(spawn) 必須先攔截 worker 啟動。
    # 否則 PyInstaller/Nuitka 打包後建立 child process 時，可能重新進入完整主程式 UI。
    mp.freeze_support()

    # 必須在建立 QApplication 前設定縮放倍率
    _set_windows_app_id()
    startup_ui_scale = get_startup_ui_scale_factor(sys.argv)
    os.environ["QT_SCALE_FACTOR"] = format_ui_scale_factor(startup_ui_scale)

    app = QApplication.instance() or QApplication(sys.argv)
    _apply_application_icon(app)
    # Never change QComboBox or spinbox values by accidentally scrolling over them.
    # Keep one strong reference for the life of the app; popup lists remain scrollable.
    _wheel_value_guard = PreventWheelValueChanges(app)
    app.installEventFilter(_wheel_value_guard)

    # QApplication 建立後、任何視窗建立前套用程式自己的字體大小與主題。
    # 如此可忽略 Windows「文字大小」的額外放大，同時保留 Windows DPI 與 UI 縮放。
    startup_cfg = load_config_data()
    apply_fixed_app_font(
        app,
        startup_cfg.get("ui_font_point_size", DEFAULT_APP_FONT_POINT_SIZE),
    )
    apply_ui_appearance(app, startup_cfg.get("ui_theme", UI_THEME_AUTO),
                        startup_cfg.get("ui_skin", UI_SKIN_FLUENT))

    if len(sys.argv) > 1 and sys.argv[1] == "rrf":
        from RRF_compile_damage_view_raw_v4 import MainUI
        window = MainUI()
        window.show()
        sys.exit(app.exec())


    # 保留參考，避免被 Python 回收。使用最早顯示的同一個進度視窗，
    # 避免模組匯入後再產生第二個視窗造成閃爍。
    loading = _EARLY_STARTUP_WINDOW if _EARLY_STARTUP_WINDOW is not None else LoadingDialog()
    loading.setWindowTitle(tr("window.loading"))

    loading.show()
    loading.raise_()
    loading.activateWindow()
    loading.repaint()

    # 強制 Qt 先處理視窗顯示事件
    app.processEvents()

    # Start HTTP and hidden WebEngine loading alongside the data worker.
    welcome_controller = StartupWelcomeController(UPDATE_NOTES_HTML_URL, app)
    app.aboutToQuit.connect(welcome_controller.shutdown)
    startup_controller = DesktopStartupController(loading, startup_cfg)
    startup_controller.window_shown.connect(welcome_controller.attach_window)
    QTimer.singleShot(0, startup_controller.start)
    QTimer.singleShot(0, welcome_controller.start)

    sys.exit(app.exec())


# 技能計算BUG觀察紀錄
# 毀滅彗星5等
# 技能%等級是否-1%
# 250 -0
# 251 -1
# 252 -0
# 253 -1
# 254 -0 
# 255 -1
# 256 
# 257 -1
# 258 
# 259 
# 260 -0
