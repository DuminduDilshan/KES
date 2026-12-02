"""Editable side-by-side Original vs Customized naming widget with templates & inline validation."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from application.ui_components import AdvancedDrawer
from application.ui_helpers import make_card
from modules.universal_zip_importer.models import (
    ComponentSelection,
    ParsedComponentCatalog,
    ValidationLevel,
    ZipNamingConfig,
)
from modules.universal_zip_importer.naming_manager import (
    build_default_naming,
    validate_zip_naming,
)


class NamingEditorWidget(QWidget):
    """Side-by-side Original vs Customized naming editor with presets and restore button."""

    naming_changed = Signal(object)  # ZipNamingConfig

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._selection = ComponentSelection()
        self._catalog = ParsedComponentCatalog()
        self._zip_path: Path | None = None
        self._programmatic = False
        self._error_labels: dict[str, QLabel] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        card, lay = make_card("Step 6 — Component Naming & Metadata Customization")

        # Guided essential grid (always visible)
        ess_grid = QGridLayout()
        ess_grid.setHorizontalSpacing(10)
        ess_grid.setVerticalSpacing(6)
        ess_grid.addWidget(QLabel("Field"), 0, 0)
        ess_grid.addWidget(QLabel("Customized Name (Editable)"), 0, 1)
        ess_grid.addWidget(QLabel("Original from ZIP"), 0, 2)
        ess_grid.addWidget(QLabel("Check"), 0, 3)
        self.sym_name_edit = self._add_row(ess_grid, 1, "Symbol Name:", "symbol_name")
        self.fp_name_edit = self._add_row(ess_grid, 2, "Footprint Name:", "footprint_name")
        self.mdl_name_edit = self._add_row(ess_grid, 3, "3D Model Base Name:", "model_base_name")
        ess_grid.setColumnStretch(1, 3)
        ess_grid.setColumnStretch(2, 2)
        ess_grid.setColumnStretch(3, 2)
        lay.addLayout(ess_grid)

        # Collapsible Advanced Drawer for templates, library nicknames & secondary metadata
        self.advanced_drawer = AdvancedDrawer("Advanced Naming, Templates & Metadata", expanded=False)
        adv_lay = self.advanced_drawer.content_layout()

        top = QHBoxLayout()
        top.addWidget(QLabel("Preset:"))
        self.preset_combo = QComboBox()
        self.preset_combo.addItem("Keep Original Names", "original")
        self.preset_combo.addItem("Prefer Manufacturer Part Number ({mpn})", "mpn")
        self.preset_combo.addItem("ZIP Archive Name ({zip})", "zip_stem")
        self.preset_combo.currentIndexChanged.connect(lambda _i: self._apply_preset())
        top.addWidget(self.preset_combo)

        top.addWidget(QLabel("Template ({orig},{mpn},{mfr},{pkg},{zip},{prefix}):"))
        self.template_edit = QLineEdit()
        self.template_edit.setPlaceholderText("e.g. {mfr}_{mpn} (optional)")
        top.addWidget(self.template_edit, 1)

        self.apply_tpl_btn = QPushButton("Apply Template")
        self.apply_tpl_btn.clicked.connect(lambda: self._apply_preset())
        self.restore_btn = QPushButton("Restore Original Names")
        self.restore_btn.clicked.connect(lambda: self.restore_original())
        top.addWidget(self.apply_tpl_btn)
        top.addWidget(self.restore_btn)
        adv_lay.addLayout(top)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        grid.addWidget(QLabel("Field"), 0, 0)
        grid.addWidget(QLabel("Customized Value (Editable)"), 0, 1)
        grid.addWidget(QLabel("Original from ZIP"), 0, 2)
        grid.addWidget(QLabel("Check"), 0, 3)

        self.sym_lib_edit = self._add_row(grid, 1, "Symbol Library:", "symbol_library")
        self.fp_lib_edit = self._add_row(grid, 2, "Footprint Library:", "footprint_library")
        self.ds_name_edit = self._add_row(grid, 3, "Datasheet Base Name:", "datasheet_name")
        self.ref_edit = self._add_row(grid, 4, "Reference Prefix:", "reference_prefix")
        self.val_edit = self._add_row(grid, 5, "Default Value:", "default_value")
        self.mfr_edit = self._add_row(grid, 6, "Manufacturer:", "manufacturer")
        self.mpn_edit = self._add_row(grid, 7, "MPN / Part Number:", "mpn")
        self.desc_edit = self._add_row(grid, 8, "Description:", "description")

        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 2)
        grid.setColumnStretch(3, 2)
        adv_lay.addLayout(grid)
        lay.addWidget(self.advanced_drawer)

        self.orig_labels: dict[str, QLabel] = {
            "symbol_name": self._orig_lbls[0],
            "footprint_name": self._orig_lbls[1],
            "model_base_name": self._orig_lbls[2],
            "symbol_library": self._orig_lbls[3],
            "footprint_library": self._orig_lbls[4],
            "datasheet_name": self._orig_lbls[5],
            "reference_prefix": self._orig_lbls[6],
            "default_value": self._orig_lbls[7],
            "manufacturer": self._orig_lbls[8],
            "mpn": self._orig_lbls[9],
            "description": self._orig_lbls[10],
        }
        root.addWidget(card)

    def _add_row(self, grid: QGridLayout, row: int, label: str, key: str) -> QLineEdit:
        if not hasattr(self, "_orig_lbls"):
            self._orig_lbls: list[QLabel] = []
        lbl = QLabel(label)
        edit = QLineEdit()
        edit.textChanged.connect(lambda _t: self._on_edited())
        orig = QLabel("-")
        orig.setStyleSheet("opacity: 0.75; background: transparent;")
        orig.setWordWrap(True)
        err = QLabel("")
        err.setStyleSheet("color: #f87171; background: transparent;")
        err.setWordWrap(True)
        grid.addWidget(lbl, row, 0)
        grid.addWidget(edit, row, 1)
        grid.addWidget(orig, row, 2)
        grid.addWidget(err, row, 3)
        self._orig_lbls.append(orig)
        self._error_labels[key] = err
        return edit

    def populate_from_selection(
        self,
        selection: ComponentSelection,
        catalog: ParsedComponentCatalog,
        zip_path: Path,
    ) -> None:
        self._selection = selection
        self._catalog = catalog
        self._zip_path = zip_path
        cfg = build_default_naming(selection, catalog, zip_path, preset="original")

        orig_sym_lib = selection.symbol.library_path.stem if selection.symbol else "-"
        orig_fp_lib = (
            selection.footprint.file_path.parent.stem
            if selection.footprint and selection.footprint.file_path.parent.suffix == ".pretty"
            else "-"
        )
        self.orig_labels["symbol_library"].setText(orig_sym_lib)
        self.orig_labels["symbol_name"].setText(selection.symbol.name if selection.symbol else "-")
        self.orig_labels["footprint_library"].setText(orig_fp_lib)
        self.orig_labels["footprint_name"].setText(selection.footprint.name if selection.footprint else "-")
        self.orig_labels["model_base_name"].setText(
            ", ".join(p.name for p in selection.models_3d) if selection.models_3d else "-"
        )
        self.orig_labels["datasheet_name"].setText(selection.datasheet.name if selection.datasheet else "-")
        self.orig_labels["reference_prefix"].setText(cfg.reference_prefix)
        self.orig_labels["default_value"].setText(cfg.default_value or "-")
        self.orig_labels["manufacturer"].setText(cfg.manufacturer or "-")
        self.orig_labels["mpn"].setText(cfg.mpn or "-")
        self.orig_labels["description"].setText(cfg.description or "-")

        self._apply_config(cfg)

    def _apply_config(self, cfg: ZipNamingConfig) -> None:
        self._programmatic = True
        try:
            self.sym_lib_edit.setText(cfg.symbol_library)
            self.sym_name_edit.setText(cfg.symbol_name)
            self.fp_lib_edit.setText(cfg.footprint_library)
            self.fp_name_edit.setText(cfg.footprint_name)
            self.mdl_name_edit.setText(cfg.model_base_name)
            self.ds_name_edit.setText(cfg.datasheet_name)
            self.ref_edit.setText(cfg.reference_prefix)
            self.val_edit.setText(cfg.default_value)
            self.mfr_edit.setText(cfg.manufacturer)
            self.mpn_edit.setText(cfg.mpn)
            self.desc_edit.setText(cfg.description)
        finally:
            self._programmatic = False
        self._refresh_inline_errors()
        self.naming_changed.emit(self.build_config())

    def _apply_preset(self) -> None:
        if self._zip_path is None:
            return
        preset = str(self.preset_combo.currentData() or "original")
        tpl = self.template_edit.text().strip()
        cfg = build_default_naming(
            self._selection,
            self._catalog,
            self._zip_path,
            preset=preset,
            custom_template=tpl,
            symbol_library=self.sym_lib_edit.text().strip() or "KES_Components",
            footprint_library=self.fp_lib_edit.text().strip() or "KES_Packages",
        )
        self._apply_config(cfg)

    def restore_original(self) -> None:
        if self._zip_path is None:
            return
        self.template_edit.clear()
        self.preset_combo.setCurrentIndex(0)
        cfg = build_default_naming(self._selection, self._catalog, self._zip_path, preset="original")
        self._apply_config(cfg)

    def build_config(self) -> ZipNamingConfig:
        ds_url = self._selection.symbol.datasheet if self._selection.symbol else ""
        return ZipNamingConfig(
            symbol_library=self.sym_lib_edit.text().strip(),
            symbol_name=self.sym_name_edit.text().strip(),
            footprint_library=self.fp_lib_edit.text().strip(),
            footprint_name=self.fp_name_edit.text().strip(),
            model_base_name=self.mdl_name_edit.text().strip(),
            datasheet_name=self.ds_name_edit.text().strip(),
            reference_prefix=self.ref_edit.text().strip(),
            default_value=self.val_edit.text(),
            description=self.desc_edit.text(),
            manufacturer=self.mfr_edit.text().strip(),
            mpn=self.mpn_edit.text().strip(),
            datasheet_url=ds_url,
            template_name=self.template_edit.text().strip() or str(self.preset_combo.currentData() or "original"),
        )

    def _refresh_inline_errors(self) -> None:
        for lbl in self._error_labels.values():
            lbl.setText("")
        issues = validate_zip_naming(self.build_config(), self._selection)
        for iss in issues:
            if iss.field in self._error_labels and iss.level == ValidationLevel.ERROR:
                self._error_labels[iss.field].setText(iss.message)

    def _on_edited(self) -> None:
        if self._programmatic:
            return
        self._refresh_inline_errors()
        self.naming_changed.emit(self.build_config())
