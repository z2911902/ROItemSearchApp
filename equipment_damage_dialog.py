"""Separate Qt workflow for equipment damage scores."""
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path
from threading import Event

from PySide6.QtCore import QAbstractTableModel, QElapsedTimer, QModelIndex, QSignalBlocker, QThread, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QHBoxLayout, QHeaderView,
    QFormLayout,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QSpinBox, QSplitter,
    QTabWidget, QTableView, QTableWidget, QTableWidgetItem, QTableWidgetSelectionRange, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from equipment_damage_background import run_background
from equipment_damage_profiles import ProfileCache
from equipment_damage_score import DamageTarget, PartScore, SearchLimits, damage_groups, process_limit, worker_limit
from equipment_damage_rules import AMMO, COSTUME_HOLES, LEFT, RIGHT, Gear, Scope, is_shadow, no_levels


class SearchWorker(QThread):
    progress = Signal(int, str)
    forecast = Signal(object, object)
    worker_update = Signal(int, bool)
    comparison = Signal(object)

    def __init__(self, runtime, options, parent):
        super().__init__(parent)
        self.runtime, self.options = runtime, options
        self.search = None
        self.stop = Event()
        self.error = ""

    def cancel(self):
        self.stop.set()

    def run(self):
        try:
            self.search = run_background(self.runtime, self.options, self.stop.is_set,
                                         self.progress.emit, self.comparison.emit, self.forecast.emit,
                                         self.worker_update.emit)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class RefineInput(QSpinBox):
    def wheelEvent(self, event):
        event.ignore()


class GradeInput(QComboBox):
    def wheelEvent(self, event):
        event.ignore()


class DamageInput(QDoubleSpinBox):
    def __init__(self, enabled, value):
        super().__init__()
        self.setDecimals(0)
        self.setRange(0, 999_999_999_999_999)
        self.setGroupSeparatorShown(True)
        self.setSingleStep(1_000_000)
        self.setValue(value)
        self.setEnabled(enabled.isChecked())
        enabled.toggled.connect(self.setEnabled)

    def wheelEvent(self, event):
        event.ignore()


class ReductionInput(QDoubleSpinBox):
    def __init__(self, checkbox, *, maximum=100, minimum_required=False):
        super().__init__()
        self.setDecimals(2)
        self.setRange(0, maximum)
        self.setValue(maximum)
        self.setSuffix("%")
        self.setToolTip(checkbox.toolTip() if minimum_required else
                        "輸入希望減少的百分比。例如 85 表示趨近 −85%，超過目標不再加分。")
        self.setEnabled(checkbox.isChecked())
        checkbox.toggled.connect(self.setEnabled)

    def wheelEvent(self, event):
        event.ignore()


def level_inputs(shadow):
    refine = RefineInput()
    refine.setRange(0, 10 if shadow else 20)
    refine.setPrefix("+")
    if shadow:
        return refine, None
    grade = GradeInput()
    grade.addItems(["N", "D", "C", "B", "A"])
    return refine, grade


def table(headers):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.setEditTriggers(QAbstractItemView.NoEditTriggers)
    widget.setSelectionBehavior(QAbstractItemView.SelectRows)
    widget.setSelectionMode(QAbstractItemView.SingleSelection)
    widget.verticalHeader().hide()
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    widget.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
    return widget


def row(layout, *widgets):
    line = QHBoxLayout()
    for widget in widgets:
        line.addWidget(widget)
    layout.addLayout(line)


def set_gear(host, changes, selections):
    """Update all changed fields before allowing the desktop to recalculate."""
    with ExitStack() as signals:
        for part, gear in changes.items():
            ui = host.refine_inputs_ui[part]
            grade = ui["grade"].findText(gear.grade)
            if grade < 0:
                raise ValueError(f"{part} 沒有階級 {gear.grade}")
            for widget in (ui["equip"], *ui["cards"], ui["note"], ui["refine"], ui["grade"]):
                signals.enter_context(QSignalBlocker(widget))
            ui["equip"].setText(gear.name)
            for edit, card in zip(ui["cards"], gear.cards):
                edit.setText(card)
            ui["note"].setPlainText(gear.note)
            ui["note"].setProperty("lapine_random_effect_lines", list(gear.lines))
            ui["refine"].setText(gear.refine)
            ui["grade"].setCurrentIndex(grade)
    for part, gear in changes.items():
        host._update_enchant_button_for_part(part, gear.name)
        host._update_lapine_upgrade_button_for_part(part, gear.name)
        host._refresh_lapine_note_display(part)
    host.clear_global_state()
    host._restore_project_triggers(selections)
    host._calc_timer.stop()
    host._last_calc_state = None
    if not host._perform_total_effect_update():
        raise ValueError("主畫面無法重新計算")


def number(value):
    return f"{value:,.6f}".rstrip("0").rstrip(".")


def part_score_text(score):
    return (f"本體 {number(score.body)} ＋ 卡片 {number(score.cards)} ＋ 附魔 {number(score.enchants)}"
            f" ＋ 詞條 {number(score.notes)} ＝ {number(score.total)} 分")


def balance_text(plan):
    if len(plan.selected_scores) < 2:
        return "—"
    return f"{plan.mean_score:,.2f} ／ {plan.score_spread:,.2f}"


def enchant_text(choice):
    return " ／ ".join(f"第 {j + 1} 洞 {name}" for j, name in choice)


def put(table_widget, index, *cells):
    for column, text in enumerate(cells):
        item = QTableWidgetItem(str(text))
        item.setToolTip(str(text))
        table_widget.setItem(index, column, item)


def damage_range(plan):
    return damage_bounds(plan.damage_min, plan.damage_max)


def damage_bounds(low, high):
    if high is None:
        return "未試算"
    if low == high:
        return f"{high:,}"
    return f"{low:,}～{high:,}"


def trigger_gain(plan):
    if not plan.steady_max or plan.damage_max is None:
        return "—"
    return f"{(plan.damage_max - plan.steady_max) / plan.steady_max:+.2%}"


def damage_change(value, base):
    if value is None or base is None:
        return "—"
    diff = value - base
    amount = f"{diff:+,}" if diff else "0"
    if not base:
        return f"{amount}（基準為 0）"
    percent = f"{diff / base:+.2%}" if diff else "0.00%"
    return f"{amount}（{percent}）"


def gear_text(gear, part):
    cards = "、".join(f"第{i}洞 {name}" for i, name in enumerate(gear.cards, 1) if name)
    if not gear.name:
        return cards or "空"
    prefix = "" if no_levels(part) else f"+{gear.refine or 0} {gear.grade} "
    return prefix + gear.name + (f"　{cards}" if cards else "")


def replacement_text(part, before, after):
    """Describe only the changed fields, keeping the original socket numbers."""
    lines = []
    if before.name != after.name:
        lines.append(f"{before.name or '空'} → {after.name or '空'}")
    if not no_levels(part) and after.name:
        if before.refine != after.refine:
            lines.append(f"精煉 +{before.refine or 0} → +{after.refine or 0}")
        if before.grade != after.grade:
            lines.append(f"階級 {before.grade or 'N'} → {after.grade or 'N'}")
    for i, (old, new) in enumerate(zip(before.cards, after.cards), 1):
        if old != new:
            lines.append(f"第 {i} 洞　{old or '空'} → {new or '空'}")
    if before.note != after.note:
        lines.append(f"詞條　{before.note or '空'} → {after.note or '空'}")
    return "\n".join(lines)


class LiveComparisonView(QWidget):
    """Display snapshots only. The host's equipment is untouched until Apply."""
    def __init__(self, parts):
        super().__init__()
        self.parts = tuple(parts)
        self.only_changes = False
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        layout.addLayout(top)
        self.stage = self.label(top, "即時比對")
        self.totals = self.label(top, "")
        self.totals.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        top.setStretch(0, 3)
        top.setStretch(1, 2)

        body = QSplitter(Qt.Horizontal)
        layout.addWidget(body, 1)
        self.outfit = table(["部位", "裝備、卡片與附魔"])
        self.outfit.setRowCount(len(self.parts))
        self.outfit.setSelectionMode(QAbstractItemView.NoSelection)
        self.outfit.setAlternatingRowColors(True)
        self.outfit.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.outfit.verticalHeader().setMinimumSectionSize(self.outfit.fontMetrics().height() + 7)
        self.outfit.setWordWrap(False)
        self.cells = {}
        for j, part in enumerate(self.parts):
            put(self.outfit, j, part, "")
            self.cells[part] = self.outfit.item(j, 1)
        body.addWidget(self.outfit)
        panel = QWidget()
        side = QVBoxLayout(panel)
        side.setContentsMargins(0, 0, 0, 0)
        body.addWidget(panel)
        body.setSizes([650, 420])
        body.setChildrenCollapsible(False)

        self.summary = table(["整身傷害", "試算結果"])
        self.summary.setAlternatingRowColors(True)
        self.summary.setSelectionMode(QAbstractItemView.NoSelection)
        fields = ("單次總傷害", "搜尋前傷害", "上限較搜尋前", "上限較上一步", "增傷分數與套裝")
        self.summary.setRowCount(len(fields))
        for j, title in enumerate(fields):
            put(self.summary, j, title, "—")
            self.summary.item(j, 1).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.damage, self.base, self.delta, self.step, self.score = (
            self.summary.item(j, 1) for j in range(len(fields)))
        self.summary.verticalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.summary.horizontalHeader().geometriesChanged.connect(self.fit_summary)
        self.fit_summary()
        side.addWidget(self.summary)
        self.info = self.label(side, "")
        side.addWidget(QLabel("最近換裝"))
        self.history = table(["部位與裝備", "較上一步"])
        self.history.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.history.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.history.setSelectionMode(QAbstractItemView.NoSelection)
        self.history.setAlternatingRowColors(True)
        self.history.setWordWrap(False)
        side.addWidget(self.history, 1)
        self.activity = self.label(layout, "開始配裝後，這裡會顯示正在篩選的裝備。")
        self.reset({}, 1)

    def fit_summary(self):
        table = self.summary
        height = max(table.verticalHeader().defaultSectionSize(), table.fontMetrics().height() + 8)
        table.setFixedHeight(table.horizontalHeader().sizeHint().height()
                             + table.rowCount() * height + 2 * table.frameWidth())

    @staticmethod
    def label(layout, text):
        label = QLabel(text)
        label.setTextFormat(Qt.PlainText)
        label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(label)
        return label

    def reset(self, original, workers, unit="執行緒", penetration_goals=()):
        self.original = original
        self.penetration_goals = penetration_goals
        self.unit = unit
        self.current = (original, (), {})
        self.workers = workers
        self.width_limit = 1
        self.compared = self.verified = 0
        self.shown = {}
        self.history.setRowCount(0)
        self.stage.setText("搜尋前配置" if original else "即時比對")
        self.totals.setText(f"{self.unit} 1 / {workers}" if original else "")
        for label in (self.damage, self.delta, self.base, self.step, self.score, self.info):
            label.setText("—")
            label.setToolTip("")
        if original:
            self.activity.setText("正在試算搜尋前整身傷害…")
            self.display_gear(original, (), {})
            self.outfit.scrollToTop()

    def filter_changes(self, enabled):
        self.only_changes = enabled
        self.shown.clear()
        self.display_gear(*self.current)

    def display_gear(self, outfit, changed, notes):
        self.current = outfit, changed, notes
        visible = []
        for j, part in enumerate(self.parts):
            hidden = self.only_changes and outfit.get(part) == self.original.get(part)
            if self.outfit.isRowHidden(j) != hidden:
                self.outfit.setRowHidden(j, hidden)
                self.shown.pop(part, None)
            if hidden or not outfit:
                continue
            visible.append(part)
            gear = outfit[part]
            active = part in changed
            detail = notes.get(part, "").replace("\n", "　") or ("含手動詞條" if gear.note.strip() else "")
            if self.shown.get(part) == (gear, active, detail):
                continue
            self.shown[part] = gear, active, detail
            level = "" if not gear.name or no_levels(part) else f"+{gear.refine or 0} {gear.grade} "
            title = level + (gear.name or ("服飾石" if any(gear.cards) else "—"))
            cards = " ／ ".join(name for name in gear.cards if name)
            cell = self.cells[part]
            if self.only_changes:
                cell.setText(replacement_text(part, self.original[part], gear))
                cell.setToolTip(cell.text())
            else:
                cell.setText("\n".join(filter(None, (title, cards, detail))))
                cell.setToolTip(gear_text(gear, part) + ("\n" + detail if detail else ""))
            self.outfit.setRangeSelected(QTableWidgetSelectionRange(j, 0, j, 1), active)
            self.outfit.resizeRowToContents(j)
        header = "替換前 → 替換後" if visible else "尚無替換部位"
        self.outfit.horizontalHeaderItem(1).setText(header if self.only_changes else "裝備、卡片與附魔")
        if changed:
            first = next((p for p in changed if p in visible), None)
            if first:
                self.outfit.scrollToItem(self.outfit.item(self.parts.index(first), 0))

    def update_workers(self, width):
        self.width_limit = width
        self.totals.setText(f"{self.unit} {width} / {self.workers}　已比較 {self.compared:,} 組　驗算 {self.verified:,} 組")

    def update_comparison(self, snapshot):
        plan, base, previous = snapshot.plan, snapshot.baseline, snapshot.previous
        outfit = {**self.original, **plan.changes}
        self.display_gear(outfit, snapshot.changed, dict(plan.notes))
        prefix = "試穿中" if snapshot.trial else "已驗算"
        if snapshot.pending_parts and snapshot.stage not in ("搜尋前配置", "搜尋完成"):
            pending = snapshot.pending_parts
            prefix = "待替換　" + "、".join(pending[:3])
            if len(pending) > 3:
                prefix += f"等 {len(pending)} 個部位"
        self.stage.setText(f"{prefix}　{snapshot.stage}")
        self.compared, self.verified = snapshot.count, snapshot.verified
        self.update_workers(self.width_limit)
        self.damage.setText(damage_range(plan))
        self.base.setText(damage_range(base))
        self.delta.setText(damage_change(plan.damage_max, base.damage_max))
        self.step.setText(damage_change(plan.damage_max, previous.damage_max))
        self.score.setText(f"增傷 {number(plan.score)} 分　生效套裝 {len(plan.combos)} 組")
        if len(plan.selected_scores) >= 2:
            self.score.setText(self.score.text() + f"　標準差 {plan.score_spread:.2f}")
        self.score.setToolTip("\n".join([f"【{part}】{part_score_text(score)}" for part, score in plan.part_scores]
                                       + [f"套裝加成 {number(plan.combo_score)} 分"]))
        info = plan.damage_error or base.damage_error or (
            "尚未達成所有必要條件" if not plan.eligible else "試算不會更動主畫面裝備")
        if self.penetration_goals:
            values = "　".join(f"{title} {number(plan.penetration[j])}% / {number(minimum)}%"
                              for j, title, minimum in self.penetration_goals)
            info = values + "　" + ("達標" if plan.eligible else "未達標") + (
                f"　{info}" if plan.damage_error or base.damage_error else "")
        self.info.setText(info)
        for label in (self.stage, self.totals, self.info, self.damage, self.base, self.delta, self.step):
            label.setToolTip(label.text())
        if snapshot.changed and not snapshot.trial:
            self.history.insertRow(0)
            change = damage_change(plan.damage_max, previous.damage_max)
            first = snapshot.changed[0]
            summary = "、".join(snapshot.changed)
            if len(snapshot.changed) == 1:
                gear = outfit[first]
                before = previous.changes.get(first, self.original[first])
                name = gear.name if gear.name != before.name else " ／ ".join(
                    after or "移除" for old, after in zip(before.cards, gear.cards) if old != after)
                summary += "\n" + (name or gear_text(gear, first))
            put(self.history, 0, summary, change)
            self.history.setRowHeight(0, self.history.fontMetrics().height() * 2 + 12)
            self.history.item(0, 0).setToolTip("\n".join(
                f"【{p}】{gear_text(outfit[p], p)}" for p in snapshot.changed))
            self.history.scrollToTop()


class SearchStatus(QWidget):
    """Keep progress next to the controls across all tabs."""
    STATES = {
        "idle": ("尚未搜尋", "#566270", "增傷配裝"),
        "running": ("搜尋中", "#1463AD", "配裝搜尋中"),
        "stopping": ("取消中", "#945400", "配裝取消中"),
        "done": ("搜尋完成", "#16704A", "配裝已完成"),
        "cancelled": ("已取消", "#566270", "配裝已取消"),
        "failed": ("搜尋失敗", "#B32935", "配裝失敗"),
    }

    def __init__(self, parent):
        super().__init__(parent)
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        self.badge = QLabel()
        self.badge.setAlignment(Qt.AlignCenter)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedSize(120, 10)
        self.step = QLabel()
        self.step.setTextFormat(Qt.PlainText)
        self.step.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.counts = QLabel()
        self.duration = QLabel()
        self.counts.setToolTip("預估總數包含各輪初篩的比對次數，會依套裝、插槽及提早結束的輪次調整。")
        self.duration.setToolTip("依本次初篩與整身驗算的速度估算，重複搭配可沿用已驗算的結果。")
        self.total = self.deadline = None
        self.running = False
        self.worker_text = ""
        line.addWidget(self.badge)
        line.addWidget(self.bar)
        line.addWidget(self.step, 1)
        line.addWidget(self.counts)
        line.addWidget(self.duration)
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.set_state("idle", "選擇配對部位後，按「開始增傷配裝」。")

    def tick(self):
        elapsed = self.clock.elapsed()
        minutes, seconds = divmod(elapsed // 1000, 60)
        text = f"耗時 {minutes:02d}:{seconds:02d}"
        if self.running:
            if self.deadline is None:
                text += "\n剩餘時間估算中"
            elif self.deadline <= elapsed:
                text += "\n剩餘時間更新中"
            else:
                mins, secs = divmod((self.deadline - elapsed + 999) // 1000, 60)
                text += f"\n預估剩餘 {mins:02d}:{secs:02d}"
        self.duration.setText(text)

    def forecast(self, total, seconds):
        if not self.running:
            return
        self.total = total
        self.deadline = None if seconds is None else self.clock.elapsed() + round(seconds * 1000)
        self.update_counts(self.count)
        self.tick()

    def update_counts(self, count, verified=None):
        self.count = count
        if verified is not None:
            self.verified = verified
        text = f"已比較 {count:,} 組　已驗算 {self.verified:,} 組"
        if self.running:
            text += (f"\n預估共 {self.total:,} 組" if self.total is not None and count <= self.total
                     else "\n總組數估算中")
            text += self.worker_text
        self.counts.setText(text)

    def set_state(self, state, message):
        label, color, button = self.STATES[state]
        self.badge.setText(label)
        self.badge.setStyleSheet(f"background-color: {color}; color: white; font-weight: bold;"
                                 "border-radius: 4px; padding: 5px 14px; min-width: 5em;")
        self.step.setText(message)
        active = state in ("running", "stopping")
        self.running = state == "running"
        self.bar.setRange(0, 0 if active else 1)
        self.bar.setVisible(active)
        if state == "running":
            self.total = self.deadline = None
            self.update_counts(0, 0)
            self.clock.start()
            self.timer.start(500)
        elif not active:
            self.timer.stop()
        if self.clock.isValid():
            self.update_counts(self.count)
            self.tick()
        dialog = self.parentWidget()
        dialog.setWindowTitle("增傷配裝" if state == "idle" else f"{label}｜增傷配裝")
        dialog.host.score_optimizer_button.setText(button)


class CatalogModel(QAbstractTableModel):
    """Keep raw references and format only rows requested by the view."""
    headers = ("類型", "名稱／套裝成員", "ID", "參考總分", "成員合計", "套裝加成", "增傷項目", "穿戴基準", "完整附魔組合")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = ()
        self.search = None
        self.equipped = {}
        self.values = lru_cache(maxsize=64)(self._format_row)

    def replace_rows(self, search, rows):
        self.beginResetModel()
        self.values.cache_clear()
        self.rows = rows
        if search is not self.search:
            self.search = search
            self.equipped.clear()
            if search:
                for part, score in search.baseline.part_scores:
                    self.equipped.setdefault(search.original[part].name, []).append((part, score))
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal and 0 <= section < len(self.headers):
            return self.headers[section]

    def package(self, row):
        if 0 <= row < len(self.rows) and self.rows[row][1] == "裝備":
            return self.search.packages.get(self.rows[row][2])

    def _format_row(self, row):
        score, category, item_id, name, factors = self.rows[row]
        members = bonus = "—"
        package = self.package(row)
        if package:
            _, extra = package.calculate(package.best)
            members, bonus = f"{number(score - extra)} 分", f"{number(extra)} 分"
        elif category == "套裝":
            base, extra = self.search.catalog_breakdown[item_id]
            members, bonus = f"{number(base)} 分", f"{number(extra)} 分"
        condition = "【職業判定】" if item_id in self.search.job_blocks else ""
        worn = self.equipped.get(name, ()) if category == "裝備" else ()
        reference = "、".join(f"{part} {number(value.total)} 分" for part, value in worn)
        return (category, name, str(item_id), f"{number(score)} 分", members, bonus,
                condition + self.parent().factor_text(factors), reference or "—",
                enchant_text(package.best) if package else "—")

    def data(self, index, role=Qt.DisplayRole):
        if role not in (Qt.DisplayRole, Qt.ToolTipRole) or not index.isValid():
            return None
        row, col = index.row(), index.column()
        if not 0 <= row < len(self.rows):
            return None
        values = self.values(row)
        if role == Qt.ToolTipRole:
            if col == 8 and (package := self.package(row)):
                return f"{values[8]}\n共 {package.count:,} 組，雙擊查看各組分數。"
            if col == 7 and values[0] == "裝備" and (worn := self.equipped.get(values[1])):
                return "\n".join(f"【{part}】{part_score_text(score)}" for part, score in worn)
        return values[col]


class DamageScoreDialog(QDialog):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.worker = self.undo_state = self.before = self.search = None
        self.results = []
        self.rank_items = []
        self.closing = False
        self.setWindowTitle("增傷配裝")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.setWindowFlag(Qt.WindowMinimizeButtonHint, True)
        self.resize(1120, 740)
        layout = QVBoxLayout(self)
        self.finished.connect(lambda _: host.score_optimizer_button.setText("增傷配裝"))
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.PlainText)
        layout.addWidget(self.summary)
        hint = QLabel("加總符合技能與目標的常駐增傷及套裝效果，每 1 個百分點計 1 分。"
                      "破防（DEF／MDEF）最多 100%，無視抗性（RES／MRES）最多 50%。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.settings = QWidget()
        config = QVBoxLayout(self.settings)
        self.tabs.addTab(self.settings, "配裝設定")
        self.mode = QComboBox()
        for label, key in (("依主畫面技能", "auto"), ("魔法", "magic"),
                           ("近距離物理", "melee"), ("遠距離物理", "ranged")):
            self.mode.addItem(label, key)
        self.cooldown = QCheckBox("主畫面技能冷卻歸零")
        self.cooldown.setChecked(True)
        self.limit_damage = QCheckBox("限制傷害上限")
        self.limit_damage.setToolTip("只列出傷害上限落在區間內的方案，從區間上限往下排。相同傷害時再比較時間偏好與部位分數平均度。")
        self.damage_center = DamageInput(self.limit_damage, 200_000_000)
        self.damage_tolerance = DamageInput(self.limit_damage, 50_000_000)
        self.range_label = QLabel()
        self.range_label.setEnabled(False)
        self.limit_damage.toggled.connect(self.range_label.setEnabled)
        for field in (self.damage_center, self.damage_tolerance):
            field.valueChanged.connect(self.update_damage_range)
        self.update_damage_range()
        self.fixed_cast = QCheckBox("主畫面技能固定詠唱歸零")
        self.fixed_cast.setToolTip("依技能等級扣除固定詠唱秒數，再套用最強的一項固詠百分比，剩餘須為 0 秒。")
        self.strategy = QComboBox()
        for label, key in (("快速配裝", "fast"), ("智慧配裝", "smart"), ("深度配裝", "deep")):
            self.strategy.addItem(label, key)
        self.strategy.setCurrentIndex(1)
        self.strategy.setToolTip("快速依加法分數初篩。智慧依整身預估傷害，每部位最多選 50 組驗算。"
                                 "深度最多選 100 組，另試兩個部位同時更換，耗時較長。")
        self.trigger_mode = QComboBox()
        for label, key in (("不計觸發", "off"), ("目前觸發", "current"), ("全部觸發", "all")):
            self.trigger_mode.addItem(label, key)
        self.trigger_mode.setCurrentIndex(1)
        self.trigger_mode.setToolTip("目前觸發沿用主畫面已啟用的能力。全部觸發會搜尋換裝後符合條件的能力。"
                                     "套用整組時會同步設定觸發勾選，復原換裝可還原。")
        self.trigger_mode.setToolTip(self.trigger_mode.toolTip() + "全部觸發假設同時生效，不按機率或持續時間加權。")
        self.post_delay = QCheckBox("技能後延遲（共延）減少")
        self.variable_cast = QCheckBox("變動詠唱減少")
        self.post_delay_target = ReductionInput(self.post_delay)
        self.variable_cast_target = ReductionInput(self.variable_cast)
        self.defense = QCheckBox("破防")
        self.resistance = QCheckBox("無視抗性")
        self.defense.setToolTip("加總對目標魔物的種族與階級破防。物理看 DEF，魔法看 MDEF，達到設定值才入榜。")
        self.resistance.setToolTip("加總對目標魔物的無視抗性。物理看 RES，魔法看 MRES，達到設定值才入榜。")
        self.defense_min = ReductionInput(self.defense, minimum_required=True)
        self.resistance_min = ReductionInput(self.resistance, maximum=50, minimum_required=True)
        self.variable_cast.setToolTip("加總通用與主畫面技能的變動詠唱百分比，不計 DEX、INT 或固定秒數。")
        self.extra_cooldown = QCheckBox("指定技能冷卻歸零")
        self.extra_skill = GradeInput()
        self.extra_skill.setEditable(True)
        self.extra_skill.setInsertPolicy(QComboBox.NoInsert)
        self.extra_skill.completer().setFilterMode(Qt.MatchContains)
        self.extra_skill.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.extra_skill.setMinimumContentsLength(20)
        self.extra_skill.lineEdit().setPlaceholderText("輸入技能名稱或 ID 後選取")
        self.extra_level = RefineInput()
        self.extra_level.setPrefix("Lv. ")
        self.extra_level.setRange(1, 1)
        for skill_id, name, level in host.rotation_skill_catalog():
            self.extra_skill.addItem(f"{name} ({skill_id})", (skill_id, level))
        self.extra_skill.setCurrentIndex(-1)
        self.extra_skill.currentIndexChanged.connect(self.update_extra_level)
        for widget in (self.extra_skill, self.extra_level):
            widget.setEnabled(False)
            self.extra_cooldown.toggled.connect(widget.setEnabled)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(6)
        config.addLayout(form)

        def setting(title, *controls):
            label = QLabel(title)
            font = label.font()
            font.setBold(True)
            label.setFont(font)
            line = QHBoxLayout()
            line.setSpacing(8)
            for control in controls:
                if isinstance(control, str):
                    line.addSpacing(10)
                    control = QLabel(control)
                line.addWidget(control)
            line.addStretch()
            form.addRow(label, line)

        self.part_count = QLabel()
        groups = []
        for title, group in (("全身", None), ("只選裝備", "裝備"), ("只選影子", "影子"),
                             ("只選服飾", "服飾"), ("清除部位", "")):
            button = QPushButton(title)
            button.clicked.connect(lambda _, group=group: self.select_group(group))
            groups.append(button)
        self.batch_refine, self.batch_grade = level_inputs(False)
        self.batch_refine.setValue(14)
        self.batch_grade.setCurrentText("A")
        fill = QPushButton("填入勾選部位")
        reset = QPushButton("重設比對數值")
        self.enchants = QCheckBox("搜尋附魔")
        self.enchants.setChecked(True)
        self.restrict_enchants = QCheckBox("只搜尋指定附魔")
        self.enchants.toggled.connect(self.restrict_enchants.setEnabled)
        self.restrict_enchants.setToolTip("只採用可保證取得的附魔與指定升階，不選機率升階。已有的附魔可保留作為升階起點。")
        self.enchants.setToolTip("依裝備附魔表搜尋已勾選的洞位，包含機率附魔與可升階結果。取消勾選可保留原裝上的附魔。")
        self.threads = RefineInput()
        limit = worker_limit()
        self.multicore = QCheckBox("多核心驗算")
        self.multicore.setEnabled(limit > 1)
        self.multicore.setToolTip("程序上限依可用邏輯處理器數量減 2，至少 1 個。記憶體不足時可調低上限。")
        self.parallel_label = QLabel("執行緒上限")
        self.parallel_limits = {False: limit, True: process_limit()}
        self.threads.setRange(1, limit)
        self.threads.setValue(limit)
        self.threads.setToolTip(f"從 1 個執行緒開始，每完成一批驗算增加 1 個，直到設定上限。本機最多 {limit} 個。")
        self.max_threads = QPushButton(f"最大值（{limit}）")
        self.max_threads.clicked.connect(lambda: self.threads.setValue(self.threads.maximum()))
        self.multicore.toggled.connect(self.change_parallel_mode)
        self.multicore.setChecked(True)
        fill.clicked.connect(self.fill_selected_levels)
        reset.clicked.connect(self.refresh_project)
        self.extra_level.setMaximumWidth(85)
        self.extra_skill.setMinimumWidth(245)
        setting("搜尋模式", self.strategy, "增傷類型", self.mode, "觸發能力", self.trigger_mode,
                self.multicore, self.parallel_label, self.threads, self.max_threads)
        setting("技能限制", self.cooldown, self.fixed_cast, self.extra_cooldown, self.extra_skill, self.extra_level)
        setting("傷害區間", self.limit_damage, "目標", self.damage_center, "±", self.damage_tolerance, self.range_label)
        setting("魔物門檻", self.defense, self.defense_min, self.resistance, self.resistance_min,
                QLabel("破防加總種族與階級。勾選項目須達到設定值。"))
        setting("優先趨近", self.post_delay, self.post_delay_target, self.variable_cast, self.variable_cast_target)
        setting("附魔篩選", self.enchants, self.restrict_enchants, QLabel("僅限 100% 可取得的結果，排除機率升階"))
        setting("配對部位", self.part_count, *groups)
        setting("批次設定", QLabel("精煉"), self.batch_refine, "階級", self.batch_grade, fill, reset)
        help_text = QLabel("勾選本體的部位須各自換上不同裝備。只換卡片或附魔時保留本體。更換本體會移除原詞條與專屬附魔。")
        help_text.setWordWrap(True)
        config.addWidget(help_text)
        self.parts = table(["配對部位", "目前裝備", "快速設定", "精煉", "階級", "本體",
                            "第 1 洞", "第 2 洞", "第 3 洞", "第 4 洞"])
        self.parts.setMinimumHeight(180)
        self.parts.setAlternatingRowColors(True)
        self.parts.horizontalHeader().setMinimumSectionSize(52)
        config.addWidget(self.parts, 1)
        self.controls = {}
        self.boxes = {}
        current = str(getattr(host, "current_edit_part", "") or "").split(" - ")[0]
        for part, info in host.refine_parts.items():
            if info.get("type") not in ("裝備", "影子", "服飾") or part not in host.refine_inputs_ui:
                continue
            i = self.parts.rowCount()
            self.parts.insertRow(i)
            box = QCheckBox(part)
            box.setChecked(part == current)
            costume = part in COSTUME_HOLES
            kind = GradeInput()
            attachment = "服飾石" if costume else "卡片／附魔"
            kind.addItems(["本體與" + attachment, "只換" + attachment, "只換本體", "自訂"])
            kind.setCurrentIndex(int(costume))
            if part == AMMO:
                box.setToolTip("弓只搜尋箭矢，槍械只搜尋子彈，其他武器略過此部位。")
                kind.setCurrentIndex(2)
                kind.setEnabled(False)
            refine, grade = (None, None) if no_levels(part, info) else level_inputs(is_shadow(part, info))
            self.controls[part] = box, kind, refine, grade
            for col, widget in enumerate((box, None, kind, refine, grade)):
                if widget is not None:
                    self.parts.setCellWidget(i, col, widget)
                elif col in (3, 4):
                    cell = QTableWidgetItem("—")
                    cell.setTextAlignment(Qt.AlignCenter)
                    self.parts.setItem(i, col, cell)
            fields = [QCheckBox() for _ in range(5)]
            self.boxes[part] = (box, *fields)
            for j, field in enumerate(fields, -1):
                allowed = j == -1 or (part != AMMO and j in COSTUME_HOLES.get(part, range(4)))
                field.setEnabled(allowed)
                field.setChecked(allowed and (j != -1 or not costume))
                if part == "服飾斗篷" and j == 1:
                    field.setToolTip("第 2 洞只接受標示「雙重」的服飾石。")
                holder = QWidget()
                line = QHBoxLayout(holder)
                line.setContentsMargins(0, 0, 0, 0)
                line.addWidget(field, 0, Qt.AlignCenter)
                self.parts.setCellWidget(i, j + 6, holder)
                field.toggled.connect(lambda _, p=part: self.sync_fields(p))
            box.toggled.connect(self.update_part_count)
            kind.currentIndexChanged.connect(lambda idx, p=part: self.set_preset(p, idx))
        self.parts.resizeRowsToContents()
        self.parts.verticalHeader().setMinimumSectionSize(32)
        if not any(c[0].isChecked() for c in self.controls.values()):
            self.select_all(True)
        self.update_part_count()

        result_page = QWidget()
        results = QVBoxLayout(result_page)
        self.tabs.addTab(result_page, "配裝排名")
        split = QSplitter(Qt.Vertical)
        self.rank_hint = QLabel()
        self.rank_hint.setWordWrap(True)
        results.addWidget(self.rank_hint)
        self.ranking = QTreeWidget()
        self.ranking.setHeaderLabels(["方案", "變更部位與裝備", "套裝數", "整組總分", "時間條件", "其中套裝加成",
                              "觸發後傷害", "傷害上限增減", "武器搭配", "常駐傷害", "觸發增傷", "平均／標準差"])
        self.ranking.headerItem().setToolTip(11, "僅計勾選部位，含套裝分攤。標準差越小，各部位分數越接近。")
        self.ranking.setUniformRowHeights(True)
        self.ranking.setIndentation(16)
        header = self.ranking.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.moveSection(8, 1)
        for column, position in ((9, 3), (6, 4), (10, 5), (7, 6)):
            header.moveSection(header.visualIndex(column), position)
        header.setMinimumSectionSize(52)
        self.ranking.setAlternatingRowColors(True)
        self.ranking.setWordWrap(False)
        self.ranking.setColumnHidden(4, True)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        split.addWidget(self.ranking)
        split.addWidget(self.detail)
        results.addWidget(split)
        self.ranking.currentItemChanged.connect(lambda *_: self.show_plan(self.current_plan_index()))
        self.ranking.itemCollapsed.connect(self.select_collapsed_parent)

        library = QWidget()
        self.tabs.addTab(library, "全庫評分")
        catalog = QVBoxLayout(library)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("搜尋名稱、套裝成員或 ID")
        self.category = QComboBox()
        self.category.addItems(["全部", "裝備", "卡片", "附魔", "服飾石", "套裝"])
        self.matches = QLabel()
        self.view_packages = QPushButton("查看全部附魔組合")
        self.view_packages.setEnabled(False)
        self.view_packages.clicked.connect(self.show_packages)
        row(catalog, self.category, self.filter, self.matches, self.view_packages)
        note = QLabel("可附魔裝備以完整附魔組合的最高參考分排序。選取裝備可逐套查看分數。"
                      "穿戴基準為搜尋前該部位的本體、卡片、附魔與詞條合計。")
        note.setWordWrap(True)
        catalog.addWidget(note)
        self.library = QTableView()
        self.catalog_model = CatalogModel(self)
        self.library.setModel(self.catalog_model)
        self.library.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.library.setSelectionMode(QAbstractItemView.SingleSelection)
        self.library.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.library.setWordWrap(False)
        self.library.verticalHeader().hide()
        self.library.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        # ResizeToContents would request non-visible rows just to measure text.
        self.library.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for col, width in enumerate((66, 230, 85, 90, 90, 90, 240, 124, 225)):
            self.library.setColumnWidth(col, width)
        self.library.horizontalHeader().moveSection(7, 3)
        self.library.horizontalHeader().moveSection(8, 5)
        self.library.selectionModel().currentChanged.connect(self.package_selection)
        self.library.doubleClicked.connect(self.show_packages)
        catalog.addWidget(self.library)
        self.filter.textChanged.connect(self.update_catalog)
        self.category.currentIndexChanged.connect(self.update_catalog)
        self.live = LiveComparisonView(self.controls)
        self.tabs.addTab(self.live, "即時比對")
        self.only_changes = QCheckBox("只顯示替換部位")
        self.only_changes.setToolTip("即時比對和配裝排名只列出相較搜尋前有變動的裝備、精煉、階級和洞位。")
        self.tabs.setCornerWidget(self.only_changes)
        self.only_changes.toggled.connect(self.live.filter_changes)
        self.only_changes.toggled.connect(self.refresh_changes)
        self.status = QLabel("選好部位後開始評分，搜尋期間可隨時取消。")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.search_status = SearchStatus(self)
        layout.addWidget(self.search_status)
        self.start_button = QPushButton("開始增傷配裝")
        self.cancel_button = QPushButton("取消搜尋")
        for button in (self.start_button, self.cancel_button):
            button.setStyleSheet("QPushButton:disabled { background-color: #62666D; color: #E0E1E4; "
                                 "border: 1px solid #777B83; border-radius: 3px; }")
        self.apply_button = QPushButton("套用整組")
        self.undo_button = QPushButton("復原換裝")
        for button in (self.start_button, self.cancel_button, self.apply_button, self.undo_button):
            button.setMinimumHeight(max(30, self.fontMetrics().height() + 12))
        self.start_button.clicked.connect(self.start)
        self.cancel_button.clicked.connect(self.cancel)
        self.apply_button.clicked.connect(self.apply_plan)
        self.undo_button.clicked.connect(self.undo)
        row(layout, self.start_button, self.cancel_button, self.apply_button, self.undo_button)
        self.cancel_button.setEnabled(False)
        self.apply_button.setEnabled(False)
        self.refresh_project()

    def set_preset(self, part, index):
        if index == 3:
            return
        _, body, *holes = self.boxes[part]
        with QSignalBlocker(body):
            body.setChecked(index != 1)
        for j, hole in enumerate(holes):
            with QSignalBlocker(hole):
                hole.setChecked(index != 2 and j in COSTUME_HOLES.get(part, range(4)))
        self.sync_fields(part)

    def sync_fields(self, part):
        _, kind, refine, grade = self.controls[part]
        _, body, *holes = self.boxes[part]
        active = tuple(j for j, hole in enumerate(holes) if hole.isChecked())
        index = 3
        if active == COSTUME_HOLES.get(part, (0, 1, 2, 3)):
            index = 0 if body.isChecked() else 1
        elif body.isChecked() and not active:
            index = 2
        with QSignalBlocker(kind):
            kind.setCurrentIndex(index)
        for widget in (refine, grade):
            if widget:
                widget.setEnabled(body.isChecked())
        self.update_part_count()

    def update_part_count(self):
        count = sum(box.isChecked() and any(f.isChecked() for f in fields)
                    for box, *fields in self.boxes.values())
        self.part_count.setText(f"已選 {count} / {len(self.boxes)}")

    def select_group(self, group):
        first = None
        for i, (part, (box, *_)) in enumerate(self.controls.items()):
            box.setChecked(group is None or self.host.refine_parts[part]["type"] == group)
            if box.isChecked() and first is None:
                first = self.parts.item(i, 1)
        if first is not None:
            self.parts.scrollToItem(first, QAbstractItemView.PositionAtTop)

    def select_all(self, enabled):
        self.select_group(None if enabled else "")

    def fill_selected_levels(self):
        for part, (box, _, refine, grade) in self.controls.items():
            if box.isChecked() and self.boxes[part][1].isChecked() and refine:
                refine.setValue(self.batch_refine.value())
                if grade:
                    grade.setCurrentText(self.batch_grade.currentText())

    def update_extra_level(self):
        _, level = self.extra_skill.currentData() or (None, 1)
        self.extra_level.setMaximum(level)
        self.extra_level.setValue(level)

    def snapshot(self, build=None):
        host = self.host
        return host._active_project_index, host._project_snapshot(build), id(host.parsed_items), id(host.equipment_data)

    def update_summary(self, build):
        values = build.values
        target = "、".join(box.currentText() for box in (
            self.host.race_box, self.host.element_box, self.host.size_box, self.host.class_box))
        skill = values.get("skill_name") or "未選擇"
        if build.combat_state.get("skill_id"):
            skill += f" Lv.{build.combat_state.get('skill_level', 1)}"
        job = self.host.input_fields["JOB"].currentText() or "未選擇"
        self.summary.setText(f"職業　{job}　　技能　{skill}　　目標　{target}")

    def refresh_project(self):
        build = self.host.collect_character_build()
        self.update_summary(build)
        values = build.values
        for i, (part, (_, _, refine, grade)) in enumerate(self.controls.items()):
            gear = Gear.read(values, part)
            item = QTableWidgetItem((gear.name or "—") + ("（有詞條）" if gear.note.strip() else ""))
            item.setToolTip(gear_text(gear, part) + ("\n" + gear.note if gear.note.strip() else ""))
            self.parts.setItem(i, 1, item)
            if not refine:
                continue
            level = gear.default_level(part) if not gear.name else (int(gear.refine or 0), gear.grade)
            refine.setValue(level[0])
            if grade:
                grade.setCurrentText(level[1] or "N")
        live = self.snapshot()
        self.undo_button.setEnabled(self.undo_state is not None and live == self.undo_state[2])
        if self.results and live != self.before:
            self.apply_button.setEnabled(False)
            self.status.setText("主畫面已變更，請重新評分後再套用。")

    def change_parallel_mode(self, enabled):
        self.parallel_limits[not enabled] = self.threads.value()
        limit = process_limit() if enabled else worker_limit()
        unit = "程序" if enabled else "執行緒"
        self.parallel_label.setText(unit + "上限")
        self.threads.setMaximum(limit)
        self.threads.setValue(self.parallel_limits[enabled])
        self.threads.setToolTip(f"從 1 個{unit}開始，每批增加 1 個，直到設定上限。")
        self.max_threads.setText(f"最大值（{limit}）")

    def damage_window(self):
        return DamageTarget(int(self.damage_center.value()), int(self.damage_tolerance.value()))

    def update_damage_range(self):
        self.range_label.setText(f"範圍　{self.damage_window()}")

    def options(self):
        scopes, levels = {}, {}
        for p, (box, _, refine, grade) in self.controls.items():
            _, body, *holes = self.boxes[p]
            scope = Scope(body.isChecked(), tuple(hole.isChecked() for hole in holes), self.enchants.isChecked())
            if not box.isChecked() or not (scope.body or any(scope.holes)):
                continue
            scopes[p] = scope
            if scope.body and refine:
                levels[p] = refine.value(), grade.currentText() if grade else "N"
        extra_id = None
        if self.extra_cooldown.isChecked():
            i = self.extra_skill.findText(self.extra_skill.currentText())
            extra_id = self.extra_skill.itemData(i)[0] if i >= 0 else 0
        limits = SearchLimits(
            cooldown=self.cooldown.isChecked(), fixed_cast=self.fixed_cast.isChecked(),
            post_delay=self.post_delay.isChecked(), variable_cast=self.variable_cast.isChecked(),
            extra_skill_id=extra_id, extra_level=self.extra_level.value() if extra_id else 1,
            post_delay_target=self.post_delay_target.value() if self.post_delay.isChecked() else 100,
            variable_cast_target=self.variable_cast_target.value() if self.variable_cast.isChecked() else 100,
            defense_min=self.defense_min.value() if self.defense.isChecked() else None,
            resistance_min=self.resistance_min.value() if self.resistance.isChecked() else None)
        guaranteed = self.enchants.isChecked() and self.restrict_enchants.isChecked()
        target = self.damage_window() if self.limit_damage.isChecked() else None
        return scopes, levels, guaranteed, self.mode.currentData(), target, self.trigger_mode.currentData(), self.strategy.currentData(), limits

    def start(self):
        if self.worker:
            return
        host = self.host
        scopes, levels, guaranteed, mode, target, trigger_mode, strategy, limits = self.options()
        self.tabs.setCurrentIndex(0)
        empty = [p for p, (box, *_) in self.controls.items() if box.isChecked() and p not in scopes]
        if empty:
            self.status.setText("請為勾選的部位選擇本體或洞位：" + "、".join(empty) + "。")
            return
        if not scopes:
            self.status.setText("請至少勾選一個部位。")
            return
        if (limits.cooldown or limits.fixed_cast) and not host.skill_box.currentData():
            self.status.setText("請在主畫面選擇要計算冷卻或固定詠唱的技能。")
            return
        if limits.extra_skill_id == 0:
            self.status.setText("請從清單選取指定技能，並確認等級。")
            return
        if not host.input_fields["JOB"].currentData() or (mode == "auto" and not host.skill_box.currentData()):
            self.status.setText("請在主畫面選擇職業，並選擇技能或指定增傷類型。")
            return
        host.build_core_equipment_effect_request()
        build = host.collect_character_build()
        self.update_summary(build)
        ctx = host._get_multi_compare_context()
        context = {k: ctx[k] for k in ("stat_fields", "refine_parts", "grade_index_maps")}
        lines = {p: ui["note"].property("lapine_random_effect_lines")
                 for p, ui in host.refine_inputs_ui.items() if "note" in ui}
        self.before = self.snapshot(build)
        self.inputs = scopes, levels, guaranteed, mode, target, trigger_mode, strategy, limits
        runtime = host.build_character_core_runtime()
        options = dict(build=build, context=context, parts=scopes, levels=levels, lines=lines,
                       mode=mode, limits=limits, attack_triggers=dict(host._active_attack_triggers or {}),
                       trigger_mode=trigger_mode, trigger_rows=host._trigger_rows if trigger_mode == "all" else None,
                       cache=ProfileCache(Path(runtime.data_dir) / "equipment_damage_profiles.sqlite3"),
                       workers=self.threads.value(), strategy=strategy, guaranteed_enchants=guaranteed,
                       multicore=self.multicore.isChecked(), damage_target=target)
        self.search = None
        self.results = []
        self.rank_items.clear()
        self.ranking.clear()
        self.catalog_model.replace_rows(None, ())
        self.view_packages.setEnabled(False)
        self.matches.clear()
        self.detail.clear()
        self.tabs.setCurrentWidget(self.live)
        unit = "程序" if options["multicore"] else "執行緒"
        self.live.reset({p: Gear.read(build.values, p, lines.get(p)) for p in self.controls},
                        options["workers"], unit, limits.penetration_goals)
        self.worker = SearchWorker(runtime, options, self)
        self.worker.progress.connect(self.progress)
        self.worker.forecast.connect(self.search_status.forecast)
        self.worker.worker_update.connect(self.update_workers)
        self.worker.comparison.connect(self.show_comparison)
        self.worker.finished.connect(self.finish)
        self.set_busy(True)
        self.search_status.worker_text = f"　{unit} 1 / {options['workers']}"
        self.search_status.set_state("running", "正在準備裝備資料…")
        self.status.setText("正在背景建立裝備評分，可繼續操作主畫面。")
        self.worker.start()

    def set_busy(self, busy):
        self.settings.setEnabled(not busy)
        self.start_button.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)
        self.apply_button.setEnabled(False)
        self.undo_button.setEnabled(not busy and self.undo_state is not None and self.snapshot() == self.undo_state[2])

    def update_workers(self, width, multicore):
        if self.worker and not self.worker.stop.is_set():
            self.live.unit = "程序" if multicore else "執行緒"
            self.live.update_workers(width)
            self.search_status.worker_text = f"　{self.live.unit} {width} / {self.live.workers}"
            self.search_status.update_counts(self.search_status.count)

    def progress(self, count, title):
        if not self.worker or self.worker.stop.is_set():
            return
        self.live.activity.setText(title)
        self.live.activity.setToolTip(title)
        self.search_status.update_counts(count)
        if not title.startswith("篩選中"):
            self.search_status.step.setText(title)
        self.status.setText(f"已比較 {count:,} 組　正在篩選的裝備通過驗算後，才會更新整身傷害。"
                            if count else title)

    def show_comparison(self, snapshot):
        if self.worker and not self.worker.stop.is_set():
            self.live.update_comparison(snapshot)
            self.search_status.update_counts(snapshot.count, snapshot.verified)
            self.search_status.step.setText("正在整理排名…" if snapshot.stage == "搜尋完成" else snapshot.stage)
            self.live.activity.setText("反白列為這次換裝的部位。多件一起更換時，增減量包含整組的套裝效果。")
            self.live.activity.setToolTip("")
            self.status.setText(f"已比較 {snapshot.count:,} 組　已驗算 {snapshot.verified:,} 組")

    def cancel(self):
        if self.worker:
            self.worker.cancel()
            self.search_status.set_state("stopping", "正在停止背景比對…")
            self.cancel_button.setEnabled(False)
            self.status.setText("正在取消搜尋…")

    def reject(self):
        if self.worker:
            self.closing = True
            self.cancel()
        else:
            super().reject()

    def closeEvent(self, event):
        if self.worker:
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)

    def finish(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.set_busy(False)
        if worker.stop.is_set() or worker.error:
            self.search_status.set_state("cancelled" if worker.stop.is_set() else "failed",
                                         "已停止背景比對。" if worker.stop.is_set() else "請查看下方錯誤訊息。")
        if self.closing:
            self.closing = False
            self.reject()
            return
        if worker.stop.is_set() or worker.error:
            failed = not worker.stop.is_set()
            self.status.setText(worker.error if failed else "搜尋已取消。")
            self.live.stage.setText("搜尋失敗" if failed else "搜尋已取消")
            self.live.activity.setText(self.status.text())
            return
        s = self.search = worker.search
        self.live.activity.setText("搜尋完成，顯示與配裝排名相同的預選方案。")
        self.results = [s.baseline, *s.best]
        self.ranking.setColumnHidden(4, not (s.goals or s.penetration_goals))
        self.ranking.headerItem().setText(4, "配裝條件" if s.penetration_goals else "時間條件")
        self.ranking.setColumnHidden(8, RIGHT not in s.parts and LEFT not in s.parts)
        self.ranking.setColumnHidden(11, len(s.parts) < 2)
        for col in (9, 10):
            self.ranking.setColumnHidden(col, s.trigger_mode == "off")
        self.ranking.headerItem().setText(6, "常駐傷害" if s.trigger_mode == "off" else "觸發後傷害")
        groups = damage_groups(s.best, s.FINALISTS)
        labels = [(0, "目前")]
        for rank, group in enumerate(groups, 1):
            labels.append((0, f"{rank}（{len(group):,} 套）" if len(group) > 1 else str(rank)))
            parent = len(labels) - 1
            labels.extend((parent, f"{rank}-{j}") for j in range(2, len(group) + 1))
        if s.damage_target:
            hint = f"區間 {s.damage_target}，依實際傷害上限由高到低排名。"
            if len(s.parts) > 1:
                hint += "同上限、同時間條件時優先選分數較平均的搭配。"
        else:
            hint = "先比較時間條件，再依單次總傷害上限、下限由高到低排名。"
            if len(s.parts) > 1:
                hint += "同傷害時優先選分數較平均的搭配。"
        self.rank_hint.setText(hint + "相同上限合併顯示，展開可選取其他配裝。")
        self.ranking.setUpdatesEnabled(False)
        for i, plan in enumerate(self.results):
            condition = "達標" if plan.eligible else "未達標"
            if plan.eligible and s.preferred:
                condition = "、".join(f"{s.goals[j].preference} {plan.timing[j]:+g}%" for j in s.preferred)
            if s.penetration_goals:
                condition += "　" + "、".join(f"{title} {number(plan.penetration[j])}%"
                                           for j, title, _ in s.penetration_goals)
            parent, label = labels[i]
            cells = (label, "—", len(plan.combos),
                f"{number(plan.score)} 分", condition, f"{number(plan.combo_score)} 分", damage_range(plan),
                damage_change(plan.damage_max, s.baseline.damage_max) if i else "基準", s.hand_label(plan),
                damage_bounds(plan.steady_min, plan.steady_max), trigger_gain(plan), balance_text(plan))
            item = QTreeWidgetItem(self.rank_items[parent] if parent else self.ranking, list(map(str, cells)))
            self.rank_items.append(item)
            item.setData(0, Qt.UserRole, i)
            for col in (2, 3, 5, 6, 7, 9, 10, 11):
                item.setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
            item.setToolTip(11, "\n".join(f"{p}　{n:,.2f} 分" for p, n in plan.selected_scores))
            if plan.damage_error:
                item.setToolTip(6, plan.damage_error)
        hide_base = bool(s.damage_target and not s.damage_target.contains(s.baseline.damage_max))
        self.rank_items[0].setHidden(hide_base)
        self.ranking.setUpdatesEnabled(True)
        self.refresh_changes()
        if s.best or not hide_base:
            self.ranking.setCurrentItem(self.rank_items[1 if s.best else 0])
        self.update_catalog()
        self.tabs.setCurrentIndex(1)
        if s.damage_target and not s.best:
            message = f"未找到傷害上限在 {s.damage_target} 且涵蓋所有勾選部位的合格方案。"
            self.live.activity.setText(message + "即時比對保留搜尋前的配置。")
            if hide_base:
                self.detail.setPlainText(message + "可放寬誤差或增加可換部位。")
        elif s.best:
            message = ("已選取涵蓋所有勾選部位的方案。" if s.best[0].damage_max is not None
                       else "無法試算技能傷害，已依時間目標與增傷分數選取方案。")
        else:
            message = "未找到符合所有限制且涵蓋全部勾選部位的方案，請調整勾選部位或洞位。"
        hands = ""
        if RIGHT in s.parts and LEFT in s.parts:
            counts = s.hand_counts
            hands = f"其中單手配盾 {counts['單手＋盾牌']:,} 組、雙手武器 {counts['雙手武器']:,} 組。"
        self.status.setText(f"{s.attack}　已比較 {s.count:,} 組，驗算 {s.verified_count:,} 組。"
                            + hands + message + " ".join(s.issues))
        self.search_status.update_counts(s.count, s.verified_count)
        self.search_status.set_state("done", f"已列出 {len(groups)} 組，共 {len(s.best):,} 套配裝。" if s.best else message)
        if self.snapshot() != self.before:
            self.status.setText("主畫面已變更，排名依搜尋開始時的配置計算。請重新評分後再套用。")

    def factor_text(self, factors):
        return "、".join(f"{label.removesuffix('%')} {value:+g}%" for label, value in zip(self.search.labels, factors) if value) or "無增傷"

    def update_catalog(self, *_):
        if self.worker or not self.results:
            return
        key = self.filter.text().strip().casefold()
        kind = self.category.currentText()
        rows = self.search.catalog
        if kind != "全部" or key:
            rows = [r for r in rows if (kind == "全部" or r[1] == kind)
                    and (not key or key in r[3].casefold() or key in str(r[2]))]
        self.catalog_model.replace_rows(self.search, rows)
        self.matches.setText(f"共 {len(rows):,} 筆")
        self.library.scrollToTop()
        self.package_selection()

    def current_package(self):
        return self.catalog_model.package(self.library.currentIndex().row())

    def package_selection(self, *_):
        self.view_packages.setEnabled(self.current_package() is not None)

    def show_packages(self, *_):
        package = self.current_package()
        if not package:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("完整附魔組合")
        dialog.resize(960, 580)
        layout = QVBoxLayout(dialog)
        page = QSpinBox()
        page.setRange(1, (package.count + 199) // 200)
        page.setPrefix("第 ")
        page.setSuffix(f" / {page.maximum()} 頁")
        row(layout, QLabel(f"【{package.part}】{package.gear.name}　共 {package.count:,} 組，依附魔路線列出"), page)
        n = int(self.search.rules.item(package.gear.name).get("slot", 0))
        cards = "、".join(filter(None, package.gear.cards[:n])) or "無"
        layout.addWidget(QLabel(f"本體、現有卡片與詞條合計 {number(package.base_score)} 分　卡片：{cards}"))
        layout.addWidget(QLabel(f"最高參考分 {number(sum(package.calculate(package.best)[0]))} 分　{enchant_text(package.best)}"))
        grid = table(["組合", "附魔洞位與內容", "附魔合計", "套裝加成", "整組參考分"])
        grid.setAlternatingRowColors(True)
        layout.addWidget(grid)

        def render(value):
            offset = (value - 1) * 200
            grid.setRowCount(min(200, package.count - offset))
            for j, (choice, factors, extra) in enumerate(package.page(offset)):
                total = sum(factors)
                put(grid, j, offset + j + 1, enchant_text(choice), number(total - package.base_score - extra),
                    number(extra), number(total))
                grid.item(j, 4).setToolTip(self.factor_text(factors))
            grid.scrollToTop()

        page.valueChanged.connect(render)
        render(1)
        dialog.exec()
        dialog.deleteLater()

    def changed_lines(self, plan):
        return [f"【{part}】{replacement_text(part, self.search.original[part], gear)}"
                for part, gear in plan.changes.items()]

    def current_plan_index(self):
        item = self.ranking.currentItem()
        return item.data(0, Qt.UserRole) if item else -1

    def select_collapsed_parent(self, parent):
        current = self.ranking.currentItem()
        if current and current.parent() is parent:
            self.ranking.setCurrentItem(parent)

    def refresh_changes(self):
        for i, plan in enumerate(self.results):
            changes = self.changed_lines(plan) if self.only_changes.isChecked() else [
                f"【{part}】{gear_text(gear, part)}" for part, gear in plan.changes.items()]
            summary = changes[0].replace("\n", "、") if len(changes) == 1 else "、".join(plan.changes)
            item = self.rank_items[i]
            item.setText(1, summary or "—")
            item.setToolTip(1, "\n".join(changes))
        if self.results:
            self.show_plan(self.current_plan_index())

    def show_plan(self, index, *_):
        self.apply_button.setEnabled(False)
        if not 0 <= index < len(self.results):
            return
        plan = self.results[index]
        self.apply_button.setEnabled(index > 0 and plan.eligible and self.snapshot() == self.before)
        if self.only_changes.isChecked():
            self.detail.setPlainText("\n".join(self.changed_lines(plan)) or "目前配置，尚無替換部位。")
            return
        formula = " + ".join(number(n) if n > 0 else f"({number(n)})" for n in plan.factors if n) or "0"
        base = self.search.baseline
        lines = [f"單次總傷害　{damage_range(plan)}"]
        if self.search.trigger_mode != "off":
            lines.append(f"常駐傷害　{damage_bounds(plan.steady_min, plan.steady_max)}　"
                         f"觸發後傷害　{damage_range(plan)}　觸發增傷　{trigger_gain(plan)}")
            for part, pos, name, source, _ in plan.triggers:
                slot = f" 第 {pos} 洞" if pos else ""
                lines.append(f"【{part}{slot}】{name}　{source}")
        if plan.damage_error:
            lines.append(plan.damage_error)
        elif index:
            lines.append(f"目前配置　{damage_range(base)}")
            if base.damage_max is not None:
                lines.append(f"下限增減　{damage_change(plan.damage_min, base.damage_min)}　　"
                             f"上限增減　{damage_change(plan.damage_max, base.damage_max)}")
            else:
                lines.append(base.damage_error)
        if RIGHT in self.search.parts or LEFT in self.search.parts:
            lines.append(self.search.hand_label(plan))
            for part in (RIGHT, LEFT):
                gear = plan.changes.get(part, self.search.original[part])
                lines.append(f"【{part}】{gear_text(gear, part)}")
        lines.extend(["", self.factor_text(plan.factors), f"{formula} ＝ {number(plan.score)} 分"])
        lines.append(f"裝備、卡片、附魔與詞條合計 {number(plan.member_score)} 分 ＋ 套裝加成 {number(plan.combo_score)} 分"
                     f" ＝ 整組總分 {number(plan.score)} 分")
        if len(plan.selected_scores) > 1:
            lines.append(f"勾選部位平均 {plan.mean_score:,.2f} 分　標準差 {plan.score_spread:,.2f} 分（越小越平均）")
            lines.append("含套裝分攤　" + "、".join(f"{p} {n:,.2f} 分" for p, n in plan.selected_scores))
        lines.extend(["", "各部位分數（破防依部位順序計入，達上限後不再加分，套裝另計）"])
        before, after = dict(base.part_scores), dict(plan.part_scores)
        for part in self.controls:
            if part not in before and part not in after:
                continue
            current = after.get(part, PartScore())
            delta = current.total - before.get(part, PartScore()).total
            change = f"（較搜尋前 {delta:+g} 分）" if delta else ""
            lines.append(f"【{part}】{part_score_text(current)}{change}")
        if plan.enchant_scores:
            lines.extend(["", "附魔增傷（已計入總分，套裝另列）"])
            for part, holes, name, score, stats in plan.enchant_scores:
                positions = "、".join(str(j) for j in holes)
                detail = "、".join(f"{label} {value:+g}" for label, value in stats)
                suffix = f"　{detail}" if detail else ""
                lines.append(f"【{part}】第 {positions} 洞　{name}　{number(score)} 分{suffix}")
            if any(row[-1] for row in plan.enchant_scores):
                lines.append("素質與固定 MATK 由技能公式計算，不折算為增傷百分比。")
        if self.search.goals or self.search.penetration_goals:
            lines.extend(["", "限制驗算"])
            for j, _, minimum in self.search.penetration_goals:
                actual = plan.penetration[j]
                gap = round(minimum - actual, 9)
                status = f"尚差 {number(gap)} 個百分點" if gap > 0 else "達標"
                lines.append(f"{status}　{self.search.labels[-2 + j]}　{number(actual)}%（門檻 ≥ {number(minimum)}%）")
            for goal, delta in zip(self.search.goals, plan.timing):
                gap = goal.remaining(delta, plan.fixed_percent)
                if goal.preference:
                    target = f"−{number(goal.required)}%" if goal.required else "0%"
                    detail = f"距 {target} 尚差 {number(gap)} 個百分點" if gap else f"已達 {target} 目標"
                    lines.append(f"優先　{goal.title}　{delta:+g}%（{detail}）")
                else:
                    percent = f"，固詠修正 {plan.fixed_percent:+g}%" if goal.fixed and plan.fixed_percent else ""
                    lines.append(f"{'未達標' if gap else '達標'}　{goal.title}　原始 {number(goal.required)} 秒，"
                                 f"裝備 {delta:+g} 秒{percent}，剩餘 {number(gap)} 秒")
        lines.extend(["", "生效套裝"])
        lines.extend([self.search.combo_name(i) for i in plan.combos] or ["無"])
        lines.extend(["", "換裝差異" if index else "目前配置"])
        for p in plan.changes if index else self.controls:
            old = gear_text(self.search.original[p], p)
            lines.append(f"【{p}】{old}" + (" → " + gear_text(plan.changes[p], p) if index else ""))
            if index and self.search.original[p].note.strip() and not plan.changes[p].note.strip():
                lines.append(f"換裝後移除原詞條　{self.search.original[p].note}")
        lines.extend(plan.warnings)
        self.detail.setPlainText("\n".join(lines))

    def apply_plan(self):
        index = self.current_plan_index()
        if self.worker or not 0 < index < len(self.results):
            return
        if self.snapshot() != self.before or self.options() != self.inputs:
            self.status.setText("配置或搜尋條件已變更，請重新評分。")
            return
        plan = self.results[index]
        s = self.search
        if not plan.eligible or s.missing_parts(plan.changes):
            self.status.setText("這組配裝未達到所有限制。")
            return
        outfit = {**s.original, **plan.changes}
        if not s.rules.compatible(outfit) or any(not s.valid(p, outfit[p]) for p in s.parts):
            self.status.setText("裝備或卡片不符合部位限制，請重新評分。")
            return
        previous = {p: s.saved_gear[p] for p in plan.changes}
        saved = self.host._collect_project_triggers()
        selections = saved
        if s.trigger_mode != "current":
            ids = {self.host.parsed_items[i]["name"]: i for i in self.host._trigger_rows
                   if i in self.host.parsed_items}
            selections = [{"part": part, "position": pos, "item_id": ids[name], "source": source}
                          for part, pos, name, source, _ in plan.triggers if name in ids]
        try:
            set_gear(self.host, plan.changes, selections)
        except Exception as exc:
            try:
                set_gear(self.host, previous, saved)
            except Exception as restore_error:
                QMessageBox.critical(self, "還原失敗", f"{exc}\n{restore_error}")
                return
            QMessageBox.warning(self, "已還原配置", str(exc))
            return
        self.undo_state = previous, saved, self.snapshot()
        self.refresh_project()
        self.status.setText("已套用整組。按「復原換裝」可還原上一次配置。")

    def undo(self):
        if not self.undo_state or self.snapshot() != self.undo_state[2]:
            self.status.setText("主畫面已變更，無法復原上一次換裝。")
            return
        previous, saved, _ = self.undo_state
        try:
            set_gear(self.host, previous, saved)
        except Exception as exc:
            QMessageBox.warning(self, "復原失敗", str(exc))
            return
        self.undo_state = None
        self.refresh_project()
        self.show_plan(self.current_plan_index())
        self.status.setText("已復原裝備和觸發勾選。")
