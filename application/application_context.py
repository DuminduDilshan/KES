"""Shared application state passed to modules (no globals in UI widgets)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from sqlalchemy import select

from application.settings import SettingsManager
from core.exceptions import KiCadNotFoundError
from core.logging_config import get_logger
from database.database import Database
from database.models import Project, ValidationReport
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_project import KiCadProject, backup_project, load_project
from integrations.kicad_version import KiCadInstallation, detect_kicad

log = get_logger("context")


class ApplicationContext(QObject):
    project_changed = Signal(object)  # KiCadProject | None
    kicad_changed = Signal(object)  # KiCadInstallation | None
    theme_changed = Signal(str)
    status_message = Signal(str)

    def __init__(self, settings: SettingsManager | None = None, database: Database | None = None):
        super().__init__()
        self.settings_mgr = settings or SettingsManager()
        self.db = database or Database()
        self.db.migrate()
        self.kicad: KiCadInstallation | None = None
        self.current_project: KiCadProject | None = None

    @property
    def settings(self):
        return self.settings_mgr.settings

    # ------------------------------------------------------------------ KiCad
    def refresh_kicad(self) -> KiCadInstallation | None:
        try:
            self.kicad = detect_kicad(self.settings.kicad_cli_path)
        except KiCadNotFoundError as exc:
            log.warning("%s", exc)
            self.kicad = None
        self.kicad_changed.emit(self.kicad)
        return self.kicad

    def cli(self) -> KiCadCLI:
        if not self.kicad:
            self.refresh_kicad()
        if not self.kicad:
            raise KiCadNotFoundError("KiCad CLI is not configured or detected")
        return KiCadCLI(self.kicad.cli_path)

    # --------------------------------------------------------------- projects
    def open_project(self, project_file: str | Path) -> KiCadProject:
        project = load_project(project_file)
        self.current_project = project
        self.settings.add_recent_project(project.project_file)
        self.settings.last_open_dir = str(project.directory)
        self.settings_mgr.save()
        with self.db.session() as s:
            rec = s.execute(
                select(Project).where(Project.project_file == str(project.project_file))
            ).scalar_one_or_none()
            now = datetime.now(timezone.utc)
            if rec is None:
                s.add(
                    Project(
                        name=project.name,
                        project_file=str(project.project_file),
                        kicad_version=self.kicad.version if self.kicad else None,
                        last_opened_at=now,
                    )
                )
            else:
                rec.last_opened_at = now
        self.project_changed.emit(project)
        self.status_message.emit(f"Opened project {project.name}")
        return project

    def backup_current_project(self, label: str = "manual") -> Path:
        if not self.current_project:
            raise RuntimeError("No project is currently open")
        dest = backup_project(self.current_project, label=label)
        with self.db.session() as s:
            proj = s.execute(
                select(Project).where(Project.project_file == str(self.current_project.project_file))
            ).scalar_one_or_none()
            if proj:
                s.add(
                    ValidationReport(
                        project_id=proj.id,
                        report_type="backup",
                        status="ok",
                        summary=f"Backup created ({label})",
                        report_path=str(dest),
                    )
                )
        self.status_message.emit(f"Backup saved: {dest.name}")
        return dest

    def set_theme(self, theme: str) -> None:
        self.settings.theme = "light" if theme == "light" else "dark"
        self.settings_mgr.save()
        self.theme_changed.emit(self.settings.theme)

    def shutdown(self) -> None:
        self.settings_mgr.save()
        self.db.close()
