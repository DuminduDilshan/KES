"""Final import summary card with folder/manifest openers and audit checklist."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from application.ui_helpers import make_card
from modules.universal_zip_importer.models import ZipImportSummary


class ImportSummaryWidget(QWidget):
    """Displays completed import details, library paths, warnings & manifest viewer."""

    import_another_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._summary: ZipImportSummary | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        card, lay = make_card("Step 9 — Import Complete & Audit Summary")
        self.headline_lbl = QLabel("Import not executed yet.")
        self.headline_lbl.setWordWrap(True)
        self.headline_lbl.setStyleSheet("font-weight: 600; background: transparent;")
        lay.addWidget(self.headline_lbl)

        self.details_box = QPlainTextEdit()
        self.details_box.setReadOnly(True)
        self.details_box.setMinimumHeight(190)
        lay.addWidget(self.details_box)

        btns = QHBoxLayout()
        self.open_folder_btn = QPushButton("Open Library Folder")
        self.open_folder_btn.setEnabled(False)
        self.open_folder_btn.clicked.connect(lambda: self._open_library_folder())

        self.view_manifest_btn = QPushButton("View Manifest JSON")
        self.view_manifest_btn.setEnabled(False)
        self.view_manifest_btn.clicked.connect(lambda: self._view_manifest())

        self.import_another_btn = QPushButton("Import Another Component from This ZIP")
        self.import_another_btn.setEnabled(False)
        self.import_another_btn.clicked.connect(lambda: self.import_another_requested.emit())

        btns.addWidget(self.open_folder_btn)
        btns.addWidget(self.view_manifest_btn)
        btns.addWidget(self.import_another_btn)
        btns.addStretch()
        lay.addLayout(btns)

        root.addWidget(card)

    def set_summary(self, summary: ZipImportSummary | None) -> None:
        self._summary = summary
        if summary is None:
            self.headline_lbl.setText("Import not executed yet.")
            self.details_box.clear()
            self.open_folder_btn.setEnabled(False)
            self.view_manifest_btn.setEnabled(False)
            self.import_another_btn.setEnabled(False)
            return

        self.headline_lbl.setText(
            f"Successfully imported from {summary.source_zip.name} ({summary.scope.value} scope)."
        )
        lines = [
            f"Library Root: {summary.library_root}",
            f"Symbol: {summary.symbol_identifier or '(none)'} -> {summary.symbol_lib_path or '-'}",
            f"Footprint: {summary.footprint_identifier or '(none)'} -> {summary.footprint_path or '-'}",
            f"3D Models Installed ({len(summary.model_paths)}): {', '.join(p.name for p in summary.model_paths) or '(none)'}",
            f"3D Model Refs Written: {', '.join(summary.model_refs) or '(none)'}",
            f"Datasheet Copied: {summary.datasheet_path or '(none)'}",
            f"Manifest JSON: {summary.manifest_path or '(none)'}",
            f"Tables Registered: {', '.join(summary.registered_tables) or '(none)'}",
        ]
        if summary.registered_env_var:
            lines.append(f"Environment Variable: {summary.registered_env_var}")
        if summary.warnings:
            lines.append("\nWarnings:")
            lines.extend(f"  - {w}" for w in summary.warnings)
        if summary.manual_checks:
            lines.append("\nManual Verification Checklist:")
            lines.extend(f"  - {c}" for c in summary.manual_checks)
        self.details_box.setPlainText("\n".join(lines))

        self.open_folder_btn.setEnabled(summary.library_root.exists())
        self.view_manifest_btn.setEnabled(
            summary.manifest_path is not None and summary.manifest_path.is_file()
        )
        self.import_another_btn.setEnabled(True)

    def _open_library_folder(self) -> None:
        if self._summary is not None and self._summary.library_root.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._summary.library_root)))

    def _view_manifest(self) -> None:
        if self._summary is None or self._summary.manifest_path is None:
            return
        p: Path = self._summary.manifest_path
        if not p.is_file():
            return
        QMessageBox.information(self, f"Manifest — {p.name}", p.read_text(encoding="utf-8", errors="replace"))
