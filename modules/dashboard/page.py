"""Dashboard module: quick project access and KiCad status."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_helpers import make_card, make_page_header
from core.exceptions import KESError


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
                "Complement KiCad workflows for libraries, circuit blocks, checks and outputs.",
            )
        )

        top = QHBoxLayout()
        top.setSpacing(14)

        # KiCad status card
        kcard, klay = make_card("KiCad Integration")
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

        # Quick actions card
        acard, alay = make_card("Quick Actions")
        open_btn = QPushButton("Open KiCad Project...")
        open_btn.setObjectName("Primary")
        open_btn.clicked.connect(self.browse_project)
        comp_btn = QPushButton("Component Library Manager")
        comp_btn.clicked.connect(lambda: self.navigate("Components"))
        proj_btn = QPushButton("Inspect Current Project")
        proj_btn.clicked.connect(lambda: self.navigate("Projects"))
        alay.addWidget(open_btn)
        alay.addWidget(comp_btn)
        alay.addWidget(proj_btn)
        alay.addStretch()
        top.addWidget(acard, 1)

        lay.addLayout(top)

        # Recent projects card
        rcard, rlay = make_card("Recent Projects")
        self.recent_list = QListWidget()
        self.recent_list.itemActivated.connect(self._open_recent)
        rlay.addWidget(self.recent_list)
        lay.addWidget(rcard, 1)

        self.ctx.kicad_changed.connect(self._update_kicad)
        self.ctx.project_changed.connect(lambda _: self.refresh_recent())
        self._update_kicad(self.ctx.kicad)
        self.refresh_recent()

    def _update_kicad(self, inst) -> None:
        if inst is None:
            self.kicad_label.setText(
                "Status: Not detected.\nConfigure the path to kicad-cli in Settings."
            )
        else:
            note = "Supported target" if inst.is_supported else "Non-target major version"
            self.kicad_label.setText(
                f"Status: Connected ({note})\nVersion: {inst.version}\nCLI: {inst.cli_path}"
            )

    def refresh_recent(self) -> None:
        self.recent_list.clear()
        for p in self.ctx.settings.recent_projects:
            exists = Path(p).is_file()
            item = QListWidgetItem(p if exists else f"{p}  (missing)")
            item.setData(256, p)
            self.recent_list.addItem(item)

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
