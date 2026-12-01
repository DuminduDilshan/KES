"""Page 2 — Project Overview & interactive File Inventory table (§13)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application.ui_helpers import make_card
from modules.project_dependency_manager.models import AnalysisBundle, DependencyKind


class AnalysisOverviewSubPage(QWidget):
    def __init__(self):
        super().__init__()
        self._bundle: AnalysisBundle | None = None

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        scard, slay = make_card("Project Overview")
        self.summary_lbl = QLabel("Run project analysis on Step 1 to populate overview.")
        self.summary_lbl.setWordWrap(True)
        self.summary_lbl.setStyleSheet("background: transparent;")
        slay.addWidget(self.summary_lbl)
        lay.addWidget(scard)

        fcard, flay = make_card("Discovered File Inventory (toggle Include to add/exclude optional files)")
        self.inv_table = QTableWidget(0, 6)
        self.inv_table.setHorizontalHeaderLabels(
            ["Include", "Relative Path", "Type", "Role", "Size (B)", "Parse Status"]
        )
        self.inv_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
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

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._bundle is None or item.column() != 0:
            return
        idx = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(idx, int) and 0 <= idx < len(self._bundle.discovered.inventory):
            self._bundle.discovered.inventory[idx].include_in_export = (
                item.checkState() == Qt.CheckState.Checked
            )
