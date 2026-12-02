"""KES v2.1 LCSC Component Importer UI page."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_components import AdvancedDrawer
from application.ui_helpers import make_card, make_page_header
from core import paths
from core.exceptions import KESError
from modules.component_manager.page import SvgPreviewWidget
from modules.lcsc_importer.importer_controller import LCSCImporterController, PreparedStaging
from modules.lcsc_importer.lcsc_backend import validate_lcsc_id
from modules.lcsc_importer.models import (
    CollisionAction,
    ImportScope,
    ImportSummary,
    ImportTarget,
    NamingConfig,
    NamingPreset,
    StagedAssets,
    ValidationLevel,
    ValidationReport,
)
from modules.lcsc_importer.naming_manager import build_naming_from_preset
from modules.lcsc_importer.preview_renderer import render_asset_previews
from modules.lcsc_importer.ui.model_3d_preview import Model3DPreviewWidget


class _RetrieveWorker(QThread):
    finished_ok = Signal(object, object)  # StagedAssets, BackendRunResult
    failed = Signal(str)

    def __init__(self, controller: LCSCImporterController, lcsc_id: str):
        super().__init__()
        self.controller = controller
        self.lcsc_id = lcsc_id

    def run(self) -> None:
        try:
            assets, run_res = self.controller.retrieve_component(self.lcsc_id, include_svg=True)
            self.finished_ok.emit(assets, run_res)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class LCSCImporterPage(QWidget):
    """Interactive workflow to retrieve, preview, rename, validate & install LCSC parts."""

    def __init__(self, ctx: ApplicationContext):
        super().__init__()
        self.ctx = ctx
        self._cli_cache = None
        self.controller = LCSCImporterController(ctx.db, ctx.settings, cli=self._safe_cli())
        self._assets: StagedAssets | None = None
        self._prepared: PreparedStaging | None = None
        self._last_validation: ValidationReport | None = None
        self._worker: _RetrieveWorker | None = None
        self._programmatic_edit = False

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(10)
        root.addWidget(
            make_page_header(
                "LCSC Component Importer",
                "Retrieve LCSC / EasyEDA parts in isolation, preview Symbol/Footprint/3D, edit linked names, validate & install safely.",
            )
        )

        # Top retrieve & quick-action bar (always visible without scrolling)
        tcard, tlay = make_card("Step 1 — Retrieve & Actions")
        trow = QHBoxLayout()
        trow.addWidget(QLabel("LCSC Part Number:"))
        self.lcsc_edit = QLineEdit()
        self.lcsc_edit.setPlaceholderText("e.g. C2040")
        self.lcsc_edit.returnPressed.connect(self.start_retrieve)
        self.retrieve_btn = QPushButton("Retrieve")
        self.retrieve_btn.clicked.connect(self.start_retrieve)
        self.validate_btn = QPushButton("Validate")
        self.validate_btn.setEnabled(False)
        self.validate_btn.clicked.connect(lambda: self.run_validation())
        self.import_btn = QPushButton("Import")
        self.import_btn.setObjectName("Primary")
        self.import_btn.setEnabled(False)
        self.import_btn.clicked.connect(lambda: self.run_import())
        self.cancel_btn = QPushButton("Cancel / Clear")
        self.cancel_btn.clicked.connect(self.clear_staging)
        self.logs_btn = QPushButton("Show Logs")
        self.logs_btn.setCheckable(True)
        self.logs_btn.toggled.connect(self._toggle_logs)
        trow.addWidget(self.lcsc_edit, 1)
        trow.addWidget(self.retrieve_btn)
        trow.addWidget(self.validate_btn)
        trow.addWidget(self.import_btn)
        trow.addWidget(self.cancel_btn)
        trow.addWidget(self.logs_btn)
        tlay.addLayout(trow)

        srow = QHBoxLayout()
        self.backend_lbl = QLabel()
        self.backend_lbl.setStyleSheet("background: transparent;")
        self.top_status_lbl = QLabel("Enter an LCSC part number and click Retrieve.")
        self.top_status_lbl.setStyleSheet("background: transparent; color: #9aa0a6;")
        srow.addWidget(self.backend_lbl)
        srow.addStretch()
        srow.addWidget(self.top_status_lbl)
        tlay.addLayout(srow)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        tlay.addWidget(self.progress)

        self.logs_box = QPlainTextEdit()
        self.logs_box.setReadOnly(True)
        self.logs_box.setMaximumHeight(110)
        self.logs_box.setVisible(False)
        tlay.addWidget(self.logs_box)
        root.addWidget(tcard)

        self.tabs = QTabWidget()
        self.workflow_scroll = QScrollArea()
        self.workflow_scroll.setWidgetResizable(True)
        self.workflow_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        wf_host = QWidget()
        wlay = QVBoxLayout(wf_host)
        wlay.setSpacing(10)

        # Preview card
        pcard, play = make_card("Step 2 — Symbol, Footprint & 3D Previews")
        pgrid = QGridLayout()
        self.sym_preview = SvgPreviewWidget("No symbol staged")
        self.fp_preview = SvgPreviewWidget("No footprint staged")
        self.mdl_preview = Model3DPreviewWidget()
        self.sym_preview.setMinimumHeight(210)
        self.fp_preview.setMinimumHeight(210)
        self.mdl_preview.setMinimumHeight(210)
        pgrid.addWidget(QLabel("Schematic Symbol Preview"), 0, 0)
        pgrid.addWidget(QLabel("PCB Footprint Preview"), 0, 1)
        pgrid.addWidget(QLabel("3D Model Preview"), 0, 2)
        pgrid.addWidget(self.sym_preview, 1, 0)
        pgrid.addWidget(self.fp_preview, 1, 1)
        pgrid.addWidget(self.mdl_preview, 1, 2)
        pgrid.setColumnStretch(0, 1)
        pgrid.setColumnStretch(1, 1)
        pgrid.setColumnStretch(2, 2)
        play.addLayout(pgrid)

        mrow = QHBoxLayout()
        self.meta_lbl = QLabel("Retrieve an LCSC component to inspect source metadata and previews.")
        self.meta_lbl.setWordWrap(True)
        self.meta_lbl.setStyleSheet("background: transparent;")
        self.datasheet_btn = QPushButton("Open Datasheet URL")
        self.datasheet_btn.setEnabled(False)
        self.datasheet_btn.clicked.connect(self._open_datasheet_url)
        mrow.addWidget(self.meta_lbl, 1)
        mrow.addWidget(self.datasheet_btn)
        play.addLayout(mrow)
        wlay.addWidget(pcard)

        # Destination & Naming card (Guided essentials upfront + AdvancedDrawer)
        ncard, nlay = make_card("Step 3 — Destination & Naming")
        dest_row = QHBoxLayout()
        self.scope_proj_radio = QRadioButton("Project-local (KES_Libraries)")
        self.scope_global_radio = QRadioButton("Global KES Library")
        self.scope_proj_radio.toggled.connect(self._invalidate_validation)
        self.scope_global_radio.toggled.connect(self._invalidate_validation)
        dest_row.addWidget(self.scope_proj_radio)
        dest_row.addWidget(self.scope_global_radio)
        dest_row.addStretch()
        nlay.addLayout(dest_row)

        nform = QFormLayout()
        self.field_widgets: dict[str, QLineEdit] = {}
        self.orig_hints: dict[str, QLabel] = {}
        self.field_errors: dict[str, QLabel] = {}

        def _add_field(key: str, label: str, editable: bool = True, form: QFormLayout = nform) -> QLineEdit:
            row = QHBoxLayout()
            edit = QLineEdit()
            edit.setReadOnly(not editable)
            if editable:
                edit.textEdited.connect(self._on_user_field_edited)
            hint = QLabel("")
            hint.setStyleSheet("background: transparent; opacity: 0.75; font-size: 11px;")
            err = QLabel("")
            err.setStyleSheet("background: transparent; color: #f87171; font-size: 11px;")
            row.addWidget(edit, 2)
            row.addWidget(hint, 1)
            row.addWidget(err, 1)
            form.addRow(label, row)
            self.field_widgets[key] = edit
            self.orig_hints[key] = hint
            self.field_errors[key] = err
            return edit

        # Essential naming fields always visible
        self.sym_name_edit = _add_field("symbol_name", "Symbol name:")
        self.fp_name_edit = _add_field("footprint_name", "Footprint name:")
        self.model_name_edit = _add_field("model_base_name", "3D model base name:")
        nlay.addLayout(nform)

        # Collapsible Advanced Drawer (presets, library nicknames, secondary metadata, paths)
        self.advanced_drawer = AdvancedDrawer(
            "Advanced Options (Naming Presets, Libraries, Metadata & Paths)",
            expanded=self.ctx.settings.show_advanced_by_default,
        )
        adv_lay = self.advanced_drawer.content_layout()

        adv_opts = QHBoxLayout()
        self.reg_tables_chk = QCheckBox("Register in KiCad sym-lib-table & fp-lib-table")
        self.reg_tables_chk.setChecked(True)
        self.reg_tables_chk.toggled.connect(self._invalidate_validation)
        adv_opts.addWidget(self.reg_tables_chk)
        adv_opts.addStretch()
        adv_lay.addLayout(adv_opts)

        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Naming preset:"))
        self.preset_combo = QComboBox()
        for preset in NamingPreset:
            self.preset_combo.addItem(preset.value, preset)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        self.reset_names_btn = QPushButton("Reset to Source Names")
        self.reset_names_btn.clicked.connect(self._reset_to_source_names)
        preset_row.addWidget(self.preset_combo)
        preset_row.addWidget(self.reset_names_btn)
        preset_row.addStretch()
        adv_lay.addLayout(preset_row)

        adv_form = QFormLayout()
        self.lcsc_readonly = _add_field("lcsc_id", "LCSC ID (immutable):", editable=False, form=adv_form)
        self.lib_nick_edit = _add_field("library_nickname", "Symbol library nickname:", form=adv_form)
        self.fp_lib_nick_edit = _add_field("footprint_library_nickname", "Footprint library nickname:", form=adv_form)
        self.ref_prefix_edit = _add_field("reference_prefix", "Reference prefix:", form=adv_form)
        self.val_edit = _add_field("default_value", "Default value:", form=adv_form)
        self.desc_edit = _add_field("description", "Description:", form=adv_form)
        self.mfr_edit = _add_field("manufacturer", "Manufacturer:", form=adv_form)
        self.mpn_edit = _add_field("mpn", "Manufacturer part number:", form=adv_form)
        self.datasheet_edit = _add_field("datasheet_url", "Datasheet URL:", form=adv_form)
        adv_lay.addLayout(adv_form)

        self.lib_nick_edit.setText("KES_Components")
        self.fp_lib_nick_edit.setText("KES_Footprints")

        self.planned_paths_lbl = QLabel("Output paths will appear here after validation.")
        self.planned_paths_lbl.setWordWrap(True)
        self.planned_paths_lbl.setStyleSheet("background: transparent; opacity: 0.75; font-size: 11px;")
        adv_lay.addWidget(self.planned_paths_lbl)
        nlay.addWidget(self.advanced_drawer)
        wlay.addWidget(ncard)

        # Validation & Install card
        vcard, vlay = make_card("Step 4 — Validation, Pin/Pad Checks & Safe Import")
        opt_row = QHBoxLayout()
        self.allow_no3d_chk = QCheckBox("Proceed without 3D model (symbol & footprint only)")
        self.allow_no3d_chk.toggled.connect(self._invalidate_validation)
        self.allow_no3d_chk.setVisible(False)
        opt_row.addWidget(self.allow_no3d_chk)
        opt_row.addStretch()
        vlay.addLayout(opt_row)

        self.val_table = QTableWidget(0, 4)
        self.val_table.setHorizontalHeaderLabels(["Level", "Field", "Message", "Details"])
        vhdr = self.val_table.horizontalHeader()
        vhdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        vhdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        vhdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        vhdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.val_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.val_table.setMinimumHeight(140)
        vlay.addWidget(self.val_table)

        self.pin_pad_lbl = QLabel("")
        self.pin_pad_lbl.setWordWrap(True)
        self.pin_pad_lbl.setStyleSheet("background: transparent;")
        vlay.addWidget(self.pin_pad_lbl)

        self.manual_checks_lbl = QLabel("")
        self.manual_checks_lbl.setWordWrap(True)
        self.manual_checks_lbl.setStyleSheet("background: transparent; color: #f0b429;")
        vlay.addWidget(self.manual_checks_lbl)

        self.result_lbl = QLabel("")
        self.result_lbl.setWordWrap(True)
        self.result_lbl.setStyleSheet("background: transparent; font-weight: 600;")
        vlay.addWidget(self.result_lbl)
        wlay.addWidget(vcard)

        self.workflow_scroll.setWidget(wf_host)
        self.tabs.addTab(self.workflow_scroll, "Import Workflow")

        # History tab
        hpage = QWidget()
        hlay = QVBoxLayout(hpage)
        hbar = QHBoxLayout()
        ref_hist = QPushButton("Refresh")
        ref_hist.clicked.connect(self.refresh_history)
        open_lib_btn = QPushButton("Open Selected Library Folder")
        open_lib_btn.clicked.connect(self._open_selected_history_folder)
        hbar.addWidget(ref_hist)
        hbar.addWidget(open_lib_btn)
        hbar.addStretch()
        hlay.addLayout(hbar)

        self.hist_table = QTableWidget(0, 7)
        self.hist_table.setHorizontalHeaderLabels(
            ["Imported At", "LCSC ID", "Scope", "Symbol", "Footprint", "MPN", "Library Root"]
        )
        self.hist_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.hist_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.hist_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        hlay.addWidget(self.hist_table, 1)
        self.tabs.addTab(hpage, "Imported LCSC Parts")
        root.addWidget(self.tabs, 1)

        self.ctx.project_changed.connect(self._sync_scope_buttons)
        self.ctx.kicad_changed.connect(self._on_kicad_changed)
        self._sync_scope_buttons(self.ctx.current_project)
        self.refresh_backend_status()
        self.refresh_history()

    def _safe_cli(self):
        if self.ctx.kicad is not None:
            try:
                return self.ctx.cli()
            except KESError:
                return None
        return None

    def _on_kicad_changed(self, _inst) -> None:
        self.controller.cli = self._safe_cli()

    def refresh_backend_status(self) -> None:
        info = self.controller.probe_backend()
        if info.available:
            self.backend_lbl.setText(f"Backend: easyeda2kicad v{info.version}")
        else:
            self.backend_lbl.setText("Backend: easyeda2kicad not detected (configure in Settings)")

    def _sync_scope_buttons(self, project) -> None:
        has_proj = project is not None
        self.scope_proj_radio.setEnabled(has_proj)
        if has_proj:
            self.scope_proj_radio.setChecked(True)
        else:
            self.scope_global_radio.setChecked(True)
        self._invalidate_validation()

    def _toggle_logs(self, checked: bool) -> None:
        self.logs_box.setVisible(checked)
        self.logs_btn.setText("Hide Logs" if checked else "Show Logs")

    def start_retrieve(self) -> None:
        raw_id = self.lcsc_edit.text().strip()
        try:
            norm_id = validate_lcsc_id(raw_id)
        except KESError as exc:
            QMessageBox.warning(self, "Invalid LCSC ID", str(exc))
            return

        self.lcsc_edit.setText(norm_id)
        self.controller.cli = self._safe_cli()
        info = self.controller.probe_backend()
        if not info.available:
            QMessageBox.critical(self, "Backend missing", info.error)
            return

        self.retrieve_btn.setEnabled(False)
        self.validate_btn.setEnabled(False)
        self.import_btn.setEnabled(False)
        self.progress.setVisible(True)
        self.result_lbl.clear()

        self._worker = _RetrieveWorker(self.controller, norm_id)
        self._worker.finished_ok.connect(self._on_retrieve_ok)
        self._worker.failed.connect(self._on_retrieve_failed)
        self._worker.start()

    def _on_retrieve_ok(self, assets: StagedAssets, _run_res) -> None:
        self.progress.setVisible(False)
        self.retrieve_btn.setEnabled(True)
        self.load_staged_assets(assets)

    def _on_retrieve_failed(self, msg: str) -> None:
        self.progress.setVisible(False)
        self.retrieve_btn.setEnabled(True)
        self.logs_box.setPlainText(msg)
        QMessageBox.critical(self, "LCSC Retrieval Failed", msg)

    def load_staged_assets(self, assets: StagedAssets) -> None:
        """Populate previews and naming editor from ``assets`` (also used directly in tests)."""
        self._assets = assets
        self._prepared = None
        self._last_validation = None
        self.logs_box.setPlainText(assets.raw_logs or "")

        out_dir = assets.staging_dir.parent / "previews"
        sym_svg, fp_svg = render_asset_previews(
            assets.symbol_file,
            assets.footprint_file,
            assets.svg_files,
            out_dir,
            cli=self._safe_cli(),
        )
        self.sym_preview.set_svg(sym_svg, f"Symbol: {assets.original_symbol_name}" if assets.symbol_file else "No symbol")
        self.fp_preview.set_svg(fp_svg, f"Footprint: {assets.original_footprint_name}" if assets.footprint_file else "No footprint")
        self.mdl_preview.set_models(assets.model_files)

        mdl_names = ", ".join(assets.original_model_names) if assets.original_model_names else "(none)"
        self.meta_lbl.setText(
            f"LCSC: {assets.lcsc_id}   |   Original Symbol: {assets.original_symbol_name or '(none)'}   |   "
            f"Original Footprint: {assets.original_footprint_name or '(none)'}\n"
            f"Original 3D Model(s): {mdl_names}   |   Manufacturer: {assets.manufacturer or '(n/a)'}   |   "
            f"MPN: {assets.mpn or '(n/a)'}"
        )
        self.datasheet_btn.setEnabled(bool(assets.datasheet_url))
        self.allow_no3d_chk.setVisible(len(assets.model_files) == 0)
        self.allow_no3d_chk.setChecked(False)

        self.orig_hints["symbol_name"].setText(f"Original: {assets.original_symbol_name}" if assets.original_symbol_name else "")
        self.orig_hints["footprint_name"].setText(f"Original: {assets.original_footprint_name}" if assets.original_footprint_name else "")
        self.orig_hints["model_base_name"].setText(f"Original: {mdl_names}")

        self._apply_preset(NamingPreset(self.preset_combo.currentData()))
        self.validate_btn.setEnabled(True)
        self.import_btn.setEnabled(False)
        self.result_lbl.clear()
        self.top_status_lbl.setText(f"Staged {assets.lcsc_id}. Edit names or click Validate.")

    def _apply_preset(self, preset: NamingPreset) -> None:
        if self._assets is None or preset == NamingPreset.CUSTOM:
            return
        cfg = build_naming_from_preset(
            self._assets,
            preset,
            library_nickname=self.lib_nick_edit.text().strip() or "KES_Components",
            footprint_library_nickname=self.fp_lib_nick_edit.text().strip() or "KES_Footprints",
        )
        self._programmatic_edit = True
        try:
            self.lcsc_readonly.setText(cfg.lcsc_id)
            self.lib_nick_edit.setText(cfg.library_nickname)
            self.fp_lib_nick_edit.setText(cfg.footprint_library_nickname)
            self.sym_name_edit.setText(cfg.symbol_name)
            self.fp_name_edit.setText(cfg.footprint_name)
            self.model_name_edit.setText(cfg.model_base_name)
            self.ref_prefix_edit.setText(cfg.reference_prefix)
            self.val_edit.setText(cfg.default_value)
            self.desc_edit.setText(cfg.description)
            self.mfr_edit.setText(cfg.manufacturer)
            self.mpn_edit.setText(cfg.mpn)
            self.datasheet_edit.setText(cfg.datasheet_url)
        finally:
            self._programmatic_edit = False
        self._invalidate_validation()

    def _on_preset_changed(self) -> None:
        raw = self.preset_combo.currentData()
        if raw and not self._programmatic_edit:
            self._apply_preset(NamingPreset(raw))

    def _reset_to_source_names(self) -> None:
        self._programmatic_edit = True
        idx = self.preset_combo.findText(NamingPreset.ORIGINAL.value)
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)
        self._programmatic_edit = False
        self._apply_preset(NamingPreset.ORIGINAL)

    def _on_user_field_edited(self) -> None:
        if self._programmatic_edit:
            return
        idx = self.preset_combo.findText(NamingPreset.CUSTOM.value)
        if idx >= 0 and self.preset_combo.currentIndex() != idx:
            self._programmatic_edit = True
            self.preset_combo.setCurrentIndex(idx)
            self._programmatic_edit = False
        self._invalidate_validation()

    def _invalidate_validation(self) -> None:
        self._last_validation = None
        self._prepared = None
        if hasattr(self, "import_btn"):
            self.import_btn.setEnabled(False)
        if hasattr(self, "top_status_lbl") and self._assets is not None:
            self.top_status_lbl.setText("Names or destination changed — click Validate.")
        for err_lbl in getattr(self, "field_errors", {}).values():
            err_lbl.clear()

    def current_naming_config(self) -> NamingConfig:
        raw_preset = self.preset_combo.currentData()
        preset = NamingPreset(raw_preset) if raw_preset else NamingPreset.CUSTOM
        return NamingConfig(
            lcsc_id=self.lcsc_readonly.text().strip() or (self._assets.lcsc_id if self._assets else ""),
            preset=preset,
            library_nickname=self.lib_nick_edit.text(),
            footprint_library_nickname=self.fp_lib_nick_edit.text(),
            symbol_name=self.sym_name_edit.text(),
            footprint_name=self.fp_name_edit.text(),
            model_base_name=self.model_name_edit.text(),
            reference_prefix=self.ref_prefix_edit.text(),
            default_value=self.val_edit.text(),
            description=self.desc_edit.text().strip(),
            manufacturer=self.mfr_edit.text().strip(),
            mpn=self.mpn_edit.text().strip(),
            datasheet_url=self.datasheet_edit.text().strip(),
        )

    def current_target(self, collision_action: CollisionAction = CollisionAction.ASK) -> ImportTarget:
        global_root = (
            Path(self.ctx.settings.kes_global_library_dir)
            if self.ctx.settings.kes_global_library_dir
            else (paths.library_dir() / "KES_Global")
        )
        scope = ImportScope.PROJECT if self.scope_proj_radio.isChecked() and self.ctx.current_project is not None else ImportScope.GLOBAL
        return ImportTarget(
            scope=scope,
            project_dir=self.ctx.current_project.directory if self.ctx.current_project else None,
            global_root=global_root,
            register_tables=self.reg_tables_chk.isChecked(),
            allow_without_3d=self.allow_no3d_chk.isChecked(),
            collision_action=collision_action,
        )

    def run_validation(self, collision_action: CollisionAction = CollisionAction.ASK) -> ValidationReport | None:
        if self._assets is None:
            return None
        cfg = self.current_naming_config()
        target = self.current_target(collision_action=collision_action)
        self.controller.cli = self._safe_cli()
        report, prepared = self.controller.prepare_and_validate(self._assets, cfg, target)
        self._last_validation = report
        self._prepared = prepared

        for err_lbl in self.field_errors.values():
            err_lbl.clear()
        for iss in report.issues:
            if iss.level == ValidationLevel.ERROR and iss.field in self.field_errors and not self.field_errors[iss.field].text():
                self.field_errors[iss.field].setText(iss.message)

        self.val_table.setRowCount(len(report.issues))
        for r, iss in enumerate(report.issues):
            self.val_table.setItem(r, 0, QTableWidgetItem(iss.level.value.upper()))
            self.val_table.setItem(r, 1, QTableWidgetItem(iss.field))
            self.val_table.setItem(r, 2, QTableWidgetItem(iss.message))
            self.val_table.setItem(r, 3, QTableWidgetItem(iss.detail))

        if report.pin_pad is not None:
            pp = report.pin_pad
            self.pin_pad_lbl.setText(
                f"Symbol pins: {len(pp.symbol_pins)}   |   Footprint pads: {len(pp.footprint_pads)}   |   "
                f"Thermal/Exposed: {len(pp.exposed_or_thermal_pads)}   |   Mechanical/NPTH: {len(pp.mechanical_or_unnumbered_pads)}"
            )
        else:
            self.pin_pad_lbl.clear()

        self.manual_checks_lbl.setText(
            "Manual inspection required after import: " + "; ".join(report.manual_checks)
        )
        if report.planned_paths:
            self.planned_paths_lbl.setText(
                f"Planned Symbol: {report.planned_paths.get('symbol_lib')}  ({cfg.library_nickname}:{cfg.symbol_name})\n"
                f"Planned Footprint: {report.planned_paths.get('footprint_file')}  ({cfg.footprint_library_nickname}:{cfg.footprint_name})\n"
                f"Planned 3D Dir: {report.planned_paths.get('model_dir')}   |   Manifest: {report.planned_paths.get('manifest')}"
            )

        # Allow clicking Import if only collision blocks so we can prompt Rename vs Overwrite
        only_collision_err = report.has_collisions and all(
            i.code.startswith("COLLISION_") for i in report.issues if i.level == ValidationLevel.ERROR
        )
        ready = report.can_import or only_collision_err
        self.import_btn.setEnabled(ready)
        if report.can_import:
            self.top_status_lbl.setText(f"Validated {cfg.lcsc_id}: ready to Import.")
        elif only_collision_err:
            self.top_status_lbl.setText(f"Collision detected for {cfg.lcsc_id} — rename or click Import to overwrite.")
        else:
            err_cnt = sum(1 for i in report.issues if i.level == ValidationLevel.ERROR)
            self.top_status_lbl.setText(f"Validation blocked ({err_cnt} error(s)) — see Step 4.")
            self.workflow_scroll.ensureWidgetVisible(self.val_table)
        return report

    def run_import(self) -> ImportSummary | None:
        if self._assets is None:
            return None
        report = self._last_validation or self.run_validation()
        if report is None or self._prepared is None:
            return None

        collision_action = CollisionAction.ASK
        if report.has_collisions:
            ans = QMessageBox.question(
                self,
                "Existing Component Collision",
                "A symbol, footprint, or 3D model with the chosen name already exists.\n\n"
                "Do you want to OVERWRITE the existing component files/entries? "
                "(Choose No to go back and rename.)",
            )
            if ans != QMessageBox.StandardButton.Yes:
                return None
            collision_action = CollisionAction.OVERWRITE
            report = self.run_validation(collision_action=collision_action)
            if report is None:
                return None

        if not report.can_import:
            QMessageBox.warning(self, "Validation Blocked", "Resolve all validation errors before importing.")
            return None

        target = self.current_target(collision_action=collision_action)
        cfg = self.current_naming_config()
        try:
            summary = self.controller.install(self._prepared, self._assets, cfg, target, report)
        except KESError as exc:
            QMessageBox.critical(self, "Import Failed", str(exc))
            return None

        self.result_lbl.setText(
            f"Imported {summary.lcsc_id}: Symbol '{summary.symbol_identifier}' -> {summary.symbol_lib_path} | "
            f"Footprint '{summary.footprint_identifier}' -> {summary.footprint_path} | "
            f"3D models: {len(summary.model_paths)}"
        )
        self.top_status_lbl.setText(f"Imported {summary.lcsc_id} as {summary.symbol_identifier}")
        self.ctx.status_message.emit(f"LCSC {summary.lcsc_id} imported as {summary.symbol_identifier}")
        self.refresh_history()
        return summary

    def clear_staging(self) -> None:
        self.controller.cleanup_session()
        self._assets = None
        self._prepared = None
        self._last_validation = None
        self.sym_preview.set_svg(None, "No symbol staged")
        self.fp_preview.set_svg(None, "No footprint staged")
        self.mdl_preview.set_models([])
        self.meta_lbl.setText("Staging cleared.")
        self.top_status_lbl.setText("Enter an LCSC part number and click Retrieve.")
        self.val_table.setRowCount(0)
        self.pin_pad_lbl.clear()
        self.manual_checks_lbl.clear()
        self.result_lbl.clear()
        self.validate_btn.setEnabled(False)
        self.import_btn.setEnabled(False)

    def refresh_history(self) -> None:
        rows = self.controller.list_recent_imports()
        self.hist_table.setRowCount(len(rows))
        for r, rec in enumerate(rows):
            ts = rec.created_at.strftime("%Y-%m-%d %H:%M:%S") if rec.created_at else ""
            vals = [
                ts,
                rec.lcsc_id,
                rec.scope,
                f"{rec.library_nickname}:{rec.symbol_name}",
                f"{rec.footprint_library}:{rec.footprint_name}",
                rec.mpn or "",
                rec.library_root,
            ]
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.ItemDataRole.UserRole, rec.library_root)
                self.hist_table.setItem(r, c, it)

    def _open_selected_history_folder(self) -> None:
        items = self.hist_table.selectedItems()
        if not items:
            return
        p = Path(items[0].data(Qt.ItemDataRole.UserRole) or "")
        if not p.exists():
            QMessageBox.warning(self, "Not found", "Selected library folder does not exist on disk.")
            return
        if os.name == "nt":
            os.startfile(p)  # type: ignore[attr-defined]
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def _open_datasheet_url(self) -> None:
        url = self.datasheet_edit.text().strip()
        if url:
            QDesktopServices.openUrl(QUrl.fromUserInput(url))
