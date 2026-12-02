"""Page 2 — Project Overview & interactive File Inventory table (§13)."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application.ui_helpers import make_card
from modules.project_dependency_manager.models import AnalysisBundle, DependencyKind, FileRole


class AnalysisOverviewSubPage(QWidget):
    def __init__(self, on_changed: Callable[[], None] | None = None):
        super().__init__()
        self._bundle: AnalysisBundle | None = None
        self._on_changed = on_changed

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        scard, slay = make_card("Project Overview")
        self.summary_lbl = QLabel("Run project analysis on Step 1 to populate overview.")
        self.summary_lbl.setWordWrap(True)
        self.summary_lbl.setStyleSheet("background: transparent;")
        slay.addWidget(self.summary_lbl)
        lay.addWidget(scard)

        fcard, flay = make_card("Discovered File Inventory (toggle Include to add/exclude optional files)")
        bar = QHBoxLayout()
        self.include_all_chk = QCheckBox("Include All Files")
        self.include_all_chk.clicked.connect(self._on_include_all_clicked)
        self.include_all_btn = QPushButton("Include All")
        self.include_all_btn.clicked.connect(lambda: self.set_all_included(True))
        self.include_opt_btn = QPushButton("Include Project + Optional")
        self.include_opt_btn.clicked.connect(self.include_project_and_optional)
        self.include_req_btn = QPushButton("Required Only")
        self.include_req_btn.clicked.connect(self.include_required_only)
        self.inv_count_lbl = QLabel("Included: 0 / 0")
        self.inv_count_lbl.setStyleSheet("background: transparent;")
        bar.addWidget(self.include_all_chk)
        bar.addWidget(self.include_all_btn)
        bar.addWidget(self.include_opt_btn)
        bar.addWidget(self.include_req_btn)
        bar.addStretch()
        bar.addWidget(self.inv_count_lbl)
        flay.addLayout(bar)

        self.inv_table = QTableWidget(0, 6)
        self.inv_table.setHorizontalHeaderLabels(
            ["Include", "Relative Path", "Type", "Role", "Size (B)", "Parse Status"]
        )
        hdr = self.inv_table.horizontalHeader()
        for col in (0, 2, 3, 4):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        for col in (1, 5):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        self.inv_table.itemChanged.connect(self._on_item_changed)
        flay.addWidget(self.inv_table)
        lay.addWidget(fcard, 1)

    def load_bundle(self, bundle: AnalysisBundle) -> None:
        self._bundle = bundle
        disc = bundle.discovered
        syms = sum(1 for d in bundle.dependencies if d.kind == DependencyKind.SYMBOL)
        fps = sum(1 for d in bundle.dependencies if d.kind == DependencyKind.FOOTPRINT)
        mdls = sum(1 for d in bundle.dependencies if d.kind == DependencyKind.MODEL_3D)
        ext_deps = sum(
            1 for d in bundle.dependencies if d.source_type not in ("project", "embedded", "")
        )
        self.summary_lbl.setText(
            f"Project: {disc.project_name}   |   Root: {disc.root_dir}\n"
            f"Schematic sheets: {len(disc.schematic_sheets)}   |   Symbols: {syms}   |   "
            f"Footprints: {fps}   |   3D Models: {mdls}   |   External dependencies: {ext_deps}\n"
            f"Available custom/project libraries: {len(bundle.available_libraries)}   |   "
            f"Parse errors: {len(disc.parse_errors)}"
        )

        self.inv_table.blockSignals(True)
        self.inv_table.setRowCount(len(disc.inventory))
        for r, item in enumerate(disc.inventory):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(
                Qt.CheckState.Checked if item.include_in_export else Qt.CheckState.Unchecked
            )
            chk.setData(Qt.ItemDataRole.UserRole, r)
            self.inv_table.setItem(r, 0, chk)

            vals = [
                item.relative_path,
                item.file_type,
                item.role.value,
                str(item.size_bytes),
                item.parse_status if not item.integrity_problems else f"ERROR: {'; '.join(item.integrity_problems)}",
            ]
            for c, txt in enumerate(vals, start=1):
                cell = QTableWidgetItem(txt)
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.inv_table.setItem(r, c, cell)
        self.inv_table.blockSignals(False)
        self._update_selection_summary()

    def _on_include_all_clicked(self, checked: bool) -> None:
        if checked:
            self.set_all_included(True)
        else:
            self.include_required_only()

    def set_all_included(self, include: bool = True) -> None:
        if self._bundle is None:
            return
        for item in self._bundle.discovered.inventory:
            item.include_in_export = include
        self._sync_table_checks_from_inventory()
        self._notify_changed()

    def include_project_and_optional(self) -> None:
        if self._bundle is None:
            return
        for item in self._bundle.discovered.inventory:
            item.include_in_export = item.role in (FileRole.REQUIRED, FileRole.OPTIONAL)
        self._sync_table_checks_from_inventory()
        self._notify_changed()

    def include_required_only(self) -> None:
        if self._bundle is None:
            return
        for item in self._bundle.discovered.inventory:
            item.include_in_export = (item.role == FileRole.REQUIRED) or (
                item.belongs_to_project and item.file_type in ("dru", "wks", "jobset", "sim")
            )
        self._sync_table_checks_from_inventory()
        self._notify_changed()

    def _sync_table_checks_from_inventory(self) -> None:
        if self._bundle is None:
            return
        self.inv_table.blockSignals(True)
        for r, inv_item in enumerate(self._bundle.discovered.inventory):
            cell = self.inv_table.item(r, 0)
            if cell is not None:
                cell.setCheckState(
                    Qt.CheckState.Checked if inv_item.include_in_export else Qt.CheckState.Unchecked
                )
        self.inv_table.blockSignals(False)
        self._update_selection_summary()

    def _update_selection_summary(self) -> None:
        if self._bundle is None:
            self.inv_count_lbl.setText("Included: 0 / 0")
            self.include_all_chk.blockSignals(True)
            self.include_all_chk.setChecked(False)
            self.include_all_chk.blockSignals(False)
            return
        inv = self._bundle.discovered.inventory
        total = len(inv)
        inc = sum(1 for it in inv if it.include_in_export)
        self.inv_count_lbl.setText(f"Included: {inc} / {total}")
        self.include_all_chk.blockSignals(True)
        self.include_all_chk.setChecked(total > 0 and inc == total)
        self.include_all_chk.blockSignals(False)

    def _notify_changed(self) -> None:
        if self._on_changed is not None:
            self._on_changed()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._bundle is None or item.column() != 0:
            return
        idx = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(idx, int) and 0 <= idx < len(self._bundle.discovered.inventory):
            self._bundle.discovered.inventory[idx].include_in_export = (
                item.checkState() == Qt.CheckState.Checked
            )
            self._update_selection_summary()
            self._notify_changed()
