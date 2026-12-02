"""Manufacturing Center UI page (spec §16)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_components import EmptyStateCard
from application.ui_helpers import make_card, make_page_header
from core.exceptions import KESError
from core.services.manufacturing_service import ManufacturingService, ManufacturingSettings


class ManufacturingPage(QWidget):
    def __init__(self, ctx: ApplicationContext):
        super().__init__()
        self.ctx = ctx
        self.service = ManufacturingService(ctx.db)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(
            make_page_header(
                "Manufacturing Center",
                "Runs pre-flight ERC & DRC, verifies non-empty Gerbers/drills/BOM/positions/STEP and packages a release archive.",
            )
        )

        self.empty_proj_card = EmptyStateCard(
            "No KiCad Project Open",
            "Open a KiCad project from the top Project Bar before running pre-flight ERC/DRC and generating Gerbers.",
            "Ready",
        )
        self.empty_proj_card.action_btn.setVisible(False)
        self.empty_proj_card.setVisible(self.ctx.current_project is None)
        self.ctx.project_changed.connect(lambda p: self.empty_proj_card.setVisible(p is None))
        lay.addWidget(self.empty_proj_card)

        scard, slay = make_card("Manufacturing Export Settings")
        form = QFormLayout()
        self.step_chk = QCheckBox("Include STEP 3D assembly model")
        self.step_chk.setChecked(True)
        self.arch_chk = QCheckBox("Include full KiCad project archive ZIP")
        self.arch_chk.setChecked(True)
        self.jlcpcb_chk = QCheckBox("Include turnkey JLCPCB/PCBWay BOM + CPL CSVs")
        self.jlcpcb_chk.setChecked(True)
        self.waiver_edit = QLineEdit()
        self.waiver_edit.setPlaceholderText("Leave blank to block on any ERC/DRC error (recommended)")
        form.addRow("", self.step_chk)
        form.addRow("", self.arch_chk)
        form.addRow("", self.jlcpcb_chk)
        form.addRow("Explicit engineering waiver:", self.waiver_edit)
        slay.addLayout(form)

        brow = QHBoxLayout()
        self.gen_btn = QPushButton("Run Pre-Flight & Generate Manufacturing Package...")
        self.gen_btn.setObjectName("Primary")
        self.gen_btn.clicked.connect(self._generate)
        brow.addWidget(self.gen_btn)
        brow.addStretch()
        slay.addLayout(brow)
        lay.addWidget(scard)

        lcard, llay = make_card("Release Output Log")
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        llay.addWidget(self.log_box)
        lay.addWidget(lcard, 1)

        self.ctx.project_changed.connect(lambda p: self.gen_btn.setEnabled(p is not None))
        self.gen_btn.setEnabled(self.ctx.current_project is not None)

    def _generate(self) -> None:
        if not self.ctx.current_project:
            return
        dest = QFileDialog.getExistingDirectory(
            self, "Select Output Folder for Manufacturing Package", str(self.ctx.current_project.directory)
        )
        if not dest:
            return
        settings = ManufacturingSettings(
            include_step=self.step_chk.isChecked(),
            include_project_archive=self.arch_chk.isChecked(),
            include_jlcpcb_assembly=self.jlcpcb_chk.isChecked(),
            override_violations_reason=self.waiver_edit.text().strip(),
        )
        out_dir = Path(dest) / f"{self.ctx.current_project.name}_fab"
        try:
            pkg = self.service.generate_package(self.ctx.current_project, self.ctx.cli(), out_dir, settings)
        except KESError as exc:
            QMessageBox.critical(self, "Manufacturing export blocked / failed", str(exc))
            return

        lines = [
            f"Package ZIP: {pkg.package_zip}",
            f"KiCad CLI:   {pkg.kicad_version}",
            f"ERC:         {pkg.erc.error_count} error(s), {pkg.erc.warning_count} warning(s)",
            f"DRC:         {pkg.drc.error_count} error(s), {pkg.drc.warning_count} warning(s), {pkg.drc.unconnected_count} unrouted",
            f"\nVerified non-empty files ({len(pkg.generated_files)}):",
            *[f"  - {f.relative_to(pkg.output_dir).as_posix()} ({f.stat().st_size:,} B)" for f in pkg.generated_files],
        ]
        self.log_box.setPlainText("\n".join(lines))
        QMessageBox.information(self, "Manufacturing package ready", f"Created:\n{pkg.package_zip}")
