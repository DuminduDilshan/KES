"""Schematic Assistant UI page (spec §10)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_components import EmptyStateCard
from application.ui_helpers import make_card, make_page_header
from core.exceptions import KESError
from core.services.component_service import ComponentFilter, ComponentService
from core.services.schematic_service import SchematicService
from modules.component_manager.page import SvgPreviewWidget


class SchematicAssistantPage(QWidget):
    def __init__(self, ctx: ApplicationContext, navigate=None):
        super().__init__()
        self.ctx = ctx
        self.navigate = navigate
        self.comp_service = ComponentService(ctx.db)
        self.sch_service = SchematicService(ctx.db)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(
            make_page_header(
                "Schematic Assistant",
                "Inspect symbol pins, review schematic completeness, annotate safely and run grouped ERC diagnostics.",
            )
        )

        self.empty_proj_card = EmptyStateCard(
            "No KiCad Project Open",
            "Open a KiCad project to review schematic sheets, annotate references, or run KiCad ERC.",
            "Go to Projects",
        )
        self.empty_proj_card.action_clicked.connect(
            lambda: self.navigate("Projects") if self.navigate else None
        )
        self.empty_proj_card.setVisible(self.ctx.current_project is None)
        self.ctx.project_changed.connect(lambda p: self.empty_proj_card.setVisible(p is None))
        lay.addWidget(self.empty_proj_card)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_review_tab(), "Project Review & Annotation")
        self.tabs.addTab(self._build_erc_tab(), "ERC Diagnostics")
        self.tabs.addTab(self._build_symbol_tab(), "Symbol & Pin Inspector")
        lay.addWidget(self.tabs, 1)

        self.ctx.project_changed.connect(lambda _: self.refresh_review())
        self.refresh_review()
        self.refresh_symbols()

    # ------------------------------------------------- Tab 1: Project review
    def _build_review_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        bar = QHBoxLayout()
        ref_btn = QPushButton("Refresh Review")
        ref_btn.clicked.connect(self.refresh_review)
        self.ann_btn = QPushButton("Auto-Annotate Unnumbered Refs (Backed Up)")
        self.ann_btn.setObjectName("Primary")
        self.ann_btn.clicked.connect(self._annotate)
        blk_btn = QPushButton("Insert Circuit Block...")
        blk_btn.clicked.connect(lambda: self.navigate("Circuit Blocks") if self.navigate else None)
        self.undo_btn = QPushButton("Undo Last Operation")
        self.undo_btn.setEnabled(False)
        self.undo_btn.clicked.connect(self._undo)
        bar.addWidget(ref_btn)
        bar.addWidget(self.ann_btn)
        bar.addWidget(blk_btn)
        bar.addWidget(self.undo_btn)
        bar.addStretch()
        lay.addLayout(bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        scard, slay = make_card("Placed Schematic Symbols")
        self.placed_table = QTableWidget(0, 5)
        self.placed_table.setHorizontalHeaderLabels(["Sheet", "Ref", "Value", "Footprint", "MPN"])
        self.placed_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.placed_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        slay.addWidget(self.placed_table)
        split.addWidget(scard)

        wcard, wlay = make_card("Completeness Warnings")
        self.warn_box = QPlainTextEdit()
        self.warn_box.setReadOnly(True)
        wlay.addWidget(self.warn_box)
        split.addWidget(wcard)
        split.setSizes([640, 360])
        lay.addWidget(split, 1)
        return tab

    # -------------------------------------------------------- Tab 2: ERC run
    def _build_erc_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        bar = QHBoxLayout()
        self.erc_btn = QPushButton("Run KiCad ERC")
        self.erc_btn.setObjectName("Primary")
        self.erc_btn.clicked.connect(self.run_erc)
        self.erc_lbl = QLabel("No ERC run yet.")
        bar.addWidget(self.erc_btn)
        bar.addWidget(self.erc_lbl, 1)
        lay.addLayout(bar)

        self.erc_tree = QTreeWidget()
        self.erc_tree.setHeaderLabels(["Group / Violation", "Severity", "Count / Sheet", "Likely Cause / Items"])
        self.erc_tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.erc_tree, 1)
        return tab

    # ----------------------------------------------- Tab 3: Symbol inspector
    def _build_symbol_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        srow = QHBoxLayout()
        self.sym_search = QLineEdit()
        self.sym_search.setPlaceholderText("Search imported symbols...")
        self.sym_search.textChanged.connect(self.refresh_symbols)
        srow.addWidget(self.sym_search, 1)
        lay.addLayout(srow)

        split = QSplitter(Qt.Orientation.Horizontal)
        lcard, llay = make_card("Imported Symbols")
        self.sym_table = QTableWidget(0, 3)
        self.sym_table.setHorizontalHeaderLabels(["Part Number", "Symbol", "Footprint"])
        self.sym_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.sym_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.sym_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sym_table.itemSelectionChanged.connect(self._on_sym_select)
        llay.addWidget(self.sym_table)
        split.addWidget(lcard)

        rcard, rlay = make_card("Preview & Pin Electrical Types")
        self.sym_svg = SvgPreviewWidget("Select a symbol to preview")
        rlay.addWidget(self.sym_svg, 1)
        self.pin_table = QTableWidget(0, 3)
        self.pin_table.setHorizontalHeaderLabels(["Pin #", "Pin Name", "Electrical Type"])
        self.pin_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.pin_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        rlay.addWidget(self.pin_table, 1)
        split.addWidget(rcard)
        split.setSizes([420, 580])
        lay.addWidget(split, 1)
        return tab

    # ---------------------------------------------------------------- logic
    def refresh_review(self) -> None:
        proj = self.ctx.current_project
        enabled = proj is not None
        self.ann_btn.setEnabled(enabled)
        self.erc_btn.setEnabled(enabled)
        self.placed_table.setRowCount(0)
        if proj is None:
            self.warn_box.setPlainText("Open a KiCad project to review its schematics.")
            return
        rev = self.sch_service.review_project(proj)
        self.placed_table.setRowCount(len(rev.placed_symbols))
        for r, (sheet, sym) in enumerate(rev.placed_symbols):
            vals = [sheet, sym.reference, sym.value, sym.footprint or "(MISSING)", sym.part_number or "(unset)"]
            for c, txt in enumerate(vals):
                self.placed_table.setItem(r, c, QTableWidgetItem(txt))
        notes: list[str] = [f"Scanned {len(rev.sheets)} schematic sheet(s)."]
        if rev.unannotated_refs:
            notes.append(f"Unannotated refs ({len(rev.unannotated_refs)}): " + ", ".join(rev.unannotated_refs))
        if rev.duplicate_refs:
            notes.append("Duplicate refs: " + ", ".join(rev.duplicate_refs))
        if rev.missing_footprints:
            notes.append(f"Missing footprints ({len(rev.missing_footprints)}): " + ", ".join(rev.missing_footprints))
        if len(notes) == 1:
            notes.append("No missing footprints, duplicate designators or unannotated symbols found.")
        self.warn_box.setPlainText("\n\n".join(notes))

    def _annotate(self) -> None:
        if not self.ctx.current_project:
            return
        try:
            assigned, bzip = self.sch_service.annotate_project(self.ctx.current_project)
        except KESError as exc:
            QMessageBox.critical(self, "Annotation failed", str(exc))
            return
        self.undo_btn.setEnabled(True)
        self.refresh_review()
        QMessageBox.information(
            self,
            "Annotation complete",
            f"Annotated {len(assigned)} symbol(s).\nBackup saved: {bzip.name}",
        )

    def _undo(self) -> None:
        if not self.ctx.current_project:
            return
        try:
            restored = self.sch_service.undo_from_backup(self.ctx.current_project)
        except KESError as exc:
            QMessageBox.critical(self, "Undo failed", str(exc))
            return
        self.undo_btn.setEnabled(False)
        self.refresh_review()
        QMessageBox.information(self, "Restored", f"Restored {len(restored)} file(s) from backup.")

    def run_erc(self) -> None:
        if not self.ctx.current_project:
            return
        try:
            summary, grouped, _ = self.sch_service.run_erc(self.ctx.current_project, self.ctx.cli())
        except KESError as exc:
            QMessageBox.critical(self, "ERC failed", str(exc))
            return
        self.erc_lbl.setText(
            f"KiCad {summary.kicad_version} — {summary.error_count} error(s), {summary.warning_count} warning(s)"
        )
        self.erc_tree.clear()
        for g in grouped:
            parent = QTreeWidgetItem([g.vtype, g.severity.upper(), str(g.count), g.likely_cause])
            for v in g.violations:
                parent.addChild(
                    QTreeWidgetItem([v.description, v.severity, v.sheet, "; ".join(v.items)])
                )
            self.erc_tree.addTopLevelItem(parent)
            parent.setExpanded(True)
        if not grouped:
            self.erc_tree.addTopLevelItem(QTreeWidgetItem(["Clean ERC", "OK", "0", "0 violations reported."]))

    def refresh_symbols(self) -> None:
        rows = self.comp_service.search(ComponentFilter(query=self.sym_search.text()))
        self.sym_table.setRowCount(len(rows))
        for r, comp in enumerate(rows):
            vals = [comp.part_number, comp.symbol_name or "(none)", comp.footprint_name or "(MISSING)"]
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.ItemDataRole.UserRole, comp.id)
                self.sym_table.setItem(r, c, it)

    def _on_sym_select(self) -> None:
        items = self.sym_table.selectedItems()
        if not items:
            return
        detail = self.comp_service.get_detail(items[0].data(Qt.ItemDataRole.UserRole))
        pins, warnings = self.sch_service.inspect_component_pins(detail)
        self.pin_table.setRowCount(len(pins))
        for r, p in enumerate(pins):
            self.pin_table.setItem(r, 0, QTableWidgetItem(p.number))
            self.pin_table.setItem(r, 1, QTableWidgetItem(p.name))
            self.pin_table.setItem(r, 2, QTableWidgetItem(p.electrical_type))
        if self.ctx.kicad:
            try:
                svg = self.comp_service.render_symbol_svg(detail, self.ctx.cli())
                self.sym_svg.set_svg(svg, "; ".join(warnings) or "No symbol")
            except KESError:
                self.sym_svg.set_svg(None, "; ".join(warnings))
        else:
            self.sym_svg.set_svg(None, "; ".join(warnings) or "KiCad CLI not configured")
