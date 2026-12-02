"""Detected files & format inspection table widget for Universal ZIP Importer."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application.ui_helpers import make_card
from modules.universal_zip_importer.models import ArchiveValidationReport, DetectedFile


class FileAnalysisView(QWidget):
    """Displays archive integrity summary and recursively classified files."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        card, lay = make_card("Step 2 — Extracted Archive & Detected Files")
        self.archive_lbl = QLabel("No ZIP analyzed yet.")
        self.archive_lbl.setWordWrap(True)
        self.archive_lbl.setStyleSheet("background: transparent;")
        lay.addWidget(self.archive_lbl)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Relative Path", "Ext", "Detected Format", "Mismatch", "Size (B)", "Duplicate", "Detail"]
        )
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setMinimumHeight(240)
        lay.addWidget(self.table)

        root.addWidget(card)

    def set_analysis(
        self,
        archive: ArchiveValidationReport | None,
        detected_files: list[DetectedFile],
    ) -> None:
        self.table.setRowCount(0)
        if archive is None:
            self.archive_lbl.setText("No ZIP analyzed yet.")
            return

        mb_uncomp = archive.uncompressed_bytes / (1024.0 * 1024.0)
        warn_txt = f" | Warnings: {len(archive.warnings)}" if archive.warnings else ""
        self.archive_lbl.setText(
            f"Archive: {archive.zip_path.name} | Entries: {archive.entry_count} | "
            f"Uncompressed: {mb_uncomp:.2f} MB | SHA-256: {archive.archive_sha256[:16]}...{warn_txt}"
        )

        self.table.setRowCount(len(detected_files))
        for r, f in enumerate(detected_files):
            vals = [
                f.relative_path,
                f.extension or "(none)",
                f.format_kind.value,
                "YES" if f.extension_mismatch else "No",
                f"{f.size_bytes:,}",
                f.duplicate_of or "No",
                f.detail,
            ]
            for c, val in enumerate(vals):
                item = QTableWidgetItem(val)
                self.table.setItem(r, c, item)
