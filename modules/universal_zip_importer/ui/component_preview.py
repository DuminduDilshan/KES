"""Multi-resource selector + visual Symbol / Footprint / 3D / Datasheet preview widget."""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from application.ui_helpers import make_card
from integrations.kicad_cli import KiCadCLI
from modules.component_manager.page import SvgPreviewWidget
from modules.lcsc_importer.preview_renderer import render_asset_previews
from modules.lcsc_importer.ui.model_3d_preview import Model3DPreviewWidget
from modules.universal_zip_importer.models import ComponentSelection, ParsedComponentCatalog


class ComponentPreviewWidget(QWidget):
    """Explicit symbol / footprint / 3D model / datasheet selectors + live visual previews."""

    selection_changed = Signal(object)  # ComponentSelection

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._catalog = ParsedComponentCatalog()
        self._cli: KiCadCLI | None = None
        self._preview_dir: Path | None = None
        self._updating = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        card, lay = make_card("Step 4 & 5 — Select Assets & Preview Symbol / Footprint / 3D")

        sel_grid = QGridLayout()
        sel_grid.setSpacing(6)

        sel_grid.addWidget(QLabel("Symbol:"), 0, 0)
        self.sym_combo = QComboBox()
        self.sym_combo.currentIndexChanged.connect(lambda _idx: self._on_selector_changed())
        sel_grid.addWidget(self.sym_combo, 0, 1)

        sel_grid.addWidget(QLabel("Footprint:"), 1, 0)
        self.fp_combo = QComboBox()
        self.fp_combo.currentIndexChanged.connect(lambda _idx: self._on_selector_changed())
        sel_grid.addWidget(self.fp_combo, 1, 1)

        sel_grid.addWidget(QLabel("Datasheet (PDF):"), 2, 0)
        ds_row = QHBoxLayout()
        self.ds_combo = QComboBox()
        self.ds_combo.currentIndexChanged.connect(lambda _idx: self._on_selector_changed())
        self.open_ds_btn = QPushButton("Open Datasheet")
        self.open_ds_btn.setEnabled(False)
        self.open_ds_btn.clicked.connect(lambda: self._open_selected_datasheet())
        ds_row.addWidget(self.ds_combo, 1)
        ds_row.addWidget(self.open_ds_btn)
        sel_grid.addLayout(ds_row, 2, 1)

        sel_grid.addWidget(QLabel("3D Models (checked will be linked):"), 0, 2, Qt.AlignmentFlag.AlignTop)
        self.mdl_list = QListWidget()
        self.mdl_list.setMaximumHeight(96)
        self.mdl_list.itemChanged.connect(lambda _item: self._on_selector_changed())
        sel_grid.addWidget(self.mdl_list, 0, 3, 3, 1)

        sel_grid.setColumnStretch(1, 2)
        sel_grid.setColumnStretch(3, 2)
        lay.addLayout(sel_grid)

        # 3 visual panes: Symbol SVG | Footprint SVG | 3D Wireframe/Shaded
        previews = QGridLayout()
        previews.setSpacing(10)

        sym_hdr = QLabel("Schematic Symbol Preview")
        sym_hdr.setStyleSheet("font-weight: 600; background: transparent;")
        fp_hdr = QLabel("PCB Footprint Preview")
        fp_hdr.setStyleSheet("font-weight: 600; background: transparent;")
        mdl_hdr = QLabel("3D Model Preview (Drag to Rotate)")
        mdl_hdr.setStyleSheet("font-weight: 600; background: transparent;")
        previews.addWidget(sym_hdr, 0, 0)
        previews.addWidget(fp_hdr, 0, 1)
        previews.addWidget(mdl_hdr, 0, 2)

        self.sym_svg = SvgPreviewWidget("No symbol selected")
        self.sym_svg.setMinimumSize(210, 180)
        self.fp_svg = SvgPreviewWidget("No footprint selected")
        self.fp_svg.setMinimumSize(210, 180)
        self.model_3d = Model3DPreviewWidget()
        self.model_3d.setMinimumSize(280, 200)

        previews.addWidget(self.sym_svg, 1, 0)
        previews.addWidget(self.fp_svg, 1, 1)
        previews.addWidget(self.model_3d, 1, 2)
        previews.setColumnStretch(0, 1)
        previews.setColumnStretch(1, 1)
        previews.setColumnStretch(2, 2)
        lay.addLayout(previews)

        self.meta_lbl = QLabel("Select a ZIP and analyze to inspect assets.")
        self.meta_lbl.setWordWrap(True)
        self.meta_lbl.setStyleSheet("background: transparent;")
        lay.addWidget(self.meta_lbl)

        root.addWidget(card)

    def set_cli(self, cli: KiCadCLI | None) -> None:
        self._cli = cli

    def set_catalog(
        self,
        catalog: ParsedComponentCatalog,
        selection: ComponentSelection,
        preview_dir: Path | None = None,
    ) -> None:
        self._catalog = catalog
        self._preview_dir = preview_dir
        self._updating = True
        try:
            self.sym_combo.clear()
            self.sym_combo.addItem("(None — skip symbol)", None)
            sym_idx = 0
            for i, sym in enumerate(catalog.symbols):
                label = f"{sym.name}  ({len(sym.pins)} pins, {sym.library_path.name})"
                self.sym_combo.addItem(label, i)
                if selection.symbol is sym or (
                    selection.symbol is not None
                    and sym.name == selection.symbol.name
                    and sym.library_path == selection.symbol.library_path
                ):
                    sym_idx = i + 1
            self.sym_combo.setCurrentIndex(sym_idx)

            self.fp_combo.clear()
            self.fp_combo.addItem("(None — skip footprint)", None)
            fp_idx = 0
            for i, fp in enumerate(catalog.footprints):
                label = f"{fp.name}  ({len(fp.pad_numbers)} pads, {fp.file_path.name})"
                self.fp_combo.addItem(label, i)
                if selection.footprint is fp or (
                    selection.footprint is not None and fp.file_path == selection.footprint.file_path
                ):
                    fp_idx = i + 1
            self.fp_combo.setCurrentIndex(fp_idx)

            self.mdl_list.clear()
            selected_set = {p.resolve() for p in selection.models_3d}
            for p in catalog.models_3d:
                item = QListWidgetItem(f"{p.name} ({p.stat().st_size:,} B)")
                item.setData(Qt.ItemDataRole.UserRole, p)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Checked if p.resolve() in selected_set else Qt.CheckState.Unchecked
                )
                self.mdl_list.addItem(item)

            self.ds_combo.clear()
            self.ds_combo.addItem("(None)", None)
            ds_idx = 0
            for i, ds in enumerate(catalog.datasheets):
                self.ds_combo.addItem(f"{ds.name} ({ds.stat().st_size:,} B)", i)
                if selection.datasheet is not None and ds.resolve() == selection.datasheet.resolve():
                    ds_idx = i + 1
            self.ds_combo.setCurrentIndex(ds_idx)
        finally:
            self._updating = False

        self.refresh_previews()

    def current_selection(self) -> ComponentSelection:
        sym_raw = self.sym_combo.currentData()
        sym = self._catalog.symbols[sym_raw] if isinstance(sym_raw, int) else None

        fp_raw = self.fp_combo.currentData()
        fp = self._catalog.footprints[fp_raw] if isinstance(fp_raw, int) else None

        ds_raw = self.ds_combo.currentData()
        ds = self._catalog.datasheets[ds_raw] if isinstance(ds_raw, int) else None

        models: list[Path] = []
        for idx in range(self.mdl_list.count()):
            item = self.mdl_list.item(idx)
            if item.checkState() == Qt.CheckState.Checked:
                p = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(p, Path):
                    models.append(p)

        return ComponentSelection(symbol=sym, footprint=fp, models_3d=models, datasheet=ds)

    def _on_selector_changed(self) -> None:
        if self._updating:
            return
        self.refresh_previews()
        self.selection_changed.emit(self.current_selection())

    def refresh_previews(self) -> None:
        sel = self.current_selection()
        self.open_ds_btn.setEnabled(sel.datasheet is not None and sel.datasheet.is_file())

        # Render symbol/footprint SVGs via KiCad CLI when available
        sym_file = sel.symbol.library_path if sel.symbol is not None else None
        fp_file: Path | None = None
        if sel.footprint is not None:
            fp_src = sel.footprint.file_path
            if fp_src.parent.suffix.lower() == ".pretty":
                fp_file = fp_src
            elif self._preview_dir is not None:
                pretty = self._preview_dir / "fp_stage.pretty"
                pretty.mkdir(parents=True, exist_ok=True)
                fp_file = pretty / fp_src.name
                shutil.copy2(fp_src, fp_file)

        sym_svg: Path | None = None
        fp_svg: Path | None = None
        if self._preview_dir is not None and self._cli is not None:
            self._preview_dir.mkdir(parents=True, exist_ok=True)
            sym_svg, fp_svg = render_asset_previews(
                sym_file, fp_file, [], self._preview_dir / "svgs", cli=self._cli
            )
            # When a .kicad_sym holds multiple symbols, pick the exact SVG for selected symbol
            if sel.symbol is not None:
                cand = self._preview_dir / "svgs" / "sym_svg" / f"{sel.symbol.name}.svg"
                if cand.is_file() and cand.stat().st_size > 0:
                    sym_svg = cand

        if sym_svg is not None:
            self.sym_svg.set_svg(sym_svg)
        elif sel.symbol is not None:
            self.sym_svg.set_svg(
                None,
                fallback=f"Symbol: {sel.symbol.name}\nPins: {len(sel.symbol.pins)}\n(KiCad CLI SVG unavailable)",
            )
        else:
            self.sym_svg.set_svg(None, fallback="No symbol selected")

        if fp_svg is not None:
            self.fp_svg.set_svg(fp_svg)
        elif sel.footprint is not None:
            self.fp_svg.set_svg(
                None,
                fallback=f"Footprint: {sel.footprint.name}\nPads: {len(sel.footprint.pad_numbers)}\n(KiCad CLI SVG unavailable)",
            )
        else:
            self.fp_svg.set_svg(None, fallback="No footprint selected")

        if sel.models_3d:
            info = self.model_3d.set_models(sel.models_3d)
            if info.valid and info.bbox_mm is not None:
                desc_3d = f"{info.fmt} ({info.bbox_mm[0]:.1f}×{info.bbox_mm[1]:.1f}×{info.bbox_mm[2]:.1f} mm)"
            elif info.valid:
                desc_3d = info.fmt
            else:
                desc_3d = info.error or "unparsed"
            mdl_txt = f"{len(sel.models_3d)} model(s) — {desc_3d}"
        else:
            self.model_3d.set_models([])
            mdl_txt = "None"

        parts = []
        if sel.symbol:
            parts.append(f"Symbol: {sel.symbol.name} ({len(sel.symbol.pins)} pins)")
        if sel.footprint:
            parts.append(f"Footprint: {sel.footprint.name} ({len(sel.footprint.pad_numbers)} pads)")
        parts.append(f"3D: {mdl_txt}")
        if self._catalog.inferred_manufacturer or self._catalog.inferred_mpn:
            parts.append(
                f"Meta: {self._catalog.inferred_manufacturer or '-'} / {self._catalog.inferred_mpn or '-'}"
            )
        self.meta_lbl.setText(" | ".join(parts))

    def _open_selected_datasheet(self) -> None:
        sel = self.current_selection()
        if sel.datasheet is not None and sel.datasheet.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(sel.datasheet)))
