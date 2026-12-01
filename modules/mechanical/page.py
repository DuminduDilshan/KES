"""3D & Mechanical Integration UI page (spec §15)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_helpers import make_card, make_page_header
from core.exceptions import KESError
from core.services.mechanical_service import MechanicalService


class MechanicalPage(QWidget):
    def __init__(self, ctx: ApplicationContext):
        super().__init__()
        self.ctx = ctx
        self.service = MechanicalService()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(
            make_page_header(
                "3D & Mechanical Integration",
                "Audit 3D model coverage, connectors, mounting holes and export STEP for SolidWorks / MCAD.",
            )
        )

        bar = QHBoxLayout()
        aud_btn = QPushButton("Audit Mechanical & 3D Coverage")
        aud_btn.clicked.connect(self.refresh)
        self.board_only_chk = QCheckBox("Board body only (no components)")
        self.step_btn = QPushButton("Export STEP Model...")
        self.step_btn.setObjectName("Primary")
        self.step_btn.clicked.connect(self._export_step)
        bar.addWidget(aud_btn)
        bar.addWidget(self.board_only_chk)
        bar.addWidget(self.step_btn)
        bar.addStretch()
        lay.addLayout(bar)

        card, clay = make_card("Mechanical Audit Report")
        self.out_box = QPlainTextEdit()
        self.out_box.setReadOnly(True)
        clay.addWidget(self.out_box)
        lay.addWidget(card, 1)

        self.ctx.project_changed.connect(lambda _: self.refresh())
        self.refresh()

    def refresh(self) -> None:
        proj = self.ctx.current_project
        ok = proj is not None and proj.board_file.is_file()
        self.step_btn.setEnabled(ok)
        if not ok:
            self.out_box.setPlainText("Open a project with a PCB file to inspect mechanical details.")
            return
        aud = self.service.audit_board(proj)
        b = aud.board
        lines = [
            f"Board envelope: {b.width_mm} x {b.height_mm} mm  (thickness {b.thickness_mm} mm)",
            f"Outline elements (Edge.Cuts): {b.outline_element_count}",
            f"Mounting holes ({len(aud.mounting_holes)}): "
            + (", ".join(f"{m.reference}@({m.x_mm},{m.y_mm})" for m in aud.mounting_holes) or "none detected"),
            f"Connectors ({len(aud.connectors)}): "
            + (", ".join(f"{c.reference} [{c.layer} {c.rotation_deg} deg]" for c in aud.connectors) or "none"),
            f"Footprints missing 3D model ({len(aud.missing_3d_refs)}): "
            + (", ".join(aud.missing_3d_refs) or "none"),
        ]
        if aud.warnings:
            lines += ["", "Validation Notes:"] + [f"  - {w}" for w in aud.warnings]
        self.out_box.setPlainText("\n".join(lines))

    def _export_step(self) -> None:
        if not self.ctx.current_project:
            return
        default = str(self.ctx.current_project.directory / f"{self.ctx.current_project.name}.step")
        p, _ = QFileDialog.getSaveFileName(self, "Export STEP", default, "STEP 3D (*.step *.stp)")
        if not p:
            return
        try:
            out = self.service.export_step(
                self.ctx.current_project, Path(p), self.ctx.cli(), board_only=self.board_only_chk.isChecked()
            )
        except KESError as exc:
            QMessageBox.critical(self, "STEP export failed", str(exc))
            return
        QMessageBox.information(self, "STEP exported", f"Saved STEP ({out.stat().st_size:,} bytes):\n{out}")
