"""Dashboard module: visual project workflow strip, quick actions & workspace status."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import (
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import func, select

from application.application_context import ApplicationContext
from application.ui_components import EmptyStateCard, StatusBadge, compute_project_workflow_state
from application.ui_helpers import make_card, make_page_header
from core.exceptions import KESError
from database.models import CircuitBlock, Component, ValidationReport
from integrations.kicad_project import create_new_project


class DashboardPage(QWidget):
    def __init__(self, ctx: ApplicationContext, navigate: Callable[[str], None]):
        super().__init__()
        self.ctx = ctx
        self.navigate = navigate

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)
        lay.addWidget(
            make_page_header(
                "Dashboard",
                "Guided engineering hub — follow each workflow stage from project setup to verified portable release.",
            )
        )

        # Prompt when no KiCad project is loaded yet
        self.empty_proj_banner = EmptyStateCard(
            "No KiCad Project Open",
            "Open an existing .kicad_pro or create a new scaffolded project to unlock schematic, PCB, BOM & portable export tools.",
            "Open KiCad Project...",
        )
        self.empty_proj_banner.action_clicked.connect(self.browse_project)
        lay.addWidget(self.empty_proj_banner)

        # Visual Workflow Strip (5 sequential stages)
        wf_card, wf_lay = make_card("Recommended Engineering Workflow")
        wf_grid = QGridLayout()
        wf_grid.setSpacing(10)
        stages = [
            ("1. Open / Setup", "Load or create a KiCad 10 project.", "Projects", "Open Projects"),
            ("2. Add Parts", "Import LCSC, Vendor ZIPs or local libs.", "Add Component", "Add Component"),
            ("3. Schematic & PCB", "Insert blocks, run ERC & inspect board.", "Schematic Assistant", "Review Schematic"),
            ("4. BOM & Mfg", "Check pricing, Gerbers, drills & rules.", "Manufacturing", "Manufacturing"),
            ("5. Portable Export", "Package standalone verified project ZIP.", "Portable Exporter", "Portable Export"),
        ]
        self._stage_badges: list[StatusBadge] = []
        for idx, (title, desc, target, cta) in enumerate(stages):
            sc, sl = make_card(title)
            badge = StatusBadge("Ready" if idx == 0 else "Step", "info" if idx == 0 else "neutral")
            self._stage_badges.append(badge)
            d_lbl = QLabel(desc)
            d_lbl.setWordWrap(True)
            d_lbl.setObjectName("PageSubtitle")
            d_lbl.setStyleSheet("background: transparent;")
            btn = QPushButton(cta)
            if idx == 1:
                btn.setObjectName("Primary")
            btn.clicked.connect(lambda _c=False, m=target: self.navigate(m))
            sl.addWidget(badge)
            sl.addWidget(d_lbl, 1)
            sl.addWidget(btn)
            wf_grid.addWidget(sc, 0, idx)
        wf_lay.addLayout(wf_grid)
        lay.addWidget(wf_card)

        top = QHBoxLayout()
        top.setSpacing(14)

        # KiCad status card
        kcard, klay = make_card("KiCad 10 CLI Integration")
        self.kicad_label = QLabel()
        self.kicad_label.setWordWrap(True)
        self.kicad_label.setStyleSheet("background: transparent;")
        klay.addWidget(self.kicad_label)
        kbtns = QHBoxLayout()
        detect_btn = QPushButton("Re-detect KiCad")
        detect_btn.clicked.connect(self.ctx.refresh_kicad)
        settings_btn = QPushButton("Configure...")
        settings_btn.clicked.connect(lambda: self.navigate("Settings"))
        kbtns.addWidget(detect_btn)
        kbtns.addWidget(settings_btn)
        kbtns.addStretch()
        klay.addLayout(kbtns)
        top.addWidget(kcard, 1)

        # Quick actions card (focused essentials)
        acard, alay = make_card("Quick Actions")
        open_btn = QPushButton("Open KiCad Project...")
        open_btn.setObjectName("Primary")
        open_btn.clicked.connect(self.browse_project)
        new_btn = QPushButton("Create New KiCad Project...")
        new_btn.clicked.connect(self.create_project_dialog)
        add_comp_btn = QPushButton("+ Add Component (LCSC / ZIP / Local)")
        add_comp_btn.clicked.connect(lambda: self.navigate("Add Component"))
        port_btn = QPushButton("Export Editable Portable Project...")
        port_btn.clicked.connect(lambda: self.navigate("Portable Exporter"))
        alay.addWidget(open_btn)
        alay.addWidget(new_btn)
        alay.addWidget(add_comp_btn)
        alay.addWidget(port_btn)
        alay.addStretch()
        top.addWidget(acard, 1)

        # Workspace metrics card
        mcard, mlay = make_card("Workspace Overview")
        self.metrics_lbl = QLabel()
        self.metrics_lbl.setWordWrap(True)
        self.metrics_lbl.setStyleSheet("background: transparent;")
        mlay.addWidget(self.metrics_lbl)
        rep_btn = QPushButton("View Validation & Backup Reports")
        rep_btn.clicked.connect(lambda: self.navigate("Reports"))
        mlay.addWidget(rep_btn)
        mlay.addStretch()
        top.addWidget(mcard, 1)

        lay.addLayout(top)

        # Recent projects card
        rcard, rlay = make_card("Recent Projects")
        self.recent_list = QListWidget()
        self.recent_list.itemActivated.connect(self._open_recent)
        rlay.addWidget(self.recent_list)
        lay.addWidget(rcard, 1)

        self.ctx.kicad_changed.connect(self._update_kicad)
        self.ctx.project_changed.connect(self._on_project_changed)
        self.ctx.status_message.connect(lambda _: self.refresh_metrics())
        self._update_kicad(self.ctx.kicad)
        self._on_project_changed(self.ctx.current_project)
        self.refresh_recent()
        self.refresh_metrics()

    def _on_project_changed(self, project) -> None:
        self.empty_proj_banner.setVisible(project is None)
        self._sync_workflow_badges()
        self.refresh_recent()

    def _sync_workflow_badges(self) -> None:
        wf = compute_project_workflow_state(self.ctx)
        if not wf["has_project"]:
            self._stage_badges[0].set_status("Start Here", "info")
            self._stage_badges[1].set_status(
                f"{wf['parts_count']} Parts" if wf["parts_count"] else "Add Parts",
                "success" if wf["parts_count"] else "neutral",
            )
            for b in self._stage_badges[2:]:
                b.set_status("Open Project First", "neutral")
            return

        self._stage_badges[0].set_status(wf["project_name"], "success")
        self._stage_badges[1].set_status(
            f"{wf['parts_count']} Parts" if wf["parts_count"] else "Ready",
            "success" if wf["parts_count"] else "info",
        )
        if wf["erc_status"] == "ok" and wf["drc_status"] == "ok":
            self._stage_badges[2].set_status("ERC & DRC OK", "success")
        elif wf["erc_status"] == "issues" or wf["drc_status"] == "issues":
            self._stage_badges[2].set_status("Issues Found", "warning")
        else:
            self._stage_badges[2].set_status("Checks Pending", "info")

        self._stage_badges[3].set_status(
            f"{wf['bom_count']} BOM Snap" if wf["bom_count"] else "Ready",
            "success" if wf["bom_count"] else "info",
        )
        exp = wf["export_status"]
        if exp != "missing":
            self._stage_badges[4].set_status(exp, "success" if "Portable" in exp else "warning")
        else:
            self._stage_badges[4].set_status("Not Exported", "info")

    def _update_kicad(self, inst) -> None:
        if inst is None:
            self.kicad_label.setText("Status: Not detected.\nConfigure the path to kicad-cli in Settings.")
        else:
            note = "Supported target" if inst.is_supported else "Non-target major version"
            self.kicad_label.setText(f"Status: Connected ({note})\nVersion: {inst.version}\nCLI: {inst.cli_path}")

    def refresh_recent(self) -> None:
        self.recent_list.clear()
        for p in self.ctx.settings.recent_projects:
            exists = Path(p).is_file()
            item = QListWidgetItem(p if exists else f"{p}  (missing)")
            item.setData(256, p)
            self.recent_list.addItem(item)
        self.refresh_metrics()

    def refresh_metrics(self) -> None:
        with self.ctx.db.session() as s:
            comps = s.execute(select(func.count(Component.id))).scalar_one()
            blocks = s.execute(select(func.count(CircuitBlock.id))).scalar_one()
            reps = s.execute(select(func.count(ValidationReport.id))).scalar_one()
        self.metrics_lbl.setText(
            f"Imported components: {comps}\n"
            f"Reusable circuit blocks: {blocks}\n"
            f"Validation & backup records: {reps}"
        )

    def create_project_dialog(self) -> None:
        parent_dir = QFileDialog.getExistingDirectory(self, "Select Parent Folder for New Project", "")
        if not parent_dir:
            return
        name, ok = QInputDialog.getText(self, "New KiCad Project", "Project name:")
        if not ok or not name.strip():
            return
        try:
            proj = create_new_project(parent_dir, name)
            self.ctx.open_project(proj.project_file)
            self.navigate("Projects")
        except KESError as exc:
            QMessageBox.critical(self, "Could not create project", str(exc))

    def browse_project(self) -> None:
        start = self.ctx.settings.last_open_dir or str(Path.home())
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Open KiCad Project", start, "KiCad Project (*.kicad_pro)"
        )
        if file_path:
            self._open_path(file_path)

    def _open_recent(self, item: QListWidgetItem) -> None:
        self._open_path(item.data(256))

    def _open_path(self, path: str) -> None:
        try:
            self.ctx.open_project(path)
            self.navigate("Projects")
        except KESError as exc:
            QMessageBox.critical(self, "Could not open project", str(exc))
