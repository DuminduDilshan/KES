"""BOM & Procurement Manager UI page (spec §13)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_components import EmptyStateCard
from application.ui_helpers import make_card, make_page_header
from core.exceptions import KESError
from core.services.bom_service import BOMReport, BOMService


class AddPriceDialog(QDialog):
    def __init__(self, initial_mpn: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add Dated Supplier Quote")
        self.resize(460, 320)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.mpn = QLineEdit(initial_mpn)
        self.sup = QLineEdit("DigiKey")
        self.spn = QLineEdit()
        self.price = QDoubleSpinBox()
        self.price.setDecimals(4)
        self.price.setRange(0.0, 1e6)
        self.curr = QLineEdit("USD")
        self.qbreak = QSpinBox()
        self.qbreak.setRange(1, 1_000_000)
        self.url = QLineEdit()
        self.url.setPlaceholderText("https://... or distributor quote ID")
        self.tax_chk = QCheckBox("Unit price includes taxes & shipping")
        form.addRow("Exact MPN:", self.mpn)
        form.addRow("Supplier:", self.sup)
        form.addRow("Exact Supplier PN:", self.spn)
        form.addRow("Unit price:", self.price)
        form.addRow("Currency:", self.curr)
        form.addRow("Quantity break:", self.qbreak)
        form.addRow("Source URL / Quote:", self.url)
        form.addRow("", self.tax_chk)
        lay.addLayout(form)
        btns = QHBoxLayout()
        btns.addStretch()
        c = QPushButton("Cancel")
        c.clicked.connect(self.reject)
        ok = QPushButton("Save Price Record")
        ok.setObjectName("Primary")
        ok.clicked.connect(self.accept)
        btns.addWidget(c)
        btns.addWidget(ok)
        lay.addLayout(btns)


class BOMManagerPage(QWidget):
    def __init__(self, ctx: ApplicationContext):
        super().__init__()
        self.ctx = ctx
        self.service = BOMService(ctx.db)
        self._report: BOMReport | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(
            make_page_header(
                "BOM & Procurement Manager",
                "Extract grouped BOMs, flag missing MPNs/footprints, record source-dated pricing and export CSV/XLSX.",
            )
        )

        self.empty_proj_card = EmptyStateCard(
            "No KiCad Project Open",
            "Open a KiCad project from the top bar or Projects page to extract grouped BOMs and supplier pricing.",
            "Open BOM Tutorial / Wait",
        )
        self.empty_proj_card.action_btn.setVisible(False)
        self.empty_proj_card.setVisible(self.ctx.current_project is None)
        self.ctx.project_changed.connect(lambda p: self.empty_proj_card.setVisible(p is None))
        lay.addWidget(self.empty_proj_card)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Boards:"))
        self.qty_spin = QSpinBox()
        self.qty_spin.setRange(1, 100_000)
        self.qty_spin.setValue(1)
        self.qty_spin.valueChanged.connect(self.refresh)
        gen_btn = QPushButton("Generate BOM")
        gen_btn.setObjectName("Primary")
        gen_btn.clicked.connect(self.refresh)
        price_btn = QPushButton("Add Supplier Price...")
        price_btn.clicked.connect(self._add_price)
        csv_btn = QPushButton("Export CSV...")
        csv_btn.clicked.connect(self._export_csv)
        xlsx_btn = QPushButton("Export XLSX...")
        xlsx_btn.clicked.connect(self._export_xlsx)
        bar.addWidget(self.qty_spin)
        bar.addWidget(gen_btn)
        bar.addWidget(price_btn)
        bar.addWidget(csv_btn)
        bar.addWidget(xlsx_btn)
        bar.addStretch()
        self.total_lbl = QLabel("Subtotal: —")
        bar.addWidget(self.total_lbl)
        lay.addLayout(bar)

        split = QSplitter()
        tcard, tlay = make_card("Grouped Bill of Materials")
        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels(
            ["Refs", "Qty", "Value", "Footprint", "Manufacturer", "MPN", "Supplier PN", "Unit", "Extended", "Price Date"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tlay.addWidget(self.table)
        split.addWidget(tcard)

        wcard, wlay = make_card("Audit & Procurement Warnings")
        self.warn_box = QPlainTextEdit()
        self.warn_box.setReadOnly(True)
        wlay.addWidget(self.warn_box)
        split.addWidget(wcard)
        split.setSizes([720, 300])
        lay.addWidget(split, 1)

        self.ctx.project_changed.connect(lambda _: self.refresh())
        self.refresh()

    def refresh(self) -> None:
        proj = self.ctx.current_project
        self.table.setRowCount(0)
        if proj is None:
            self._report = None
            self.total_lbl.setText("Subtotal: —")
            self.warn_box.setPlainText("Open a project to generate its BOM.")
            return
        rep = self.service.generate_bom(proj, board_qty=self.qty_spin.value())
        self._report = rep
        self.total_lbl.setText(f"Subtotal ({rep.currency}): {rep.subtotal:.2f}")
        self.table.setRowCount(len(rep.lines))
        for r, ln in enumerate(rep.lines):
            vals = [
                ln.refs_str,
                str(ln.quantity),
                ln.value,
                ln.footprint or "(MISSING)",
                ln.manufacturer or "(unknown)",
                ln.part_number or "(MISSING)",
                f"{ln.supplier}:{ln.supplier_part_number}" if ln.supplier_part_number else "—",
                f"{ln.unit_price:.4f}" if ln.unit_price is not None else "—",
                f"{ln.extended_price:.2f}" if ln.extended_price is not None else "—",
                ln.price_retrieved_at or "—",
            ]
            for c, txt in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(txt))

        notes = [f"Unique BOM lines: {len(rep.lines)}"]
        if rep.missing_mpn_refs:
            notes.append("Missing MPN: " + ", ".join(rep.missing_mpn_refs))
        if rep.missing_footprint_refs:
            notes.append("Missing footprint: " + ", ".join(rep.missing_footprint_refs))
        if rep.inconsistencies:
            notes.extend(rep.inconsistencies)
        notes.append("Substitute rule: never replace based only on nominal value/package — verify ratings, pinout, tolerance & temp range.")
        self.warn_box.setPlainText("\n\n".join(notes))

    def _add_price(self) -> None:
        mpn = ""
        row = self.table.currentRow()
        if row >= 0 and self._report and row < len(self._report.lines):
            mpn = self._report.lines[row].part_number
        dlg = AddPriceDialog(mpn, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.service.record_supplier_price(
                part_number=dlg.mpn.text(),
                supplier_name=dlg.sup.text(),
                supplier_part_number=dlg.spn.text(),
                unit_price=dlg.price.value(),
                currency=dlg.curr.text(),
                quantity_break=dlg.qbreak.value(),
                source_url=dlg.url.text(),
                taxes_shipping_included=dlg.tax_chk.isChecked(),
            )
        except KESError as exc:
            QMessageBox.critical(self, "Invalid price record", str(exc))
            return
        self.refresh()

    def _export_csv(self) -> None:
        if not self._report:
            return
        p, _ = QFileDialog.getSaveFileName(self, "Export BOM CSV", f"{self._report.project_name}_BOM.csv", "CSV (*.csv)")
        if p:
            self.service.export_csv(self._report, Path(p))
            QMessageBox.information(self, "Exported", f"Saved CSV to:\n{p}")

    def _export_xlsx(self) -> None:
        if not self._report:
            return
        p, _ = QFileDialog.getSaveFileName(self, "Export BOM XLSX", f"{self._report.project_name}_BOM.xlsx", "Excel (*.xlsx)")
        if p:
            self.service.export_xlsx(self._report, Path(p))
            QMessageBox.information(self, "Exported", f"Saved XLSX to:\n{p}")
