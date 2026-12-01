"""Projects module: inspect files, validate, back up and open in KiCad."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_helpers import make_card, make_page_header
from core.exceptions import KESError
from integrations.kicad_project import KiCadProject, open_in_kicad


class ProjectsPage(QWidget):
    def __init__(self, ctx: ApplicationContext, navigate: Callable[[str], None] | None = None):
        super().__init__()
        self.ctx = ctx
        self._navigate = navigate

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)
        lay.addWidget(
            make_page_header(
                "Projects",
                "Inspect project structure, create timestamped backups and launch KiCad.",
            )
        )

        bar = QHBoxLayout()
        open_btn = QPushButton("Open Project...")
        open_btn.setObjectName("Primary")
        open_btn.clicked.connect(self.browse_project)
        self.backup_btn = QPushButton("Create Backup")
        self.backup_btn.clicked.connect(self.create_backup)
        self.kicad_btn = QPushButton("Open in KiCad")
        self.kicad_btn.clicked.connect(self.launch_kicad)
        self.portable_btn = QPushButton("Export Portable Project...")
        self.portable_btn.clicked.connect(self._open_portable_exporter)
        bar.addWidget(open_btn)
        bar.addWidget(self.backup_btn)
        bar.addWidget(self.kicad_btn)
        bar.addWidget(self.portable_btn)
        bar.addStretch()
        lay.addLayout(bar)

        scard, slay = make_card("Selected Project")
        self.summary_label = QLabel("No project open.")
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet("background: transparent;")
        slay.addWidget(self.summary_label)
        lay.addWidget(scard)

        mid = QHBoxLayout()
        mid.setSpacing(12)

        fcard, flay = make_card("Project Files")
        self.files_tree = QTreeWidget()
        self.files_tree.setHeaderLabels(["Relative Path", "Size (bytes)"])
        flay.addWidget(self.files_tree)
        mid.addWidget(fcard, 2)

        vcard, vlay = make_card("Validation Notes")
        self.issues_tree = QTreeWidget()
        self.issues_tree.setHeaderLabels(["Severity", "Message"])
        vlay.addWidget(self.issues_tree)
        mid.addWidget(vcard, 1)

        lay.addLayout(mid, 1)

        self.ctx.project_changed.connect(self.set_project)
        self.set_project(self.ctx.current_project)

    def browse_project(self) -> None:
        start = self.ctx.settings.last_open_dir or str(Path.home())
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Open KiCad Project", start, "KiCad Project (*.kicad_pro)"
        )
        if not file_path:
            return
        try:
            self.ctx.open_project(file_path)
        except KESError as exc:
            QMessageBox.critical(self, "Could not open project", str(exc))

    def set_project(self, project: KiCadProject | None) -> None:
        self.files_tree.clear()
        self.issues_tree.clear()
        enabled = project is not None
        self.backup_btn.setEnabled(enabled)
        self.kicad_btn.setEnabled(enabled)
        self.portable_btn.setEnabled(enabled and self._navigate is not None)
        if project is None:
            self.summary_label.setText("No project open.")
            return
        self.summary_label.setText(
            f"Name: {project.name}\nFile: {project.project_file}\n"
            f"Directory: {project.directory}  (opened read-only)"
        )
        for f in project.related_files():
            rel = f.relative_to(project.directory).as_posix()
            self.files_tree.addTopLevelItem(QTreeWidgetItem([rel, str(f.stat().st_size)]))
        for issue in project.issues:
            self.issues_tree.addTopLevelItem(QTreeWidgetItem([issue.severity.upper(), issue.message]))
        if not project.issues:
            self.issues_tree.addTopLevelItem(QTreeWidgetItem(["OK", "All expected files present"]))

    def create_backup(self) -> None:
        try:
            dest = self.ctx.backup_current_project("manual")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Backup failed", str(exc))
        else:
            QMessageBox.information(self, "Backup created", f"Saved to:\n{dest}")

    def launch_kicad(self) -> None:
        if not self.ctx.current_project:
            return
        try:
            gui = self.ctx.kicad.gui_path if self.ctx.kicad else None
            open_in_kicad(self.ctx.current_project, gui)
        except KESError as exc:
            QMessageBox.critical(self, "Cannot launch KiCad", str(exc))

    def _open_portable_exporter(self) -> None:
        if self._navigate is not None:
            self._navigate("Portable Exporter")
