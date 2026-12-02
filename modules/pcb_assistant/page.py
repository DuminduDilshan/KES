"""PCB Layout Assistant UI page (spec §12)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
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
from core.services.pcb_service import REVIEW_CHECKLIST, PCBService


class PCBAssistantPage(QWidget):
    def __init__(self, ctx: ApplicationContext, navigate=None):
        super().__init__()
        self.ctx = ctx
        self.navigate = navigate
        self.service = PCBService(ctx.db)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(
            make_page_header(
                "PCB Layout Assistant",
                "Inspect board dimensions, footprints, unrouted nets and DRC results without modifying the PCB.",
            )
        )

        self.empty_proj_card = EmptyStateCard(
            "No KiCad Project Open",
            "Open a KiCad project to inspect board layers, unrouted nets, or run DRC checks.",
            "Go to Projects",
        )
        self.empty_proj_card.action_clicked.connect(
            lambda: self.navigate("Projects") if self.navigate else None
        )
        self.empty_proj_card.setVisible(self.ctx.current_project is None)
        self.ctx.project_changed.connect(lambda p: self.empty_proj_card.setVisible(p is None))
        lay.addWidget(self.empty_proj_card)

        bar = QHBoxLayout()
        insp_btn = QPushButton("Refresh Board Inspection")
        insp_btn.clicked.connect(self.refresh)
        self.drc_btn = QPushButton("Run KiCad DRC")
        self.drc_btn.setObjectName("Primary")
        self.drc_btn.clicked.connect(self.run_drc)
        trace_btn = QPushButton("Open Trace Width Calculator")
        trace_btn.clicked.connect(lambda: self.navigate("Engineering Calculator") if self.navigate else None)
        bar.addWidget(insp_btn)
        bar.addWidget(self.drc_btn)
        bar.addWidget(trace_btn)
        bar.addStretch()
        lay.addLayout(bar)

        scard, slay = make_card("Board Summary")
        self.summary_lbl = QLabel("Open a project to inspect its PCB.")
        self.summary_lbl.setWordWrap(True)
        self.summary_lbl.setStyleSheet("background: transparent;")
        slay.addWidget(self.summary_lbl)
        lay.addWidget(scard)

        tabs = QTabWidget()

        # Tab 1: Footprints & Notes
        fp_tab = QSplitter(Qt.Orientation.Horizontal)
        fcard, flay = make_card("Placed Footprints")
        self.fp_table = QTableWidget(0, 6)
        self.fp_table.setHorizontalHeaderLabels(["Ref", "Value", "Footprint", "Layer", "Pads", "3D Model"])
        self.fp_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.fp_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        flay.addWidget(self.fp_table)
        fp_tab.addWidget(fcard)

        ncard, nlay = make_card("Functional Groups & Notes")
        self.notes_box = QPlainTextEdit()
        self.notes_box.setReadOnly(True)
        nlay.addWidget(self.notes_box)
        fp_tab.addWidget(ncard)
        fp_tab.setSizes([640, 360])
        tabs.addTab(fp_tab, "Footprints & Groups")

        # Tab 2: DRC & Unrouted
        drc_tab = QWidget()
        dlay = QVBoxLayout(drc_tab)
        self.drc_lbl = QLabel("No DRC run yet.")
        self.drc_tree = QTreeWidget()
        self.drc_tree.setHeaderLabels(["Category", "Severity", "Rule / Type", "Details"])
        self.drc_tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        dlay.addWidget(self.drc_lbl)
        dlay.addWidget(self.drc_tree, 1)
        tabs.addTab(drc_tab, "DRC & Unrouted Connections")

        # Tab 3: Review checklist
        chk_tab = QWidget()
        clay = QVBoxLayout(chk_tab)
        self.chk_list = QListWidget()
        for item_txt in REVIEW_CHECKLIST:
            it = QListWidgetItem(item_txt)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Unchecked)
            self.chk_list.addItem(it)
        clay.addWidget(self.chk_list)
        tabs.addTab(chk_tab, "Design Review Checklist")

        lay.addWidget(tabs, 1)

        self.ctx.project_changed.connect(lambda _: self.refresh())
        self.refresh()

    def refresh(self) -> None:
        proj = self.ctx.current_project
        self.fp_table.setRowCount(0)
        self.drc_btn.setEnabled(proj is not None and proj.board_file.is_file())
        if proj is None or not proj.board_file.is_file():
            self.summary_lbl.setText("No PCB loaded.")
            self.notes_box.setPlainText("")
            return
        info, groups, notes = self.service.inspect_project_board(proj)
        dims = f"{info.width_mm} x {info.height_mm} mm" if info.width_mm is not None else "(no Edge.Cuts)"
        self.summary_lbl.setText(
            f"Dimensions: {dims}  |  Thickness: {info.thickness_mm} mm  |  "
            f"Copper layers ({len(info.copper_layers)}): {', '.join(info.copper_layers)}\n"
            f"Footprints: {len(info.footprints)}  |  Nets: {info.net_count}  |  "
            f"Track/Arc segments: {info.track_count}  |  Vias: {info.via_count}  |  Zones: {info.zone_count}"
        )
        self.fp_table.setRowCount(len(info.footprints))
        for r, fp in enumerate(info.footprints):
            mdl = fp.models[0] if fp.models else "(none)"
            vals = [fp.reference, fp.value, fp.footprint_id, fp.layer, str(fp.pad_count), mdl]
            for c, txt in enumerate(vals):
                self.fp_table.setItem(r, c, QTableWidgetItem(txt))
        grp_lines = ["Functional groups:"] + [f"  {k}: {', '.join(v)}" for k, v in groups.items()]
        if notes:
            grp_lines += ["", "Review notes:"] + [f"  - {n}" for n in notes]
        self.notes_box.setPlainText("\n".join(grp_lines))

    def run_drc(self) -> None:
        if not self.ctx.current_project:
            return
        try:
            summary, _ = self.service.run_drc(self.ctx.current_project, self.ctx.cli())
        except KESError as exc:
            QMessageBox.critical(self, "DRC failed", str(exc))
            return
        self.drc_lbl.setText(
            f"KiCad {summary.kicad_version} — {summary.error_count} error(s), "
            f"{summary.warning_count} warning(s), {summary.unconnected_count} unconnected net(s), "
            f"{summary.parity_count} parity issue(s)"
        )
        self.drc_tree.clear()
        for e in summary.entries:
            self.drc_tree.addTopLevelItem(
                QTreeWidgetItem([e.category.upper(), e.severity.upper(), e.type, f"{e.description} — {'; '.join(e.items)}"])
            )
        if not summary.entries:
            self.drc_tree.addTopLevelItem(QTreeWidgetItem(["OK", "OK", "clean", "0 violations and 0 unrouted connections."]))
