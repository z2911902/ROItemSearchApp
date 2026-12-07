"""Desktop read-only Rune material lookup, backed by original client tables."""
from PySide6.QtGui import QColor, QBrush
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QLabel, QLineEdit, QListWidget,
                               QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QHBoxLayout)

from rune_data import rune_material_catalog


class RuneMaterialDialog(QDialog):
    def __init__(self, data_dir, parsed_items, parent=None):
        super().__init__(parent)
        self.setWindowTitle("石碑／符文材料查詢")
        self.resize(1120, 760)
        self.setMinimumSize(980, 620)
        self.catalog = rune_material_catalog(data_dir, parsed_items)
        layout = QHBoxLayout(self)
        left = QVBoxLayout()
        right = QVBoxLayout()
        layout.addLayout(left, 1)
        layout.addLayout(right, 2)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜尋裝備名稱...")
        left.addWidget(self.search)
        self.selection = QListWidget()
        left.addWidget(self.selection)
        right.addWidget(QLabel("石碑／符文材料（強化材料為該階單次需求）"))
        self.details = QTableWidget(0, 4)
        self.details.setHorizontalHeaderLabels(["類型", "材料", "ID", "數量"])
        self.details.setWordWrap(False)
        self.details.setAlternatingRowColors(True)
        self.details.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # Merged category cells make Qt's normal selection paint the entire
        # merged block. Use custom highlighting so clicking one category does
        # not visually select neighboring slot or upgrade groups.
        self.details.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.details.cellClicked.connect(self._mark_category)
        self.details.horizontalHeader().setSectionResizeMode(0, self.details.horizontalHeader().ResizeMode.Interactive)
        self.details.horizontalHeader().setSectionResizeMode(1, self.details.horizontalHeader().ResizeMode.Stretch)
        self.details.horizontalHeader().setSectionResizeMode(2, self.details.horizontalHeader().ResizeMode.ResizeToContents)
        self.details.horizontalHeader().setSectionResizeMode(3, self.details.horizontalHeader().ResizeMode.ResizeToContents)
        self.details.setColumnWidth(0, 190)
        self.details.setColumnWidth(1, 330)
        right.addWidget(self.details)
        self.search.textChanged.connect(self.refresh)
        self.selection.currentRowChanged.connect(lambda _: self.show_materials())
        self.refresh()

    def refresh(self):
        import json
        keywords = self.search.text().casefold().split()
        previous = self.selection.currentItem().data(32) if self.selection.currentItem() else None
        self.selection.blockSignals(True)
        self.selection.clear()
        for row in self.catalog:
            text = json.dumps(row, ensure_ascii=False).casefold()
            if all(keyword in text for keyword in keywords):
                from PySide6.QtWidgets import QListWidgetItem
                item = QListWidgetItem(f"{row['name']}（{row['item_id']}）")
                item.setData(32, row["item_id"])
                self.selection.addItem(item)
        for index in range(self.selection.count()):
            if self.selection.item(index).data(32) == previous:
                self.selection.setCurrentRow(index)
                break
        if self.selection.count() and self.selection.currentRow() < 0:
            self.selection.setCurrentRow(0)
        self.selection.blockSignals(False)
        self.show_materials()

    def show_materials(self):
        current = self.selection.currentItem()
        row = next((row for row in self.catalog if current and row["item_id"] == current.data(32)), None)
        if row is None:
            self.details.setRowCount(0)
            return
        rows = []
        rows.append(("石碑啟用", row["activation"]))
        rows.extend((f"第 {rune['slot']} 格：{rune['name']}", rune["materials"]) for rune in row["runes"])
        rows.extend((f"強化 +{upgrade['from_level']} → +{upgrade['to_level']}", upgrade["materials"])
                    for upgrade in sorted(row["upgrades"], key=lambda item: (item["from_level"], item["to_level"])))
        flat = [(kind, material) for kind, materials in rows for material in materials]
        self.details.setRowCount(len(flat))
        row_index = 0
        for kind, materials in rows:
            start = row_index
            for material in materials:
                for column, value in enumerate((kind, material["name"], str(material["item_id"]), f"{material['quantity']:,}")):
                    # The category is written once; each material stays on its own row.
                    if column == 0 and row_index != start:
                        continue
                    self.details.setItem(row_index, column, QTableWidgetItem(value))
                row_index += 1
            if len(materials) > 1:
                self.details.setSpan(start, 0, len(materials), 1)
        self.details.resizeRowsToContents()
        # ResizeToContents measures merged cells poorly on the first paint.
        self.details.setColumnWidth(0, max(190, self.details.columnWidth(0)))
        self.details.setColumnWidth(1, max(330, self.details.columnWidth(1)))

    def _mark_category(self, row, column):
        """Highlight the clicked material row with readable foreground text."""
        highlight = QColor("#c9b3ff")
        foreground = QColor("#181323")
        category_row = row
        for candidate in range(row, -1, -1):
            if self.details.item(candidate, 0) is not None:
                category_row = candidate
                break
        for current_row in range(self.details.rowCount()):
            for current_column in range(self.details.columnCount()):
                item = self.details.item(current_row, current_column)
                if item is None:
                    continue
                if current_row == row:
                    item.setBackground(highlight)
                    item.setForeground(foreground)
                elif current_column == 0 and current_row == category_row:
                    # The category cell may span several rows; keep it linked
                    # to the material row that was clicked.
                    item.setBackground(highlight)
                    item.setForeground(foreground)
                else:
                    item.setBackground(QBrush())
                    item.setForeground(QBrush())
