"""Pages 5 & 6 — Export Configuration, Live Preview & Isolated Validation Summary (§8, §13 & §14)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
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
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_components import AdvancedDrawer
from application.ui_helpers import make_card
from core.exceptions import KESError
from modules.project_dependency_manager.models import (
    ExportConfig,
    ExportMode,
    ExportOutcome,
)
from modules.project_dependency_manager.pipeline import (
    PortablePipelineSession,
    execute_export,
)


class ExportAndValidationSubPage(QWidget):
    def __init__(
        self,
        ctx: ApplicationContext,
        get_selected_available: Callable[[], list[str]],
    ):
        super().__init__()
        self.ctx = ctx
        self.get_selected_available = get_selected_available
        self._session: PortablePipelineSession | None = None
        self._last_outcome: ExportOutcome | None = None
        self._last_project_name: str | None = None

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        split = QSplitter()

        # Left: Export Configuration + Preview
        lcard, llay = make_card("Export Configuration & Live Preview")
        form = QFormLayout()

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("1. Complete Portable Project (full editable KiCad project)", ExportMode.COMPLETE_PORTABLE)
        self.mode_combo.addItem("2. Project + Selected Available Libraries", ExportMode.PROJECT_PLUS_AVAILABLE)
        self.mode_combo.addItem("3. Project Files Only (external dependencies unbundled)", ExportMode.PROJECT_FILES_ONLY)
        self.mode_combo.addItem("4. Dependency Library Package (libraries & models only)", ExportMode.DEPENDENCY_LIBRARY_PACKAGE)
        self.mode_combo.currentIndexChanged.connect(self.refresh_preview)
        form.addRow("Export mode:", self.mode_combo)

        drow = QHBoxLayout()
        self.dest_edit = QLineEdit()
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._pick_dest)
        drow.addWidget(self.dest_edit, 1)
        drow.addWidget(browse_btn)
        form.addRow("Output folder:", drow)

        self.zip_chk = QCheckBox("Also generate deterministic .zip archive")
        self.zip_chk.setChecked(True)
        form.addRow("", self.zip_chk)
        llay.addLayout(form)

        # Collapsible Advanced Options & Planned Rewrite Preview
        self.advanced_drawer = AdvancedDrawer(
            "Advanced Export Options & Planned ${KIPRJMOD} Preview",
            expanded=self.ctx.settings.show_advanced_by_default,
        )
        adv_lay = self.advanced_drawer.content_layout()

        self.std_chk = QCheckBox("Bundle used standard KiCad symbols/footprints/3D models")
        self.std_chk.setChecked(True)
        self.std_chk.toggled.connect(self.refresh_preview)
        self.full_custom_chk = QCheckBox("Keep custom .kicad_sym & .pretty libraries intact (all sibling items editable)")
        self.full_custom_chk.setChecked(True)
        self.partial_chk = QCheckBox("Allow partial export when blocking issues remain (labeled Partial export)")
        self.partial_chk.toggled.connect(self.refresh_preview)
        adv_lay.addWidget(self.std_chk)
        adv_lay.addWidget(self.full_custom_chk)
        adv_lay.addWidget(self.partial_chk)

        self.preview_box = QPlainTextEdit()
        self.preview_box.setReadOnly(True)
        self.preview_box.setMinimumHeight(140)
        adv_lay.addWidget(self.preview_box)
        llay.addWidget(self.advanced_drawer, 1)

        self.export_btn = QPushButton("Export & Validate Portable Package")
        self.export_btn.setObjectName("Primary")
        self.export_btn.setEnabled(False)
        self.export_btn.clicked.connect(self.run_export)
        llay.addWidget(self.export_btn)
        split.addWidget(lcard)

        # Right: Post-Export Validation & Reports
        rcard, rlay = make_card("Export Validation & Portability Status")
        self.status_lbl = QLabel("Status: Not exported yet.")
        self.status_lbl.setStyleSheet("font-size: 15px; font-weight: 600;")
        rlay.addWidget(self.status_lbl)

        self.checks_table = QTableWidget(0, 3)
        self.checks_table.setHorizontalHeaderLabels(["Validation Check", "Result", "Details"])
        self.checks_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.checks_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        rlay.addWidget(self.checks_table, 1)

        obrow = QHBoxLayout()
        self.open_dir_btn = QPushButton("Open Export Folder")
        self.open_dir_btn.setEnabled(False)
        self.open_dir_btn.clicked.connect(self._open_export_dir)
        self.open_html_btn = QPushButton("Open HTML Report")
        self.open_html_btn.setEnabled(False)
        self.open_html_btn.clicked.connect(self._open_html_report)
        obrow.addWidget(self.open_dir_btn)
        obrow.addWidget(self.open_html_btn)
        obrow.addStretch()
        rlay.addLayout(obrow)
        split.addWidget(rcard)
        split.setSizes([540, 500])
        lay.addWidget(split, 1)

    def load_session(self, session: PortablePipelineSession) -> None:
        self._session = session
        disc = session.bundle.discovered
        default_out = disc.root_dir.parent / f"{disc.project_name}_Portable"
        if self._last_project_name != disc.project_name or not self.dest_edit.text().strip():
            self.dest_edit.setText(str(default_out))
            self._last_outcome = None
            self.status_lbl.setText("Status: Not exported yet.")
            self.checks_table.setRowCount(0)
            self.open_dir_btn.setEnabled(False)
            self.open_html_btn.setEnabled(False)
        self._last_project_name = disc.project_name
        self.export_btn.setEnabled(True)
        self.refresh_preview()

    def current_config(self) -> ExportConfig:
        dest = Path(self.dest_edit.text().strip()) if self.dest_edit.text().strip() else None
        return ExportConfig(
            mode=ExportMode(self.mode_combo.currentData()),
            destination_dir=dest,
            create_zip=self.zip_chk.isChecked(),
            bundle_standard_kicad_libs=self.std_chk.isChecked(),
            keep_full_custom_libraries=self.full_custom_chk.isChecked(),
            selected_available_libraries=self.get_selected_available(),
            allow_partial_export=self.partial_chk.isChecked(),
        )

    def refresh_preview(self) -> None:
        if self._session is None:
            return
        cfg = self.current_config()
        prev = self._session.preview(cfg)
        lines = [
            f"Expected Portability Status: {prev.expected_status.value}",
            f"Included project files:      {len(prev.included_files)}   (Excluded: {len(prev.excluded_files)})",
            f"Planned bundled libraries:   {len(prev.planned_library_files)}",
            f"Resolved / Embedded / Missing / Unverified: "
            f"{prev.resolved_count} / {prev.embedded_reconstructed_count} / {prev.missing_count} / {prev.unverified_count}",
            f"Estimated uncompressed size: {prev.estimated_size_bytes:,} bytes",
            f"Blocking open issues:        {len(prev.blocking_issues)}",
        ]
        if prev.planned_rewrites:
            lines += ["", "Planned ${KIPRJMOD} path rewrites:"]
            for rw in prev.planned_rewrites[:15]:
                lines.append(f"  {rw.original_ref}  -->  {rw.new_ref}")
        self.preview_box.setPlainText("\n".join(lines))

    def run_export(self) -> None:
        if self._session is None:
            return
        cfg = self.current_config()
        if cfg.destination_dir is None:
            QMessageBox.warning(self, "Destination required", "Choose an output folder first.")
            return
        overwrite = False
        dest = cfg.destination_dir.resolve()
        src_root = self._session.bundle.discovered.root_dir.resolve()
        if dest != src_root and src_root not in dest.parents and dest not in src_root.parents:
            if dest.exists() and any(dest.iterdir()):
                ans = QMessageBox.question(
                    self,
                    "Overwrite existing export?",
                    f"The destination folder already exists and is not empty:\n{dest}\n\n"
                    "Do you want to overwrite it with the new portable export?",
                )
                if ans != QMessageBox.StandardButton.Yes:
                    return
                overwrite = True

        cli = None
        if self.ctx.kicad is not None:
            try:
                cli = self.ctx.cli()
            except KESError:
                cli = None
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            outcome = execute_export(self._session, cfg, cli=cli, db=self.ctx.db, overwrite=overwrite)
        except KESError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Export blocked / failed", str(exc))
            return
        finally:
            while QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()

        self._last_outcome = outcome
        self.status_lbl.setText(f"Final Status: {outcome.status.value}")
        self.checks_table.setRowCount(len(outcome.checks))
        for r, chk in enumerate(outcome.checks):
            self.checks_table.setItem(r, 0, QTableWidgetItem(chk.name))
            self.checks_table.setItem(r, 1, QTableWidgetItem(chk.state.value))
            self.checks_table.setItem(r, 2, QTableWidgetItem(chk.details))
        self.open_dir_btn.setEnabled(True)
        self.open_html_btn.setEnabled(outcome.html_report_path is not None)
        self.ctx.status_message.emit(f"Portable export finished ({outcome.status.value}): {outcome.export_dir.name}")

    def _pick_dest(self) -> None:
        p = QFileDialog.getExistingDirectory(self, "Select Parent Directory", "")
        if p and self._session:
            self.dest_edit.setText(str(Path(p) / f"{self._session.bundle.discovered.project_name}_Portable"))

    def _open_export_dir(self) -> None:
        if self._last_outcome and self._last_outcome.export_dir.exists():
            if os.name == "nt":
                os.startfile(self._last_outcome.export_dir)  # type: ignore[attr-defined]
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_outcome.export_dir)))

    def _open_html_report(self) -> None:
        if self._last_outcome and self._last_outcome.html_report_path and self._last_outcome.html_report_path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_outcome.html_report_path)))
