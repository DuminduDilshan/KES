"""Universal ZIP Component Importer main page & dialog wrapper (KES v2.2)."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_components import AdvancedDrawer, WorkflowStepper
from application.ui_helpers import make_card, make_page_header
from core import paths
from integrations.kicad_cli import KiCadCLI
from modules.universal_zip_importer.import_worker import (
    BulkZipWorker,
    ZipAnalyzeWorker,
    ZipConvertWorker,
    ZipInstallWorker,
)
from modules.universal_zip_importer.models import (
    CompatibilityClass,
    ComponentSelection,
    ImportScope,
    ZipImportSummary,
    ZipImportTarget,
    ZipValidationReport,
)
from modules.universal_zip_importer.ui.compatibility_report import CompatibilityReportWidget
from modules.universal_zip_importer.ui.component_preview import ComponentPreviewWidget
from modules.universal_zip_importer.ui.destination_selector import DestinationSelectorWidget
from modules.universal_zip_importer.ui.file_analysis_view import FileAnalysisView
from modules.universal_zip_importer.ui.import_summary import ImportSummaryWidget
from modules.universal_zip_importer.ui.naming_editor import NamingEditorWidget
from modules.universal_zip_importer.zip_importer_controller import (
    BatchImportResult,
    PreparedZipStaging,
    UniversalZipImporterController,
    ZipAnalysisSession,
)

_STAGE_TITLES = [
    "1. Archive & Compatibility",
    "2. Select & Preview",
    "3. Naming & Metadata",
    "4. Destination & Validate",
    "5. Import Summary",
]


def _wrap_scroll(widget: QWidget) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(widget)
    return scroll


class UniversalZipImporterPage(QWidget):
    """Multi-stage interactive Universal ZIP Component Importer + Bulk & History tabs."""

    def __init__(self, ctx: ApplicationContext, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self._cli_cache: KiCadCLI | None = None
        self.controller = UniversalZipImporterController(ctx.db, ctx.settings, cli=self._safe_cli())
        self._session: ZipAnalysisSession | None = None
        self._prepared: PreparedZipStaging | None = None
        self._last_validation: ZipValidationReport | None = None
        self._active_worker: object | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(10)
        root.addWidget(
            make_page_header(
                "Universal ZIP Component Importer",
                "Import KiCad component archives from any vendor safely with preview, editable naming, validation & atomic install.",
            )
        )

        # Always-visible top control bar (matching v2.1 UX fix)
        top_card, top_lay = make_card()
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(QLabel("ZIP Archive:"))
        self.zip_edit = QLineEdit()
        self.zip_edit.setPlaceholderText("Select a vendor component .zip archive...")
        self.select_zip_btn = QPushButton("Select ZIP...")
        self.select_zip_btn.clicked.connect(lambda: self.choose_zip_file())
        self.analyze_btn = QPushButton("Analyze")
        self.analyze_btn.setObjectName("Primary")
        self.analyze_btn.clicked.connect(lambda: self.start_analysis())
        self.validate_btn = QPushButton("Validate")
        self.validate_btn.setEnabled(False)
        self.validate_btn.clicked.connect(lambda: self.run_validation())
        self.import_btn = QPushButton("Import")
        self.import_btn.setObjectName("Primary")
        self.import_btn.setEnabled(False)
        self.import_btn.clicked.connect(lambda: self.start_install())
        self.reset_btn = QPushButton("Reset")
        self.reset_btn.clicked.connect(lambda: self.reset_workflow())

        bar.addWidget(self.zip_edit, 1)
        bar.addWidget(self.select_zip_btn)
        bar.addWidget(self.analyze_btn)
        bar.addWidget(self.validate_btn)
        bar.addWidget(self.import_btn)
        bar.addWidget(self.reset_btn)
        top_lay.addLayout(bar)

        status_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumHeight(14)
        self.progress_bar.setVisible(False)
        self.status_lbl = QLabel("Ready — choose a .zip file and click Analyze.")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("background: transparent;")
        status_row.addWidget(self.status_lbl, 1)
        status_row.addWidget(self.progress_bar)
        top_lay.addLayout(status_row)
        root.addWidget(top_card)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_single_tab(), "Single ZIP Workflow")
        self.tabs.addTab(self._build_bulk_tab(), "Bulk ZIP Import")
        self.tabs.addTab(self._build_history_tab(), "Import History")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        self.ctx.project_changed.connect(self._on_project_changed)
        self._update_nav_buttons()
        self.refresh_history()

    def _active_project_dir(self) -> Path | None:
        return self.ctx.current_project.directory if self.ctx.current_project is not None else None

    def _on_project_changed(self, _proj: object) -> None:
        proj_dir = self._active_project_dir()
        if proj_dir is not None:
            self.dest_view.set_project_dir(proj_dir)
            self.bulk_scope_combo.setCurrentIndex(0)
        else:
            self.bulk_scope_combo.setCurrentIndex(1)

    def _safe_cli(self) -> KiCadCLI | None:
        if self._cli_cache is not None:
            return self._cli_cache
        try:
            self._cli_cache = self.ctx.cli()
            return self._cli_cache
        except Exception:  # noqa: BLE001
            return None

    def _refresh_cli(self) -> None:
        cli = self._safe_cli()
        self.controller.set_cli(cli)
        self.preview_view.set_cli(cli)

    def _build_single_tab(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(8)

        # Stepper indicator synced with stack
        self.stepper = WorkflowStepper(["Archive", "Select & Preview", "Naming", "Destination & Validate", "Summary"])
        self.stepper.step_clicked.connect(self.go_to_stage)
        lay.addWidget(self.stepper)

        self.stack = QStackedWidget()

        # Stage 0: Compatibility first + collapsible File Analysis table
        stage0 = QWidget()
        s0_lay = QVBoxLayout(stage0)
        s0_lay.setSpacing(10)
        self.compat_view = CompatibilityReportWidget()
        self.compat_view.convert_requested.connect(lambda: self.start_conversion())
        self.file_view = FileAnalysisView()
        self.file_drawer = AdvancedDrawer(
            "Inspect Extracted Archive Files",
            expanded=self.ctx.settings.show_advanced_by_default,
        )
        self.file_drawer.content_layout().addWidget(self.file_view)
        s0_lay.addWidget(self.compat_view)
        s0_lay.addWidget(self.file_drawer)
        s0_lay.addStretch()
        self.stack.addWidget(_wrap_scroll(stage0))

        # Stage 1: Component selection & preview
        self.preview_view = ComponentPreviewWidget()
        self.preview_view.set_cli(self._safe_cli())
        self.preview_view.selection_changed.connect(self._on_selection_changed)
        self.stack.addWidget(_wrap_scroll(self.preview_view))

        # Stage 2: Editable naming
        self.naming_view = NamingEditorWidget()
        self.naming_view.naming_changed.connect(lambda _cfg: self._on_naming_or_target_changed())
        self.stack.addWidget(_wrap_scroll(self.naming_view))

        # Stage 3: Destination & validation
        self.dest_view = DestinationSelectorWidget(project_dir=self._active_project_dir())
        self.dest_view.target_changed.connect(lambda: self._on_naming_or_target_changed())
        self.stack.addWidget(_wrap_scroll(self.dest_view))

        # Stage 4: Final summary
        self.summary_view = ImportSummaryWidget()
        self.summary_view.import_another_requested.connect(lambda: self.go_to_stage(1))
        self.stack.addWidget(_wrap_scroll(self.summary_view))

        lay.addWidget(self.stack, 1)

        nav = QHBoxLayout()
        self.back_btn = QPushButton("Back")
        self.back_btn.clicked.connect(lambda: self.go_to_stage(self.stack.currentIndex() - 1))
        self.next_btn = QPushButton("Next")
        self.next_btn.setObjectName("Primary")
        self.next_btn.clicked.connect(lambda: self.go_to_stage(self.stack.currentIndex() + 1))
        nav.addWidget(self.back_btn)
        nav.addStretch()
        nav.addWidget(self.next_btn)
        lay.addLayout(nav)
        return box

    def _build_bulk_tab(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(8)

        cfg_card, cfg_lay = make_card("Batch Configuration")
        top = QHBoxLayout()
        self.bulk_add_btn = QPushButton("Add ZIP Files...")
        self.bulk_add_btn.clicked.connect(lambda: self._add_bulk_zips())
        self.bulk_clear_btn = QPushButton("Clear List")
        self.bulk_clear_btn.clicked.connect(lambda: self.bulk_list.clear())
        self.bulk_run_btn = QPushButton("Run Bulk Import")
        self.bulk_run_btn.setObjectName("Primary")
        self.bulk_run_btn.clicked.connect(lambda: self.start_bulk_import())
        top.addWidget(self.bulk_add_btn)
        top.addWidget(self.bulk_clear_btn)
        top.addStretch()
        top.addWidget(self.bulk_run_btn)
        cfg_lay.addLayout(top)

        form = QGridLayout()
        form.addWidget(QLabel("Scope:"), 0, 0)
        self.bulk_scope_combo = QComboBox()
        self.bulk_scope_combo.addItem("Project KES_Libraries", ImportScope.PROJECT.value)
        self.bulk_scope_combo.addItem("Global KES Shared Library", ImportScope.GLOBAL.value)
        if self._active_project_dir() is None:
            self.bulk_scope_combo.setCurrentIndex(1)
        form.addWidget(self.bulk_scope_combo, 0, 1)

        form.addWidget(QLabel("Template:"), 0, 2)
        self.bulk_tpl_edit = QLineEdit()
        self.bulk_tpl_edit.setPlaceholderText("Optional e.g. {mfr}_{mpn}")
        form.addWidget(self.bulk_tpl_edit, 0, 3)

        form.addWidget(QLabel("Symbol Library:"), 1, 0)
        self.bulk_sym_lib_edit = QLineEdit("KES_Components")
        form.addWidget(self.bulk_sym_lib_edit, 1, 1)

        form.addWidget(QLabel("Footprint Library:"), 1, 2)
        self.bulk_fp_lib_edit = QLineEdit("KES_Packages")
        form.addWidget(self.bulk_fp_lib_edit, 1, 3)
        cfg_lay.addLayout(form)

        self.bulk_list = QListWidget()
        self.bulk_list.setMaximumHeight(120)
        cfg_lay.addWidget(self.bulk_list)
        lay.addWidget(cfg_card)

        res_card, res_lay = make_card("Bulk Import Results")
        self.bulk_table = QTableWidget(0, 5)
        self.bulk_table.setHorizontalHeaderLabels(
            ["ZIP File", "Status", "Compatibility", "Output Identifiers", "Detail / Error"]
        )
        self.bulk_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.bulk_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.bulk_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        res_lay.addWidget(self.bulk_table)
        lay.addWidget(res_card, 1)
        return box

    def _build_history_tab(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        self.hist_refresh_btn = QPushButton("Refresh")
        self.hist_refresh_btn.clicked.connect(lambda: self.refresh_history())
        self.hist_open_folder_btn = QPushButton("Open Library Folder")
        self.hist_open_folder_btn.clicked.connect(lambda: self._open_selected_history_folder())
        self.hist_manifest_btn = QPushButton("View Manifest")
        self.hist_manifest_btn.clicked.connect(lambda: self._view_selected_history_manifest())
        self.hist_reimport_btn = QPushButton("Re-import Selected ZIP")
        self.hist_reimport_btn.clicked.connect(lambda: self._reimport_selected_history())
        bar.addWidget(self.hist_refresh_btn)
        bar.addWidget(self.hist_open_folder_btn)
        bar.addWidget(self.hist_manifest_btn)
        bar.addWidget(self.hist_reimport_btn)
        bar.addStretch()
        lay.addLayout(bar)

        self.history_table = QTableWidget(0, 8)
        self.history_table.setHorizontalHeaderLabels(
            [
                "Imported At",
                "Source ZIP",
                "Scope",
                "Compatibility",
                "Symbol",
                "Footprint",
                "Warnings",
                "Manifest",
            ]
        )
        self.history_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.history_table.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.history_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        lay.addWidget(self.history_table, 1)
        return box

    def _set_busy(self, busy: bool, message: str) -> None:
        self.progress_bar.setVisible(busy)
        if busy:
            self.progress_bar.setRange(0, 0)
        self.status_lbl.setText(message)
        self.analyze_btn.setEnabled(not busy)
        self.select_zip_btn.setEnabled(not busy)
        self.bulk_run_btn.setEnabled(not busy)
        if busy:
            self.validate_btn.setEnabled(False)
            self.import_btn.setEnabled(False)
        else:
            has_sess = self._session is not None
            usable = has_sess and self._session.compatibility.classification != CompatibilityClass.UNSUPPORTED
            self.validate_btn.setEnabled(usable)
            self.import_btn.setEnabled(self._last_validation is not None and self._last_validation.can_import)

    def _on_tab_changed(self, idx: int) -> None:
        if idx == 2:
            self.refresh_history()

    def _update_nav_buttons(self) -> None:
        idx = self.stack.currentIndex()
        self.stepper.set_current_step(idx)
        self.back_btn.setEnabled(idx > 0)
        self.next_btn.setEnabled(idx < self.stack.count() - 1)

    def go_to_stage(self, idx: int) -> None:
        if 0 <= idx < self.stack.count():
            self.stack.setCurrentIndex(idx)
            self._update_nav_buttons()

    def choose_zip_file(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Select Vendor Component ZIP Archive",
            self.zip_edit.text().strip() or str(paths.app_data_dir()),
            "ZIP Archives (*.zip);;All Files (*)",
        )
        if chosen:
            self.zip_edit.setText(chosen)
            self.start_analysis(chosen)

    def start_analysis(self, zip_path: str | Path | None = None) -> None:
        zp_txt = str(zip_path or self.zip_edit.text()).strip()
        if not zp_txt:
            QMessageBox.warning(self, "Select ZIP", "Please select a .zip archive first.")
            return
        self.zip_edit.setText(zp_txt)
        zp = Path(zp_txt)
        self._refresh_cli()
        proj_dir = self._active_project_dir()
        if proj_dir is not None:
            self.dest_view.set_project_dir(proj_dir)

        self._prepared = None
        self._last_validation = None
        self.summary_view.set_summary(None)
        self.dest_view.set_validation_report(None)
        self._set_busy(True, f"Validating archive & classifying files in {zp.name}...")

        worker = ZipAnalyzeWorker(self.controller, zp)
        self._active_worker = worker
        worker.finished_ok.connect(self._on_analyze_finished)
        worker.failed.connect(self._on_worker_failed)
        worker.start()

    def _on_analyze_finished(self, session: ZipAnalysisSession) -> None:
        self._active_worker = None
        self._apply_session(session)
        self._set_busy(
            False,
            f"Analyzed {session.zip_path.name}: {session.compatibility.classification.value}",
        )

    def _apply_session(self, session: ZipAnalysisSession) -> None:
        self._session = session
        self._prepared = None
        self._last_validation = None
        self.file_view.set_analysis(session.archive_report, session.detected_files)
        self.compat_view.set_report(session.compatibility, session.conversions_ran)

        sel = self.controller.default_selection(session)
        preview_dir = session.extracted.workspace_dir / "_kes_previews"
        self.preview_view.set_catalog(session.catalog, sel, preview_dir=preview_dir)
        self.naming_view.populate_from_selection(sel, session.catalog, session.zip_path)
        self.dest_view.update_planned_paths(self.naming_view.build_config(), sel)
        self.dest_view.set_validation_report(None)

        if session.compatibility.classification in (
            CompatibilityClass.FULLY_COMPATIBLE,
            CompatibilityClass.PARTIALLY_COMPATIBLE,
        ):
            self.tabs.setCurrentIndex(0)
            self.go_to_stage(1)
        else:
            self.tabs.setCurrentIndex(0)
            self.go_to_stage(0)

    def start_conversion(self) -> None:
        if self._session is None:
            return
        self._refresh_cli()
        self._set_busy(True, "Converting legacy KiCad libraries to modern S-expression formats...")
        worker = ZipConvertWorker(self.controller, self._session)
        self._active_worker = worker
        worker.finished_ok.connect(self._on_convert_finished)
        worker.failed.connect(self._on_worker_failed)
        worker.start()

    def _on_convert_finished(self, session: ZipAnalysisSession) -> None:
        self._active_worker = None
        self._apply_session(session)
        self._set_busy(
            False,
            f"Conversion complete: {session.compatibility.classification.value}",
        )

    def _on_selection_changed(self, sel: ComponentSelection) -> None:
        if self._session is None:
            return
        self._prepared = None
        self._last_validation = None
        self.import_btn.setEnabled(False)
        self.naming_view.populate_from_selection(sel, self._session.catalog, self._session.zip_path)
        self.dest_view.update_planned_paths(self.naming_view.build_config(), sel)
        self.dest_view.set_validation_report(None)

    def _on_naming_or_target_changed(self) -> None:
        if self._session is None:
            return
        self._prepared = None
        self._last_validation = None
        self.import_btn.setEnabled(False)
        sel = self.preview_view.current_selection()
        cfg = self.naming_view.build_config()
        self.dest_view.update_planned_paths(cfg, sel)

    def run_validation(self) -> ZipValidationReport | None:
        if self._session is None:
            return None
        self._refresh_cli()
        sel = self.preview_view.current_selection()
        cfg = self.naming_view.build_config()
        target = self.dest_view.build_target()
        report, prepared = self.controller.prepare_and_validate(
            self._session,
            sel,
            cfg,
            target,
            strip_broken_models=self.dest_view.strip_broken_models(),
        )
        self._last_validation = report
        self._prepared = prepared
        self.dest_view.set_validation_report(report)
        self.dest_view.update_planned_paths(cfg, sel)
        self.import_btn.setEnabled(report.can_import)
        self.go_to_stage(3)
        self.status_lbl.setText(
            "Validation passed — ready to import." if report.can_import else "Validation blocked import — see details."
        )
        return report

    def start_install(self) -> None:
        if self._session is None:
            return
        if self._last_validation is None or self._prepared is None:
            rep = self.run_validation()
            if rep is None or not rep.can_import:
                return
        sel = self.preview_view.current_selection()
        cfg = self.naming_view.build_config()
        target = self.dest_view.build_target()
        assert self._prepared is not None and self._last_validation is not None

        self._set_busy(True, "Installing validated libraries, registering KiCad tables & writing manifest...")
        worker = ZipInstallWorker(
            self.controller,
            self._session,
            self._prepared,
            sel,
            cfg,
            target,
            self._last_validation,
        )
        self._active_worker = worker
        worker.finished_ok.connect(self._on_install_finished)
        worker.failed.connect(self._on_worker_failed)
        worker.start()

    def _on_install_finished(self, summary: ZipImportSummary) -> None:
        self._active_worker = None
        self._prepared = None
        self._last_validation = None
        self.summary_view.set_summary(summary)
        self.refresh_history()
        self.go_to_stage(4)
        self._set_busy(False, f"Installed {summary.symbol_identifier or summary.footprint_identifier} cleanly.")

    def _on_worker_failed(self, err: str) -> None:
        self._active_worker = None
        self._set_busy(False, f"Error: {err}")
        QMessageBox.critical(self, "Universal ZIP Importer Error", err)

    def reset_workflow(self) -> None:
        self.controller.cleanup_session()
        self._session = None
        self._prepared = None
        self._last_validation = None
        self.zip_edit.clear()
        self.file_view.set_analysis(None, [])
        self.compat_view.set_report(None)
        self.summary_view.set_summary(None)
        self.dest_view.set_validation_report(None)
        self.go_to_stage(0)
        self._set_busy(False, "Workflow reset — choose a .zip file to analyze.")

    def _add_bulk_zips(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select Component ZIP Archives",
            str(paths.app_data_dir()),
            "ZIP Archives (*.zip);;All Files (*)",
        )
        existing = {self.bulk_list.item(i).text() for i in range(self.bulk_list.count())}
        for f in files:
            if f not in existing:
                self.bulk_list.addItem(f)

    def _build_bulk_target(self) -> ZipImportTarget:
        scope = ImportScope(str(self.bulk_scope_combo.currentData() or ImportScope.GLOBAL.value))
        proj_dir = self._active_project_dir() or (
            Path(self.dest_view.project_edit.text().strip())
            if self.dest_view.project_edit.text().strip()
            else None
        )
        glob_dir = (
            Path(self.dest_view.global_edit.text().strip())
            if self.dest_view.global_edit.text().strip()
            else (paths.library_dir() / "KES_Global")
        )
        return ZipImportTarget(
            scope=scope,
            project_dir=proj_dir,
            global_root=glob_dir,
            register_tables=True,
            register_global_env_var=True,
            allow_partial_import=True,
        )

    def start_bulk_import(self) -> None:
        zips = [Path(self.bulk_list.item(i).text()) for i in range(self.bulk_list.count())]
        if not zips:
            QMessageBox.warning(self, "Bulk ZIP Import", "Add at least one .zip archive first.")
            return
        self._refresh_cli()
        target = self._build_bulk_target()
        if target.scope == ImportScope.PROJECT and target.project_dir is None:
            QMessageBox.warning(
                self,
                "Project Folder Required",
                "Set a project folder or switch bulk scope to Global KES Shared Library.",
            )
            return

        self._set_busy(True, f"Running bulk import across {len(zips)} ZIP archive(s)...")
        worker = BulkZipWorker(
            self.controller,
            zips,
            target=target,
            custom_template=self.bulk_tpl_edit.text().strip(),
            symbol_library=self.bulk_sym_lib_edit.text().strip() or "KES_Components",
            footprint_library=self.bulk_fp_lib_edit.text().strip() or "KES_Packages",
        )
        self._active_worker = worker
        worker.finished_ok.connect(self._on_bulk_finished)
        worker.failed.connect(self._on_worker_failed)
        worker.start()

    def _on_bulk_finished(self, results: list[BatchImportResult]) -> None:
        self._active_worker = None
        self.bulk_table.setRowCount(len(results))
        ok_count = sum(1 for r in results if r.ok)
        for row, r in enumerate(results):
            ids = "-"
            if r.summary is not None:
                ids = ", ".join(filter(None, [r.summary.symbol_identifier, r.summary.footprint_identifier])) or "-"
            vals = [
                r.zip_path.name,
                "Imported" if r.ok else "Failed",
                r.compatibility_class or "-",
                ids,
                r.error or (str(r.summary.manifest_path) if r.summary and r.summary.manifest_path else "OK"),
            ]
            for col, v in enumerate(vals):
                self.bulk_table.setItem(row, col, QTableWidgetItem(v))
        self.refresh_history()
        self._set_busy(False, f"Bulk import finished: {ok_count}/{len(results)} succeeded.")

    def refresh_history(self) -> None:
        records = self.controller.list_import_history(limit=200)
        self.history_table.setRowCount(len(records))
        for row, rec in enumerate(records):
            created = rec.created_at.strftime("%Y-%m-%d %H:%M") if rec.created_at else "-"
            sym = f"{rec.symbol_library}:{rec.symbol_name}" if rec.symbol_name else "-"
            fp = f"{rec.footprint_library}:{rec.footprint_name}" if rec.footprint_name else "-"
            vals = [
                created,
                rec.source_zip,
                rec.scope,
                rec.compatibility_class,
                sym,
                fp,
                str(rec.warnings_count),
                rec.manifest_path,
            ]
            for col, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if col == 0:
                    item.setData(
                        Qt.ItemDataRole.UserRole,
                        json.dumps({"zip": rec.source_zip, "root": rec.library_root, "manifest": rec.manifest_path}),
                    )
                self.history_table.setItem(row, col, item)

    def _selected_history_meta(self) -> dict | None:
        row = self.history_table.currentRow()
        if row < 0:
            return None
        item = self.history_table.item(row, 0)
        if item is None:
            return None
        raw = item.data(Qt.ItemDataRole.UserRole)
        if not raw:
            return None
        return json.loads(raw)

    def _open_selected_history_folder(self) -> None:
        meta = self._selected_history_meta()
        if meta and Path(meta["root"]).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(meta["root"]))

    def _view_selected_history_manifest(self) -> None:
        meta = self._selected_history_meta()
        if meta and Path(meta["manifest"]).is_file():
            p = Path(meta["manifest"])
            QMessageBox.information(self, f"Manifest — {p.name}", p.read_text(encoding="utf-8", errors="replace"))

    def _reimport_selected_history(self) -> None:
        meta = self._selected_history_meta()
        if not meta:
            return
        zp = Path(meta["zip"])
        if not zp.is_file():
            QMessageBox.warning(self, "ZIP Not Found", f"Original ZIP no longer exists at:\n{zp}")
            return
        self.tabs.setCurrentIndex(0)
        self.start_analysis(zp)

    def closeEvent(self, event) -> None:  # noqa: N802
        if hasattr(self._active_worker, "isRunning") and self._active_worker.isRunning():
            self._active_worker.wait(5000)
        self.controller.cleanup_session()
        super().closeEvent(event)


class UniversalZipImportDialog(QDialog):
    """Modal dialog wrapper around UniversalZipImporterPage for Component Manager launches."""

    def __init__(self, ctx: ApplicationContext, initial_zip: str | Path | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("KES — Universal ZIP Component Importer")
        self.resize(1120, 780)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.page = UniversalZipImporterPage(ctx, parent=self)
        lay.addWidget(self.page)
        if initial_zip is not None:
            self.page.start_analysis(initial_zip)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.page.closeEvent(event)
        super().closeEvent(event)
