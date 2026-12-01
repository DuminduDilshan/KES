"""Page 4 — Issue Dashboard with severity filters, detail inspector & resolution workflow (§6, §7 & §13)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_helpers import make_card
from modules.project_dependency_manager.models import (
    AnalysisBundle,
    IssueCategory,
    IssueSeverity,
)
from modules.project_dependency_manager.ui.resolution_dialog import IssueResolutionDialog


class IssueDashboardSubPage(QWidget):
    def __init__(
        self,
        ctx: ApplicationContext,
        on_add_search_dir: Callable[[Path], None],
        on_rerun: Callable[[], None],
        on_changed: Callable[[], None],
    ):
        super().__init__()
        self.ctx = ctx
        self.on_add_search_dir = on_add_search_dir
        self.on_rerun = on_rerun
        self.on_changed = on_changed
        self._bundle: AnalysisBundle | None = None

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        self.counts_lbl = QLabel("No issues loaded.")
        self.counts_lbl.setStyleSheet("font-weight: 600;")
        lay.addWidget(self.counts_lbl)

        frow = QHBoxLayout()
        self.sev_combo = QComboBox()
        self.sev_combo.addItem("All Severities", "")
        for sv in IssueSeverity:
            self.sev_combo.addItem(sv.value, sv.value)
        self.sev_combo.currentIndexChanged.connect(self.refresh)

        self.cat_combo = QComboBox()
        self.cat_combo.addItem("All Categories", "")
        for ct in IssueCategory:
            self.cat_combo.addItem(ct.value, ct.value)
        self.cat_combo.currentIndexChanged.connect(self.refresh)

        self.blocking_chk = QCheckBox("Export-blocking only")
        self.blocking_chk.toggled.connect(self.refresh)

        add_dir_btn = QPushButton("Add Search Directory...")
        add_dir_btn.clicked.connect(self._pick_search_dir)
        rerun_btn = QPushButton("Re-run Analysis")
        rerun_btn.clicked.connect(self.on_rerun)

        frow.addWidget(self.sev_combo)
        frow.addWidget(self.cat_combo)
        frow.addWidget(self.blocking_chk)
        frow.addStretch()
        frow.addWidget(add_dir_btn)
        frow.addWidget(rerun_btn)
        lay.addLayout(frow)

        split = QSplitter(Qt.Orientation.Horizontal)

        tcard, tlay = make_card("Detected Issues")
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["ID", "Severity", "Category", "Blocking", "Status", "Title"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._on_select)
        tlay.addWidget(self.table)
        split.addWidget(tcard)

        dcard, dlay = make_card("Issue Details & Resolution")
        self.detail_box = QPlainTextEdit()
        self.detail_box.setReadOnly(True)
        dlay.addWidget(self.detail_box, 1)

        self.resolve_btn = QPushButton("Resolve / Ignore Issue...")
        self.resolve_btn.setObjectName("Primary")
        self.resolve_btn.setEnabled(False)
        self.resolve_btn.clicked.connect(self._open_resolve_dialog)
        dlay.addWidget(self.resolve_btn)
        split.addWidget(dcard)
        split.setSizes([640, 380])
        lay.addWidget(split, 1)

    def load_bundle(self, bundle: AnalysisBundle) -> None:
        self._bundle = bundle
        self.refresh()

    def refresh(self) -> None:
        self.table.setRowCount(0)
        self.detail_box.clear()
        self.resolve_btn.setEnabled(False)
        if self._bundle is None:
            return

        c_crit = sum(1 for i in self._bundle.issues if i.severity == IssueSeverity.CRITICAL and i.status == "open")
        c_high = sum(1 for i in self._bundle.issues if i.severity == IssueSeverity.HIGH and i.status == "open")
        c_med = sum(1 for i in self._bundle.issues if i.severity == IssueSeverity.MEDIUM and i.status == "open")
        c_low = sum(1 for i in self._bundle.issues if i.severity == IssueSeverity.LOW and i.status == "open")
        c_res = sum(1 for i in self._bundle.issues if i.status in ("resolved", "ignored"))
        self.counts_lbl.setText(
            f"Critical: {c_crit}   |   High: {c_high}   |   Medium: {c_med}   |   Low: {c_low}   |   Resolved/Ignored: {c_res}"
        )

        want_sv = self.sev_combo.currentData() or ""
        want_ct = self.cat_combo.currentData() or ""
        only_blk = self.blocking_chk.isChecked()

        rows = [
            i
            for i in self._bundle.issues
            if (not want_sv or i.severity.value == want_sv)
            and (not want_ct or i.category.value == want_ct)
            and (not only_blk or i.blocks_export)
        ]

        self.table.setRowCount(len(rows))
        for r, iss in enumerate(rows):
            vals = [
                iss.issue_id,
                iss.severity.value,
                iss.category.value,
                "Yes" if iss.blocks_export else "No",
                iss.status,
                iss.title,
            ]
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.ItemDataRole.UserRole, iss.issue_id)
                self.table.setItem(r, c, it)

    def _selected_issue(self):
        if self._bundle is None:
            return None
        items = self.table.selectedItems()
        if not items:
            return None
        iid = items[0].data(Qt.ItemDataRole.UserRole)
        return next((i for i in self._bundle.issues if i.issue_id == iid), None)

    def _on_select(self) -> None:
        iss = self._selected_issue()
        self.resolve_btn.setEnabled(iss is not None)
        if iss is None:
            return
        hist = "\n".join(f"  * [{h.timestamp}] {h.action}: {h.chosen_path} ({h.reason})" for h in iss.history) or "  (none)"
        self.detail_box.setPlainText(
            f"ID:               {iss.issue_id}\n"
            f"Severity:         {iss.severity.value}   (Blocks export: {'Yes' if iss.blocks_export else 'No'})\n"
            f"Category:         {iss.category.value}\n"
            f"Affected File:    {iss.affected_file or '—'}\n"
            f"Component Ref(s): {iss.component_ref or '—'}\n"
            f"Original Path:    {iss.original_path or '—'}\n"
            f"Suggested Action: {iss.suggested_action}\n\n"
            f"Description:\n{iss.description}\n\n"
            f"Resolution History:\n{hist}"
        )

    def _open_resolve_dialog(self) -> None:
        iss = self._selected_issue()
        if iss is None or self._bundle is None:
            return
        dlg = IssueResolutionDialog(self._bundle, iss, db=self.ctx.db, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.refresh()
            self.on_changed()

    def _pick_search_dir(self) -> None:
        p = QFileDialog.getExistingDirectory(self, "Select Additional Library/Model Search Directory", "")
        if p:
            self.on_add_search_dir(Path(p))
