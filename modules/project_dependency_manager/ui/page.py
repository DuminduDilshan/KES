"""Main KES Project Dependency Manager & Portable Exporter module page (§13)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_components import CallableWorker, StatusBadge, WorkflowStepper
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
        self._quick_target_idx: int = 4

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(10)
        lay.addWidget(
            make_page_header(
                "Project Dependency Manager & Portable Exporter",
                "Analyse schematic/PCB/3D dependencies, resolve issues with full audit trail, and export a 100% editable standalone KiCad project.",
            )
        )

        # Guided Stepper + Fast-Path Status Banner
        self.stepper = WorkflowStepper(["Select Project", "Overview", "Dependencies", "Issues", "Export"])
        lay.addWidget(self.stepper)

        banner = QFrame()
        banner.setObjectName("Card")
        blay = QHBoxLayout(banner)
        blay.setContentsMargins(12, 8, 12, 8)
        blay.setSpacing(10)
        self.flow_badge = StatusBadge("Waiting for Scan", "neutral")
        self.flow_lbl = QLabel("Select a project or click Scan Open Project to inspect dependencies.")
        self.flow_lbl.setWordWrap(True)
        self.flow_lbl.setStyleSheet("background: transparent;")
        self.flow_action_btn = QPushButton("Jump to Export →")
        self.flow_action_btn.setObjectName("Primary")
        self.flow_action_btn.setVisible(False)
        self.flow_action_btn.clicked.connect(lambda: self.tabs.setCurrentIndex(self._quick_target_idx))
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(140)
        self.progress.setMaximumHeight(12)
        self.progress.setVisible(False)
        blay.addWidget(self.flow_badge)
        blay.addWidget(self.flow_lbl, 1)
        blay.addWidget(self.progress)
        blay.addWidget(self.flow_action_btn)
        lay.addWidget(banner)
        self._analysis_worker: CallableWorker | None = None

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

        self.stepper.step_clicked.connect(self.tabs.setCurrentIndex)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        lay.addWidget(self.tabs, 1)

        self.ctx.project_changed.connect(self._sync_active_project)
        self._sync_active_project(self.ctx.current_project)

    def _sync_active_project(self, project) -> None:
        if project is not None:
            self.import_sub.set_input_path(project.project_file)

    def _on_tab_changed(self, idx: int) -> None:
        self.stepper.set_current_step(idx)
        self._sync_views_after_resolution()

    def _update_flow_banner(self) -> None:
        if self.session is None:
            self.flow_badge.set_status("Waiting for Scan", "neutral")
            self.flow_lbl.setText("Select a project or click Analyse to inspect dependencies.")
            self.flow_action_btn.setVisible(False)
            return
        blocking = sum(1 for i in self.session.bundle.issues if i.status == "open" and i.blocks_export)
        warnings = sum(1 for i in self.session.bundle.issues if i.status == "open" and not i.blocks_export)
        if blocking == 0:
            self.flow_badge.set_status("Ready to Export", "success")
            self.flow_lbl.setText(
                f"0 blocking issues ({warnings} warning(s)). Ready for standalone portable export."
            )
            self._quick_target_idx = 4
            self.flow_action_btn.setText("Jump to Export →")
            self.flow_action_btn.setVisible(True)
        else:
            self.flow_badge.set_status(f"{blocking} Blocking Issue(s)", "warning")
            self.flow_lbl.setText(
                f"Resolve {blocking} blocking issue(s) on Step 4 before exporting a complete portable archive."
            )
            self._quick_target_idx = 3
            self.flow_action_btn.setText(f"Resolve {blocking} Issue(s) →")
            self.flow_action_btn.setVisible(True)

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
        self._update_flow_banner()
        self.tabs.setCurrentWidget(self.overview_sub)

    def run_analysis_async(self, input_path: Path, selected_project: Path | None = None) -> None:
        """Non-blocking background variant using CallableWorker for large multi-sheet projects."""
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
        self.progress.setVisible(True)
        self.flow_badge.set_status("Scanning...", "info")
        self.flow_lbl.setText(f"Analyzing {input_path.name} in background...")

        def _task() -> PortablePipelineSession:
            return analyze_project_dependencies(
                input_path,
                selected_project_file=selected_project,
                db=self.ctx.db,
                cli=cli,
                custom_library_dirs=custom_dirs,
                extra_search_dirs=self._extra_dirs,
                extra_env_vars=self.ctx.settings.extra_env_vars,
            )

        w = CallableWorker(_task, parent=self)
        self._analysis_worker = w

        def _ok(sess: PortablePipelineSession) -> None:
            self._analysis_worker = None
            self.progress.setVisible(False)
            self._last_input = (input_path, selected_project)
            self.session = sess
            self._populate_all()
            self._update_flow_banner()
            self.tabs.setCurrentWidget(self.overview_sub)

        def _fail(err: str) -> None:
            self._analysis_worker = None
            self.progress.setVisible(False)
            self._update_flow_banner()
            QMessageBox.critical(self, "Analysis failed", err)

        w.finished_ok.connect(_ok)
        w.failed.connect(_fail)
        w.start()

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
        self._update_flow_banner()

    def _add_search_dir(self, directory: Path) -> None:
        if directory not in self._extra_dirs:
            self._extra_dirs.append(directory)
        self._rerun_last()

    def _rerun_last(self) -> None:
        if self._last_input is not None:
            self.run_analysis(self._last_input[0], self._last_input[1])
