"""Import preview dialog (spec §8.3, §8.11).

Scans a ZIP or folder into staging, shows discovered symbols, footprints, 3D
models, warnings and duplicate conflicts, and only copies/registers after
explicit user confirmation.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from application.application_context import ApplicationContext
from core.exceptions import KESError
from core.services.library_importer import (
    ImportPreview,
    ImportResult,
    ImportScope,
    commit_import,
    scan_source,
)


class LibraryImportDialog(QDialog):
    def __init__(self, ctx: ApplicationContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.preview: ImportPreview | None = None
        self.result_info: ImportResult | None = None

        self.setWindowTitle("Import Component Library")
        self.resize(860, 600)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        # Source picker
        src_row = QHBoxLayout()
        self.src_edit = QLineEdit()
        self.src_edit.setPlaceholderText("Select a .zip archive or folder containing KiCad libraries...")
        zip_btn = QPushButton("Select ZIP...")
        zip_btn.clicked.connect(self._pick_zip)
        dir_btn = QPushButton("Select Folder...")
        dir_btn.clicked.connect(self._pick_folder)
        src_row.addWidget(self.src_edit, 1)
        src_row.addWidget(zip_btn)
        src_row.addWidget(dir_btn)
        lay.addLayout(src_row)

        # Destination options
        form = QFormLayout()
        self.bundle_edit = QLineEdit()
        form.addRow("Bundle folder name:", self.bundle_edit)

        self.scope_combo = QComboBox()
        if self.ctx.current_project is not None:
            self.scope_combo.addItem(
                f"Current project ({self.ctx.current_project.name}) — portable", "project"
            )
        self.scope_combo.addItem("KES global library — shared across projects", "global")
        form.addRow("Registration target:", self.scope_combo)

        self.skip_dup_chk = QCheckBox("Skip components whose exact part number is already in database")
        self.skip_dup_chk.setChecked(True)
        form.addRow("", self.skip_dup_chk)
        lay.addLayout(form)

        # Preview table
        self.summary_lbl = QLabel("No source scanned yet.")
        lay.addWidget(self.summary_lbl)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Part Number", "Manufacturer", "Symbol", "Footprint", "3D Model", "Status"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        lay.addWidget(self.table, 2)

        lay.addWidget(QLabel("Warnings & Duplicate Checks:"))
        self.notes_box = QPlainTextEdit()
        self.notes_box.setReadOnly(True)
        self.notes_box.setMaximumHeight(120)
        lay.addWidget(self.notes_box)

        btns = QHBoxLayout()
        btns.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        self.import_btn = QPushButton("Confirm & Register Libraries")
        self.import_btn.setObjectName("Primary")
        self.import_btn.setEnabled(False)
        self.import_btn.clicked.connect(self._do_import)
        btns.addWidget(cancel_btn)
        btns.addWidget(self.import_btn)
        lay.addLayout(btns)

    def _pick_zip(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Select Library ZIP", "", "ZIP Archive (*.zip)")
        if path:
            self.load_source(Path(path))

    def _pick_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select Library Folder", "")
        if path:
            self.load_source(Path(path))

    def load_source(self, src: Path) -> None:
        if self.preview is not None:
            self.preview.cleanup()
            self.preview = None
        self.src_edit.setText(str(src))
        try:
            self.preview = scan_source(src, db=self.ctx.db)
        except KESError as exc:
            QMessageBox.critical(self, "Import scan failed", str(exc))
            self.import_btn.setEnabled(False)
            return

        p = self.preview
        self.bundle_edit.setText(p.bundle_name)
        fp_count = len(p.footprint_dirs) + (1 if p.loose_footprints else 0)
        self.summary_lbl.setText(
            f"Found {len(p.candidates)} component(s), {len(p.symbol_libs)} symbol lib(s), "
            f"{fp_count} footprint lib(s), {len(p.models_3d)} 3D model(s), {len(p.datasheets)} PDF(s). "
            "Preview only — nothing is verified until checked."
        )
        self.table.setRowCount(len(p.candidates))
        for r, c in enumerate(p.candidates):
            sym_txt = f"{c.symbol_lib_nickname}:{c.symbol.name}" if c.symbol else "(none)"
            fp_txt = f"{c.footprint_lib_nickname}:{c.footprint.name}" if c.footprint else "(none)"
            mdl_txt = c.model_file.name if c.model_file else "(none)"
            status = "Duplicate in DB" if c.duplicate_in_db else "Ready (unverified)"
            for col, val in enumerate([c.part_number, c.manufacturer or "(unknown)", sym_txt, fp_txt, mdl_txt, status]):
                self.table.setItem(r, col, QTableWidgetItem(val))

        notes = [*p.duplicates, *p.warnings]
        self.notes_box.setPlainText("\n".join(notes) if notes else "No warnings or duplicates detected.")
        self.import_btn.setEnabled(bool(p.symbol_libs or p.footprint_dirs or p.loose_footprints or p.models_3d))

    def _do_import(self) -> None:
        if self.preview is None:
            return
        self.preview.bundle_name = self.bundle_edit.text().strip() or self.preview.bundle_name
        scope: ImportScope = self.scope_combo.currentData()
        proj_dir = self.ctx.current_project.directory if scope == "project" and self.ctx.current_project else None
        cli = None
        if self.ctx.kicad is not None:
            try:
                cli = self.ctx.cli()
            except KESError:
                cli = None
        try:
            self.result_info = commit_import(
                self.preview,
                db=self.ctx.db,
                scope=scope,
                project_dir=proj_dir,
                cli=cli,
                skip_duplicate_components=self.skip_dup_chk.isChecked(),
            )
        except KESError as exc:
            QMessageBox.critical(self, "Import rolled back", str(exc))
            return
        self.accept()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.preview is not None:
            self.preview.cleanup()
        super().closeEvent(event)
