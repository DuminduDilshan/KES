"""Page 3 — Dependencies & Mode B Available Libraries view (§5 & §13)."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application.ui_helpers import make_card
from modules.project_dependency_manager.models import (
    AnalysisBundle,
    DependencyKind,
    DependencyState,
)


class DependencyTableSubPage(QWidget):
    def __init__(self, on_changed: Callable[[], None] | None = None):
        super().__init__()
        self._bundle: AnalysisBundle | None = None
        self._on_changed = on_changed

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        frow = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter dependencies by identifier, component ref or path...")
        self.search_edit.textChanged.connect(self.refresh)

        self.kind_combo = QComboBox()
        self.kind_combo.addItem("All Types", "")
        for k in DependencyKind:
            self.kind_combo.addItem(k.value, k.value)
        self.kind_combo.currentIndexChanged.connect(self.refresh)

        self.state_combo = QComboBox()
        self.state_combo.addItem("All States", "")
        for st in DependencyState:
            self.state_combo.addItem(st.value, st.value)
        self.state_combo.currentIndexChanged.connect(self.refresh)

        frow.addWidget(self.search_edit, 1)
        frow.addWidget(QLabel("Type:"))
        frow.addWidget(self.kind_combo)
        frow.addWidget(QLabel("State:"))
        frow.addWidget(self.state_combo)
        lay.addLayout(frow)

        split = QSplitter(Qt.Orientation.Vertical)

        dcard, dlay = make_card("Used Project Dependencies (Mode A)")
        dbar = QHBoxLayout()
        self.dep_include_all_btn = QPushButton("Include All")
        self.dep_include_all_btn.clicked.connect(self.include_all_filtered_deps)
        self.dep_reset_btn = QPushButton("Reset Default")
        self.dep_reset_btn.clicked.connect(self.reset_default_deps)
        self.dep_count_lbl = QLabel("Selected: 0 / 0")
        self.dep_count_lbl.setStyleSheet("background: transparent;")
        dbar.addWidget(self.dep_include_all_btn)
        dbar.addWidget(self.dep_reset_btn)
        dbar.addStretch()
        dbar.addWidget(self.dep_count_lbl)
        dlay.addLayout(dbar)

        self.dep_table = QTableWidget(0, 7)
        self.dep_table.setHorizontalHeaderLabels(
            ["Export", "Type", "Identifier", "Used By Refs", "Embedded", "State", "Resolved Source"]
        )
        dhdr = self.dep_table.horizontalHeader()
        for col in (0, 1, 4, 5):
            dhdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        for col in (2, 3, 6):
            dhdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        self.dep_table.itemChanged.connect(self._on_dep_toggle)
        dlay.addWidget(self.dep_table)
        split.addWidget(dcard)

        acard, alay = make_card("Additional Available Custom/Project Libraries (tick to include unused items in Mode B)")
        abar = QHBoxLayout()
        self.avail_include_all_chk = QCheckBox("Include All Libraries")
        self.avail_include_all_chk.clicked.connect(self.set_all_available_selected)
        self.avail_include_all_btn = QPushButton("Include All")
        self.avail_include_all_btn.clicked.connect(lambda: self.set_all_available_selected(True))
        self.avail_clear_btn = QPushButton("Clear All")
        self.avail_clear_btn.clicked.connect(lambda: self.set_all_available_selected(False))
        self.avail_count_lbl = QLabel("Selected: 0 / 0")
        self.avail_count_lbl.setStyleSheet("background: transparent;")
        abar.addWidget(self.avail_include_all_chk)
        abar.addWidget(self.avail_include_all_btn)
        abar.addWidget(self.avail_clear_btn)
        abar.addStretch()
        abar.addWidget(self.avail_count_lbl)
        alay.addLayout(abar)

        self.avail_table = QTableWidget(0, 6)
        self.avail_table.setHorizontalHeaderLabels(
            ["Include Full Library", "Nickname", "Kind", "Source", "Used / Total Items", "Path"]
        )
        ahdr = self.avail_table.horizontalHeader()
        for col in (0, 2, 3, 4):
            ahdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        for col in (1, 5):
            ahdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        self.avail_table.itemChanged.connect(self._on_avail_toggle)
        alay.addWidget(self.avail_table)
        split.addWidget(acard)
        split.setSizes([380, 200])
        lay.addWidget(split, 1)

    def load_bundle(self, bundle: AnalysisBundle) -> None:
        self._bundle = bundle
        self.refresh()
        self._populate_available()

    def refresh(self) -> None:
        self.dep_table.blockSignals(True)
        self.dep_table.setRowCount(0)
        if self._bundle is None:
            self.dep_table.blockSignals(False)
            return

        q = self.search_edit.text().strip().lower()
        want_k = self.kind_combo.currentData() or ""
        want_s = self.state_combo.currentData() or ""

        filtered = []
        for idx, d in enumerate(self._bundle.dependencies):
            if want_k and d.kind.value != want_k:
                continue
            if want_s and d.state.value != want_s:
                continue
            if q:
                hay = f"{d.identifier} {' '.join(d.referencing_refs)} {d.resolved_path or ''}".lower()
                if q not in hay:
                    continue
            filtered.append((idx, d))

        self.dep_table.setRowCount(len(filtered))
        for r, (orig_idx, d) in enumerate(filtered):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(Qt.CheckState.Checked if d.export_selected else Qt.CheckState.Unchecked)
            chk.setData(Qt.ItemDataRole.UserRole, orig_idx)
            self.dep_table.setItem(r, 0, chk)

            vals = [
                d.kind.value,
                d.identifier,
                ", ".join(d.referencing_refs[:8]),
                "Yes" if d.is_embedded else "No",
                d.state.value,
                str(d.resolved_path) if d.resolved_path else ("(embedded)" if d.is_embedded else "(unresolved)"),
            ]
            for c, txt in enumerate(vals, start=1):
                it = QTableWidgetItem(txt)
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.dep_table.setItem(r, c, it)
        self.dep_table.blockSignals(False)
        self._update_dep_summary()

    def _populate_available(self) -> None:
        self.avail_table.blockSignals(True)
        self.avail_table.setRowCount(0)
        if self._bundle is None:
            self.avail_table.blockSignals(False)
            self._update_avail_summary()
            return
        libs = self._bundle.available_libraries
        self.avail_table.setRowCount(len(libs))
        for r, a in enumerate(libs):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(
                Qt.CheckState.Checked if a.selected_for_export else Qt.CheckState.Unchecked
            )
            chk.setData(Qt.ItemDataRole.UserRole, r)
            self.avail_table.setItem(r, 0, chk)
            vals = [
                a.nickname,
                a.kind,
                a.source_type,
                f"{len(a.used_item_names)} / {len(a.item_names)} ({a.unused_count} unused)",
                str(a.path),
            ]
            for c, txt in enumerate(vals, start=1):
                it = QTableWidgetItem(txt)
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.avail_table.setItem(r, c, it)
        self.avail_table.blockSignals(False)
        self._update_avail_summary()

    def include_all_filtered_deps(self) -> None:
        if self._bundle is None:
            return
        self.dep_table.blockSignals(True)
        for r in range(self.dep_table.rowCount()):
            cell = self.dep_table.item(r, 0)
            if cell is None:
                continue
            orig_idx = cell.data(Qt.ItemDataRole.UserRole)
            if isinstance(orig_idx, int) and 0 <= orig_idx < len(self._bundle.dependencies):
                self._bundle.dependencies[orig_idx].export_selected = True
                cell.setCheckState(Qt.CheckState.Checked)
        self.dep_table.blockSignals(False)
        self._update_dep_summary()
        self._notify_changed()

    def reset_default_deps(self) -> None:
        if self._bundle is None:
            return
        for dep in self._bundle.dependencies:
            dep.export_selected = dep.used and dep.state != DependencyState.NOT_REQUIRED
        self.refresh()
        self._notify_changed()

    def set_all_available_selected(self, selected: bool = True) -> None:
        if self._bundle is None:
            return
        for a in self._bundle.available_libraries:
            a.selected_for_export = selected
        self.avail_table.blockSignals(True)
        state = Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked
        for r in range(self.avail_table.rowCount()):
            cell = self.avail_table.item(r, 0)
            if cell is not None:
                cell.setCheckState(state)
        self.avail_table.blockSignals(False)
        self._update_avail_summary()
        self._notify_changed()

    def _update_dep_summary(self) -> None:
        if self._bundle is None:
            self.dep_count_lbl.setText("Selected: 0 / 0")
            return
        total = len(self._bundle.dependencies)
        sel = sum(1 for d in self._bundle.dependencies if d.export_selected)
        self.dep_count_lbl.setText(f"Selected: {sel} / {total}")

    def _update_avail_summary(self) -> None:
        if self._bundle is None:
            self.avail_count_lbl.setText("Selected: 0 / 0")
            self.avail_include_all_chk.blockSignals(True)
            self.avail_include_all_chk.setChecked(False)
            self.avail_include_all_chk.blockSignals(False)
            return
        libs = self._bundle.available_libraries
        total = len(libs)
        sel = sum(1 for a in libs if a.selected_for_export)
        self.avail_count_lbl.setText(f"Selected: {sel} / {total}")
        self.avail_include_all_chk.blockSignals(True)
        self.avail_include_all_chk.setChecked(total > 0 and sel == total)
        self.avail_include_all_chk.blockSignals(False)

    def _notify_changed(self) -> None:
        if self._on_changed is not None:
            self._on_changed()

    def selected_available_nicknames(self) -> list[str]:
        if self._bundle is None:
            return []
        return sorted({a.nickname for a in self._bundle.available_libraries if a.selected_for_export})

    def _on_dep_toggle(self, item: QTableWidgetItem) -> None:
        if self._bundle is None or item.column() != 0:
            return
        idx = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(idx, int):
            self._bundle.dependencies[idx].export_selected = item.checkState() == Qt.CheckState.Checked
            self._update_dep_summary()
            self._notify_changed()

    def _on_avail_toggle(self, item: QTableWidgetItem) -> None:
        if self._bundle is None or item.column() != 0:
            return
        idx = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(idx, int):
            self._bundle.available_libraries[idx].selected_for_export = (
                item.checkState() == Qt.CheckState.Checked
            )
            self._update_avail_summary()
            self._notify_changed()
