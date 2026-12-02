"""Component Library Manager UI page (spec §8.7, §8.8, §18.3)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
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
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_helpers import make_card, make_page_header
from core.exceptions import KESError
from core.services.component_service import ComponentDetail, ComponentFilter, ComponentService
from database.models import VERIFICATION_STATES
from modules.component_manager.import_dialog import LibraryImportDialog


class SvgPreviewWidget(QWidget):
    """Aspect-ratio preserving SVG viewer with explicit fallback text."""

    def __init__(self, empty_text: str):
        super().__init__()
        self._renderer: QSvgRenderer | None = None
        self._empty_text = empty_text
        self._caption = ""
        self.setMinimumHeight(150)

    def set_svg(self, svg_path: Path | None, fallback: str = "") -> None:
        self._renderer = None
        self._caption = fallback
        if svg_path and svg_path.is_file():
            r = QSvgRenderer(str(svg_path))
            if r.isValid():
                self._renderer = r
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(8, 8, -8, -8)
        if self._renderer is None:
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._caption or self._empty_text)
            return
        size = self._renderer.defaultSize()
        if size.isEmpty():
            self._renderer.render(painter, rect)
            return
        scaled = size.scaled(rect.size(), Qt.AspectRatioMode.KeepAspectRatio)
        x = rect.x() + (rect.width() - scaled.width()) / 2
        y = rect.y() + (rect.height() - scaled.height()) / 2
        from PySide6.QtCore import QRectF

        self._renderer.render(painter, QRectF(x, y, scaled.width(), scaled.height()))


class ComponentManagerPage(QWidget):
    def __init__(self, ctx: ApplicationContext, navigate: Callable[[str], None] | None = None):
        super().__init__()
        self.ctx = ctx
        self._navigate = navigate
        self.service = ComponentService(ctx.db)
        self._current_detail: ComponentDetail | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(10)
        root.addWidget(
            make_page_header(
                "Component Library Manager",
                "Import, search, preview and register symbols, footprints and 3D models. "
                "Previews never imply verification unless explicitly checked.",
            )
        )

        # Top search bar + Import button
        top = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "Search by part number, manufacturer, description, package, symbol, footprint, supplier PN or tag..."
        )
        self.search_edit.textChanged.connect(self.refresh_results)
        self.exact_chk = QCheckBox("Exact match")
        self.exact_chk.toggled.connect(self.refresh_results)
        add_btn = QPushButton("+ Add Component...")
        add_btn.setObjectName("Primary")
        add_btn.setEnabled(self._navigate is not None)
        add_btn.clicked.connect(lambda: self._navigate("Add Component") if self._navigate else None)
        import_btn = QPushButton("Import Library...")
        import_btn.clicked.connect(self.open_import_dialog)
        lcsc_btn = QPushButton("Import from LCSC...")
        lcsc_btn.setEnabled(self._navigate is not None)
        lcsc_btn.clicked.connect(lambda: self._navigate("LCSC Importer") if self._navigate else None)
        zip_btn = QPushButton("Import from ZIP...")
        zip_btn.setEnabled(self._navigate is not None)
        zip_btn.clicked.connect(lambda: self._navigate("ZIP Importer") if self._navigate else None)
        top.addWidget(self.search_edit, 1)
        top.addWidget(self.exact_chk)
        top.addWidget(add_btn)
        top.addWidget(lcsc_btn)
        top.addWidget(zip_btn)
        top.addWidget(import_btn)
        root.addLayout(top)

        vsplit = QSplitter(Qt.Orientation.Vertical)

        # Upper area: Filters (left) | Results table (right)
        upper = QSplitter(Qt.Orientation.Horizontal)
        fcard, flay = make_card("Filters")
        fform = QFormLayout()
        self.mfr_combo = QComboBox()
        self.pkg_combo = QComboBox()
        self.lib_combo = QComboBox()
        self.status_combo = QComboBox()
        self.status_combo.addItem("Any", "")
        for st in VERIFICATION_STATES:
            self.status_combo.addItem(st, st)
        for cb in (self.mfr_combo, self.pkg_combo, self.lib_combo, self.status_combo):
            cb.currentIndexChanged.connect(self.refresh_results)
        fform.addRow("Manufacturer:", self.mfr_combo)
        fform.addRow("Package:", self.pkg_combo)
        fform.addRow("Library:", self.lib_combo)
        fform.addRow("Status:", self.status_combo)
        flay.addLayout(fform)
        reset_btn = QPushButton("Reset Filters")
        reset_btn.clicked.connect(self._reset_filters)
        flay.addWidget(reset_btn)
        flay.addStretch()
        fcard.setMaximumWidth(270)
        upper.addWidget(fcard)

        rcard, rlay = make_card("Components")
        self.results_table = QTableWidget(0, 6)
        self.results_table.setHorizontalHeaderLabels(
            ["Part Number", "Manufacturer", "Package", "Symbol", "Footprint", "Verification"]
        )
        self.results_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.results_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.results_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.results_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.results_table.itemSelectionChanged.connect(self._on_select)
        rlay.addWidget(self.results_table)
        upper.addWidget(rcard)
        upper.setSizes([230, 850])
        vsplit.addWidget(upper)

        # Lower area: Previews + detail tabs
        lower = QSplitter(Qt.Orientation.Vertical)

        prev_row = QWidget()
        play = QHBoxLayout(prev_row)
        play.setContentsMargins(0, 0, 0, 0)
        scard, slay = make_card("Symbol Preview (unverified unless checked)")
        self.sym_preview = SvgPreviewWidget("Select a component to preview its symbol")
        slay.addWidget(self.sym_preview)
        pcard, pklay = make_card("Footprint Preview (unverified unless checked)")
        self.fp_preview = SvgPreviewWidget("Select a component to preview its footprint")
        pklay.addWidget(self.fp_preview)
        mcard, mlay = make_card("3D Model")
        self.model_lbl = QLabel("No component selected.")
        self.model_lbl.setWordWrap(True)
        self.model_lbl.setStyleSheet("background: transparent;")
        mlay.addWidget(self.model_lbl)
        mlay.addStretch()
        play.addWidget(scard, 2)
        play.addWidget(pcard, 2)
        play.addWidget(mcard, 1)
        lower.addWidget(prev_row)

        self.tabs = QTabWidget()
        self.params_text = QPlainTextEdit()
        self.params_text.setReadOnly(True)
        self.paths_text = QPlainTextEdit()
        self.paths_text.setReadOnly(True)

        ds_tab = QWidget()
        dslay = QHBoxLayout(ds_tab)
        self.ds_lbl = QLabel("No datasheet linked.")
        self.ds_lbl.setWordWrap(True)
        self.open_ds_btn = QPushButton("Open Datasheet")
        self.open_ds_btn.setEnabled(False)
        self.open_ds_btn.clicked.connect(self._open_datasheet)
        dslay.addWidget(self.ds_lbl, 1)
        dslay.addWidget(self.open_ds_btn)

        ver_tab = QWidget()
        vlay = QHBoxLayout(ver_tab)
        self.ver_lbl = QLabel("Select a component to run structural checks.")
        self.ver_lbl.setWordWrap(True)
        self.check_btn = QPushButton("Run Structural Check")
        self.check_btn.setEnabled(False)
        self.check_btn.clicked.connect(self._run_checks)
        vlay.addWidget(self.ver_lbl, 1)
        vlay.addWidget(self.check_btn)

        self.tabs.addTab(self.params_text, "Parameters")
        self.tabs.addTab(ds_tab, "Datasheet")
        self.tabs.addTab(self.paths_text, "Library Paths")
        self.tabs.addTab(ver_tab, "Verification")
        lower.addWidget(self.tabs)
        lower.setSizes([210, 140])

        vsplit.addWidget(lower)
        vsplit.setSizes([340, 350])
        root.addWidget(vsplit, 1)

        self.refresh_facets()
        self.refresh_results()

    # ---------------------------------------------------------------- actions
    def open_import_dialog(self) -> None:
        dlg = LibraryImportDialog(self.ctx, self)
        if dlg.exec() == LibraryImportDialog.DialogCode.Accepted and dlg.result_info:
            r = dlg.result_info
            self.ctx.status_message.emit(
                f"Imported {r.imported_components} component(s) into {r.destination.name}"
            )
            self.refresh_facets()
            self.refresh_results()

    def refresh_facets(self) -> None:
        facets = self.service.distinct_facets()
        for combo, values in (
            (self.mfr_combo, facets["manufacturers"]),
            (self.pkg_combo, facets["packages"]),
            (self.lib_combo, facets["libraries"]),
        ):
            cur = combo.currentData() or ""
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("Any", "")
            for v in values:
                combo.addItem(v, v)
            idx = combo.findData(cur)
            combo.setCurrentIndex(max(idx, 0))
            combo.blockSignals(False)

    def _reset_filters(self) -> None:
        self.search_edit.clear()
        self.exact_chk.setChecked(False)
        for cb in (self.mfr_combo, self.pkg_combo, self.lib_combo, self.status_combo):
            cb.setCurrentIndex(0)
        self.refresh_results()

    def refresh_results(self) -> None:
        flt = ComponentFilter(
            query=self.search_edit.text(),
            exact=self.exact_chk.isChecked(),
            manufacturer=self.mfr_combo.currentData() or "",
            package=self.pkg_combo.currentData() or "",
            library=self.lib_combo.currentData() or "",
            verified_status=self.status_combo.currentData() or "",
        )
        rows = self.service.search(flt)
        self.results_table.setRowCount(len(rows))
        for r, comp in enumerate(rows):
            sym = f"{comp.symbol_library}:{comp.symbol_name}" if comp.symbol_name else "(unknown)"
            fp = f"{comp.footprint_library}:{comp.footprint_name}" if comp.footprint_name else "(unknown)"
            vals = [
                comp.part_number,
                comp.manufacturer or "(unknown)",
                comp.package or "(unknown)",
                sym,
                fp,
                comp.verified_status,
            ]
            for col, text in enumerate(vals):
                it = QTableWidgetItem(text)
                it.setData(Qt.ItemDataRole.UserRole, comp.id)
                self.results_table.setItem(r, col, it)

    def _on_select(self) -> None:
        items = self.results_table.selectedItems()
        if not items:
            return
        comp_id = items[0].data(Qt.ItemDataRole.UserRole)
        detail = self.service.get_detail(comp_id)
        self._current_detail = detail
        c = detail.component

        sup_txt = ", ".join(f"{s}:{pn}" for s, pn in detail.suppliers) or "(unknown)"
        self.params_text.setPlainText(
            f"Part Number:   {c.part_number}\n"
            f"Manufacturer:  {c.manufacturer or '(unknown)'}\n"
            f"Package:       {c.package or '(unknown)'}\n"
            f"Description:   {c.description or '(unknown)'}\n"
            f"Pins / Pads:   {c.pin_count} pins, {c.pad_count} pads\n"
            f"Suppliers:     {sup_txt}\n"
            f"Tags:          {', '.join(detail.tags) or '(none)'}\n"
            f"Verification:  {c.verified_status}  (Note: not verified against datasheet unless engineering_verified)\n"
            f"Import Source: {c.source}"
        )
        self.paths_text.setPlainText(
            f"Symbol library:    {detail.symbol_lib_path or '(none)'}\n"
            f"Footprint library: {detail.footprint_lib_dir or '(none)'}\n"
            f"Footprint file:    {c.footprint_file or '(none)'}\n"
            f"3D model:          {c.model_path or '(none)'}"
        )

        if c.model_path and Path(c.model_path).is_file():
            mp = Path(c.model_path)
            self.model_lbl.setText(
                f"File: {mp.name}\nFormat: {mp.suffix.upper().lstrip('.')}\n"
                f"Size: {mp.stat().st_size:,} bytes\n"
                "(Scale/orientation must be checked in KiCad 3D viewer)"
            )
        else:
            self.model_lbl.setText("No 3D model associated.")

        ds = c.datasheet_path or c.datasheet_url
        self.ds_lbl.setText(ds or "No datasheet linked.")
        self.open_ds_btn.setEnabled(bool(ds))
        self.check_btn.setEnabled(True)
        self.ver_lbl.setText(f"Current state: {c.verified_status}")

        # Render SVG previews when KiCad CLI is available
        if self.ctx.kicad is not None:
            try:
                cli = self.ctx.cli()
                sym_svg = self.service.render_symbol_svg(detail, cli)
                fp_svg = self.service.render_footprint_svg(detail, cli)
            except KESError as exc:
                sym_svg = fp_svg = None
                self.sym_preview.set_svg(None, f"Preview error: {exc}")
                self.fp_preview.set_svg(None, f"Preview error: {exc}")
            else:
                self.sym_preview.set_svg(sym_svg, "No symbol associated")
                self.fp_preview.set_svg(fp_svg, "No footprint associated")
        else:
            self.sym_preview.set_svg(None, "KiCad CLI not configured — SVG preview unavailable")
            self.fp_preview.set_svg(None, "KiCad CLI not configured — SVG preview unavailable")

    def _open_datasheet(self) -> None:
        if not self._current_detail:
            return
        c = self._current_detail.component
        if c.datasheet_path and Path(c.datasheet_path).is_file():
            if os.name == "nt":
                os.startfile(c.datasheet_path)  # type: ignore[attr-defined]
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(c.datasheet_path))
        elif c.datasheet_url:
            QDesktopServices.openUrl(QUrl(c.datasheet_url))

    def _run_checks(self) -> None:
        if not self._current_detail:
            return
        state, notes = self.service.run_structural_checks(self._current_detail.component.id)
        self.ver_lbl.setText(f"State: {state}\n" + " ".join(notes))
        self.refresh_results()
        QMessageBox.information(self, "Structural check complete", f"New state: {state}\n\n" + "\n".join(notes))
