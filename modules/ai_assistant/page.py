"""AI & Datasheet Engineering Assistant UI page (spec §14)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_helpers import make_page_header
from core.exceptions import KESError
from core.services.ai_service import CircuitProposal, EngineeringAssistantService


class AIAssistantPage(QWidget):
    def __init__(self, ctx: ApplicationContext):
        super().__init__()
        self.ctx = ctx
        self.service = EngineeringAssistantService(ctx.db)
        self._proposal: CircuitProposal | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(
            make_page_header(
                "AI & Datasheet Assistant",
                "Offline-first datasheet extraction with [Page N] citations and approval-gated proposals. Never invents pinouts.",
            )
        )

        tabs = QTabWidget()
        tabs.addTab(self._build_datasheet_tab(), "Datasheet Ingestion & Cited Search")
        tabs.addTab(self._build_proposal_tab(), "Approval-Gated Circuit Proposal")
        lay.addWidget(tabs, 1)
        self._refresh_ds_combo()

    def _build_datasheet_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        top = QHBoxLayout()
        imp_btn = QPushButton("Ingest PDF Datasheet...")
        imp_btn.setObjectName("Primary")
        imp_btn.clicked.connect(self._ingest_pdf)
        self.ds_combo = QComboBox()
        rep_btn = QPushButton("Show Section Report")
        rep_btn.clicked.connect(self._show_report)
        top.addWidget(imp_btn)
        top.addWidget(QLabel("Datasheet:"))
        top.addWidget(self.ds_combo, 1)
        top.addWidget(rep_btn)
        lay.addLayout(top)

        qrow = QHBoxLayout()
        self.q_edit = QLineEdit()
        self.q_edit.setPlaceholderText("Ask for a rating, pin or operating condition (returns cited verbatim passages)...")
        ask_btn = QPushButton("Search Cited Facts")
        ask_btn.clicked.connect(self._ask)
        qrow.addWidget(self.q_edit, 1)
        qrow.addWidget(ask_btn)
        lay.addLayout(qrow)

        self.ds_out = QPlainTextEdit()
        self.ds_out.setReadOnly(True)
        lay.addWidget(self.ds_out, 1)
        return tab

    def _build_proposal_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        brow = QHBoxLayout()
        self.brief_edit = QLineEdit()
        self.brief_edit.setPlaceholderText("e.g., ESP32-S3 USB-C programming and 3.3 V power interface")
        gen_btn = QPushButton("Generate Grounded Proposal")
        gen_btn.setObjectName("Primary")
        gen_btn.clicked.connect(self._gen_proposal)
        brow.addWidget(self.brief_edit, 1)
        brow.addWidget(gen_btn)
        lay.addLayout(brow)

        self.prop_out = QPlainTextEdit()
        self.prop_out.setReadOnly(True)
        lay.addWidget(self.prop_out, 1)

        arow = QHBoxLayout()
        self.approve_chk = QCheckBox("I have reviewed all candidate parts, pin definitions and missing-data warnings")
        self.save_prop_btn = QPushButton("Save Approved Proposal to Project...")
        self.save_prop_btn.setEnabled(False)
        self.approve_chk.toggled.connect(self.save_prop_btn.setEnabled)
        self.save_prop_btn.clicked.connect(self._save_proposal)
        arow.addWidget(self.approve_chk, 1)
        arow.addWidget(self.save_prop_btn)
        lay.addLayout(arow)
        return tab

    def _refresh_ds_combo(self) -> None:
        self.ds_combo.clear()
        self.ds_combo.addItem("All ingested datasheets", None)
        for ds in self.service.list_datasheets():
            self.ds_combo.addItem(f"{ds.title} ({ds.page_count}p)", ds.id)

    def _ingest_pdf(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Select Component Datasheet PDF", "", "PDF (*.pdf)")
        if not p:
            return
        try:
            rep = self.service.ingest_pdf(p)
        except KESError as exc:
            QMessageBox.critical(self, "Datasheet ingestion failed", str(exc))
            return
        self._refresh_ds_combo()
        self._render_report(rep)

    def _show_report(self) -> None:
        ds_id = self.ds_combo.currentData()
        if ds_id is None:
            return
        self._render_report(self.service.build_datasheet_report(ds_id))

    def _render_report(self, rep) -> None:
        lines = [f"Datasheet: {rep.title} ({rep.page_count} page(s))"]
        if rep.low_confidence:
            lines.append("WARNING: Low text density — likely a scanned PDF; OCR / manual check required.")
        lines.append("\nExtracted Sections (verbatim with page citations):")
        for s in rep.sections:
            lines.append(f"  - {s.section} {s.citation}: {s.verbatim_excerpt}")
        if rep.missing_sections:
            lines.append("\nNot automatically located (check PDF manually): " + ", ".join(rep.missing_sections))
        self.ds_out.setPlainText("\n".join(lines))

    def _ask(self) -> None:
        try:
            ans = self.service.query_datasheets(self.q_edit.text(), datasheet_id=self.ds_combo.currentData())
        except KESError as exc:
            QMessageBox.warning(self, "Query", str(exc))
            return
        lines = [f"Query: {ans.query}", "\nManufacturer Datasheet Passages:"]
        lines += [f"  {f}" for f in ans.manufacturer_facts] or ["  (none)"]
        lines.append(f"\nAssistant Note:\n  {ans.interpretation}")
        if ans.missing_info_flags:
            lines += ["\nFlags:"] + [f"  ! {m}" for m in ans.missing_info_flags]
        self.ds_out.setPlainText("\n".join(lines))

    def _gen_proposal(self) -> None:
        try:
            prop = self.service.generate_circuit_proposal(self.brief_edit.text())
        except KESError as exc:
            QMessageBox.warning(self, "Proposal", str(exc))
            return
        self._proposal = prop
        self.approve_chk.setChecked(False)
        lines = [
            f"Brief: {prop.brief}",
            "\nCandidate Components (from KES DB):",
            *[f"  - {c}" for c in prop.candidate_components],
            "\nAuthoritative Symbol Pins:",
            *[f"  - {p}" for p in prop.verified_pin_table],
            "\nDatasheet References:",
            *[f"  - {d}" for d in prop.datasheet_references],
            "\nValidation Checklist:",
            *[f"  [ ] {v}" for v in prop.validation_checklist],
        ]
        if prop.missing_information:
            lines += ["\nMissing Information:"] + [f"  ! {m}" for m in prop.missing_information]
        self.prop_out.setPlainText("\n".join(lines))

    def _save_proposal(self) -> None:
        if self._proposal is None:
            return
        self._proposal.approved = self.approve_chk.isChecked()
        default_dir = str(self.ctx.current_project.directory) if self.ctx.current_project else ""
        p, _ = QFileDialog.getSaveFileName(self, "Save Approved Proposal", str(Path(default_dir) / "circuit_proposal.md"), "Markdown (*.md)")
        if not p:
            return
        try:
            self.service.save_approved_proposal(self._proposal, Path(p))
        except KESError as exc:
            QMessageBox.critical(self, "Approval required", str(exc))
            return
        QMessageBox.information(self, "Saved", f"Proposal saved to:\n{p}")
