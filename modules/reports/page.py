"""Reports & Backup History UI page (Module 11/12 — spec §2.1 & §21 v1.0)."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from application.application_context import ApplicationContext
from application.ui_helpers import make_card, make_page_header
from core.exceptions import KESError
from database.models import PortableExportRecord, ValidationReport
from integrations.kicad_project import restore_backup


class ReportsPage(QWidget):
    def __init__(self, ctx: ApplicationContext):
        super().__init__()
        self.ctx = ctx

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(
            make_page_header(
                "Validation Reports & Backups",
                "Audit history of ERC, DRC, manufacturing exports and project backups, with safe copy-restore.",
            )
        )

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Type:"))
        self.type_combo = QComboBox()
        self.type_combo.addItems(["All", "erc", "drc", "export", "portable_export", "backup"])
        self.type_combo.currentIndexChanged.connect(self.refresh)
        ref_btn = QPushButton("Refresh")
        ref_btn.clicked.connect(self.refresh)
        open_btn = QPushButton("Open Selected File / Folder")
        open_btn.clicked.connect(self._open_selected)
        rest_btn = QPushButton("Restore Selected Backup to New Folder...")
        rest_btn.setObjectName("Primary")
        rest_btn.clicked.connect(self._restore_selected)
        bar.addWidget(self.type_combo)
        bar.addWidget(ref_btn)
        bar.addWidget(open_btn)
        bar.addWidget(rest_btn)
        bar.addStretch()
        lay.addLayout(bar)

        card, clay = make_card("Recorded Validation & Backup Events")
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Timestamp", "Project", "Type", "Status", "Summary", "Artifact Path"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        clay.addWidget(self.table)
        lay.addWidget(card, 1)

        self.ctx.project_changed.connect(lambda _: self.refresh())
        self.ctx.status_message.connect(lambda _: self.refresh())
        self.refresh()

    def refresh(self) -> None:
        kind = self.type_combo.currentText()
        stmt = (
            select(ValidationReport)
            .options(selectinload(ValidationReport.project))
            .order_by(ValidationReport.id.desc())
        )
        if kind != "All":
            stmt = stmt.where(ValidationReport.report_type == kind)
        with self.ctx.db.session() as s:
            rows = list(s.execute(stmt).scalars().all())
            portable_rows: list[PortableExportRecord] = []
            if kind in ("All", "portable_export"):
                portable_rows = list(
                    s.execute(select(PortableExportRecord).order_by(PortableExportRecord.id.desc())).scalars().all()
                )

        entries: list[tuple[float, list[str], str]] = []
        portable_rep_dirs: list[tuple[str, float]] = []
        for rep in rows:
            proj_name = rep.project.name if rep.project else "(deleted)"
            ts = rep.created_at.strftime("%Y-%m-%d %H:%M:%S") if rep.created_at else ""
            sort_ts = rep.created_at.timestamp() if rep.created_at else 0.0
            vals = [ts, proj_name, rep.report_type.upper(), rep.status.upper(), rep.summary or "", rep.report_path or ""]
            entries.append((sort_ts, vals, rep.report_path or ""))
            if rep.report_type == "portable_export" and rep.report_path:
                rp = Path(rep.report_path).resolve()
                portable_rep_dirs.append((str(rp), sort_ts))
                portable_rep_dirs.append((str(rp.parent.parent), sort_ts))

        for pe in portable_rows:
            pe_dir = str(Path(pe.export_dir).resolve())
            pe_manifest = str(Path(pe.manifest_path).resolve())
            pe_ts = pe.created_at.timestamp() if pe.created_at else 0.0
            if any(
                d in (pe_dir, pe_manifest) and abs(ts_val - pe_ts) < 5.0
                for d, ts_val in portable_rep_dirs
            ):
                continue
            ts = pe.created_at.strftime("%Y-%m-%d %H:%M:%S") if pe.created_at else ""
            artifact = pe.export_dir or pe.manifest_path
            vals = [
                ts,
                pe.project_name,
                "PORTABLE_EXPORT",
                pe.portability_status,
                f"{pe.export_mode} — {pe.portability_status}",
                artifact,
            ]
            entries.append((pe_ts, vals, artifact))

        entries.sort(key=lambda item: item[0], reverse=True)
        self.table.setRowCount(len(entries))
        for r, (_, vals, artifact) in enumerate(entries):
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.ItemDataRole.UserRole, artifact)
                self.table.setItem(r, c, it)

    def _selected_path(self) -> Path | None:
        items = self.table.selectedItems()
        if not items:
            return None
        raw = items[0].data(Qt.ItemDataRole.UserRole)
        return Path(raw) if raw else None

    def _open_selected(self) -> None:
        p = self._selected_path()
        if p is None or not p.exists():
            QMessageBox.warning(self, "Not found", "Selected report/backup file does not exist on disk.")
            return
        if os.name == "nt":
            os.startfile(p)  # type: ignore[attr-defined]
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def _restore_selected(self) -> None:
        p = self._selected_path()
        if p is None or p.suffix.lower() != ".zip" or not p.is_file():
            QMessageBox.warning(self, "Select a backup ZIP", "Select a .zip backup row first.")
            return
        target = QFileDialog.getExistingDirectory(self, "Select Empty Folder for Restored Project Copy", "")
        if not target:
            return
        try:
            files = restore_backup(p, Path(target))
        except KESError as exc:
            QMessageBox.critical(self, "Restore failed", str(exc))
            return
        QMessageBox.information(self, "Backup restored", f"Restored {len(files)} file(s) to:\n{target}")
