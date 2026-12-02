"""Main KES Project Dependency Manager & Portable Exporter module page (§13)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QTabWidget, QVBoxLayout, QWidget

from application.application_context import ApplicationContext
from application.ui_helpers import make_page_header
from core.exceptions import KESError
from modules.project_dependency_manager.analyzers.project_analyzer import AmbiguousProjectError
from modules.project_dependency_manager.pipeline import (
    PortablePipelineSession,
    analyze_project_dependencies,
)
from modules.project_dependency_manager.ui.analysis_page import AnalysisOverviewSubPage
from modules.project_dependency_manager.ui.dependency_table import DependencyTableSubPage
from modules.project_dependency_manager.ui.export_page import ExportAndValidationSubPage
from modules.project_dependency_manager.ui.import_page import ImportProjectSubPage
from modules.project_dependency_manager.ui.issue_dashboard import IssueDashboardSubPage


class PortableExporterPage(QWidget):
    def __init__(self, ctx: ApplicationContext):
        super().__init__()
        self.ctx = ctx
        self.session: PortablePipelineSession | None = None
        self._extra_dirs: list[Path] = []
        self._last_input: tuple[Path, Path | None] | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(
            make_page_header(
                "Project Dependency Manager & Portable Exporter",
                "Analyse schematic/PCB/3D dependencies, resolve issues with full audit trail, and export a 100% editable standalone KiCad project.",
            )
        )

        self.tabs = QTabWidget()
        self.import_sub = ImportProjectSubPage(ctx, self.run_analysis)
        self.overview_sub = AnalysisOverviewSubPage(on_changed=lambda: self.export_sub.refresh_preview())
        self.deps_sub = DependencyTableSubPage(on_changed=lambda: self.export_sub.refresh_preview())
        self.issues_sub = IssueDashboardSubPage(
            ctx,
            on_add_search_dir=self._add_search_dir,
            on_rerun=self._rerun_last,
            on_changed=self._sync_views_after_resolution,
        )
        self.export_sub = ExportAndValidationSubPage(
            ctx, get_selected_available=self.deps_sub.selected_available_nicknames
        )

        self.tabs.addTab(self.import_sub, "1. Import Project")
        self.tabs.addTab(self.overview_sub, "2. Project Overview")
        self.tabs.addTab(self.deps_sub, "3. Dependencies & Libraries")
        self.tabs.addTab(self.issues_sub, "4. Issues & Resolution")
        self.tabs.addTab(self.export_sub, "5. Export & Validation")
        self.tabs.currentChanged.connect(lambda _: self._sync_views_after_resolution())
        lay.addWidget(self.tabs, 1)

    def run_analysis(self, input_path: Path, selected_project: Path | None = None) -> None:
        if self.session is not None:
            self.session.cleanup()
            self.session = None

        cli = None
        if self.ctx.kicad is not None:
            try:
                cli = self.ctx.cli()
            except KESError:
                cli = None

        custom_dirs = [Path(p) for p in self.ctx.settings.custom_library_dirs if p]
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            session = analyze_project_dependencies(
                input_path,
                selected_project_file=selected_project,
                db=self.ctx.db,
                cli=cli,
                custom_library_dirs=custom_dirs,
                extra_search_dirs=self._extra_dirs,
                extra_env_vars=self.ctx.settings.extra_env_vars,
            )
        except AmbiguousProjectError as exc:
            QApplication.restoreOverrideCursor()
            self.import_sub.set_candidates(exc.candidates)
            QMessageBox.information(
                self,
                "Multiple projects detected",
                "Multiple .kicad_pro files were found. Choose the intended project from the dropdown and click Analyse again.",
            )
            return
        except KESError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Analysis failed", str(exc))
            return
        finally:
            while QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()

        self._last_input = (input_path, selected_project)
        self.session = session
        self._populate_all()
        self.tabs.setCurrentWidget(self.overview_sub)

    def _populate_all(self) -> None:
        if self.session is None:
            return
        self.overview_sub.load_bundle(self.session.bundle)
        self.deps_sub.load_bundle(self.session.bundle)
        self.issues_sub.load_bundle(self.session.bundle)
        self.export_sub.load_session(self.session)

    def _sync_views_after_resolution(self) -> None:
        if self.session is None:
            return
        self.deps_sub.refresh()
        self.export_sub.refresh_preview()

    def _add_search_dir(self, directory: Path) -> None:
        if directory not in self._extra_dirs:
            self._extra_dirs.append(directory)
        self._rerun_last()

    def _rerun_last(self) -> None:
        if self._last_input is not None:
            self.run_analysis(self._last_input[0], self._last_input[1])
