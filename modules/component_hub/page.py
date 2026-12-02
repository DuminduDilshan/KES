"""Unified 3-step Add Component Hub combining LCSC, Universal ZIP & Local Library imports."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_components import (
    AdvancedDrawer,
    EmptyStateCard,
    StatusBadge,
    WorkflowStepper,
)
from application.ui_helpers import make_card, make_page_header
from core import paths
from core.services.component_service import ComponentService
from integrations.kicad_cli import KiCadCLI
from modules.component_manager.import_dialog import LibraryImportDialog
from modules.component_manager.page import SvgPreviewWidget
from modules.lcsc_importer.importer_controller import LCSCImporterController, PreparedStaging
from modules.lcsc_importer.models import (
    CollisionAction as LCSCCollisionAction,
    ImportScope as LCSCImportScope,
    ImportSummary as LCSCImportSummary,
    ImportTarget as LCSCImportTarget,
    NamingConfig as LCSCNamingConfig,
    NamingPreset as LCSCNamingPreset,
    StagedAssets,
    ValidationReport as LCSCValidationReport,
)
from modules.lcsc_importer.naming_manager import build_naming_from_preset
from modules.lcsc_importer.preview_renderer import render_asset_previews
from modules.lcsc_importer.ui.model_3d_preview import (
    Model3DPreviewWidget,
    apply_model_transform_to_footprint,
)
from modules.universal_zip_importer.import_worker import ZipAnalyzeWorker, ZipConvertWorker, ZipInstallWorker
from modules.universal_zip_importer.models import (
    CollisionAction as ZipCollisionAction,
    CompatibilityClass,
    ComponentSelection,
    ImportScope as ZipImportScope,
    ZipImportSummary,
    ZipImportTarget,
    ZipNamingConfig,
    ZipValidationReport,
)
from modules.universal_zip_importer.naming_manager import build_default_naming
from modules.universal_zip_importer.symbol_manager import remap_symbol_pins
from modules.universal_zip_importer.ui.file_analysis_view import FileAnalysisView
from modules.universal_zip_importer.zip_importer_controller import (
    PreparedZipStaging,
    UniversalZipImporterController,
    ZipAnalysisSession,
)


class _LCSCRetrieveWorker(QThread):
    finished_ok = Signal(object, object)
    failed = Signal(str)

    def __init__(self, controller: LCSCImporterController, lcsc_id: str):
        super().__init__()
        self.controller = controller
        self.lcsc_id = lcsc_id

    def run(self) -> None:
        try:
            assets, res = self.controller.retrieve_component(self.lcsc_id, include_svg=True)
            self.finished_ok.emit(assets, res)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class AddComponentHubPage(QWidget):
    """Streamlined 3-step component onboarding: 1. Source -> 2. Preview & Name -> 3. Install."""

    def __init__(
        self,
        ctx: ApplicationContext,
        navigate: Callable[[str], None] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.ctx = ctx
        self._navigate = navigate
        self.setAcceptDrops(True)

        self._cli_cache: KiCadCLI | None = None
        self.zip_ctrl = UniversalZipImporterController(ctx.db, ctx.settings, cli=self._safe_cli())
        self.lcsc_ctrl = LCSCImporterController(ctx.db, ctx.settings, cli=self._safe_cli())

        self._mode: str = "zip"  # "zip" | "lcsc"
        self._zip_session: ZipAnalysisSession | None = None
        self._zip_prepared: PreparedZipStaging | None = None
        self._zip_validation: ZipValidationReport | None = None

        self._lcsc_assets: StagedAssets | None = None
        self._lcsc_prepared: PreparedStaging | None = None
        self._lcsc_validation: LCSCValidationReport | None = None

        self._active_worker: object | None = None
        self._updating_ui = False

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(10)
        root.addWidget(
            make_page_header(
                "Add Component Hub",
                "Guided 3-step onboarding for LCSC / EasyEDA parts, vendor ZIP archives, and local KiCad libraries.",
            )
        )

        # Progress bar & status strip
        top_bar = QHBoxLayout()
        self.status_badge = StatusBadge("Step 1 — Select Source", "info")
        self.status_lbl = QLabel("Pick LCSC part ID, Vendor ZIP archive, or Local library below.")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("background: transparent;")
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(180)
        self.progress.setMaximumHeight(14)
        self.progress.setVisible(False)
        self.reset_btn = QPushButton("Start Over")
        self.reset_btn.clicked.connect(lambda: self.reset_flow())
        top_bar.addWidget(self.status_badge)
        top_bar.addWidget(self.status_lbl, 1)
        top_bar.addWidget(self.progress)
        top_bar.addWidget(self.reset_btn)
        root.addLayout(top_bar)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_guided_tab(), "Guided Import (3 Steps)")
        self.tabs.addTab(self._build_history_tab(), "Unified Import History")
        self.tabs.currentChanged.connect(lambda idx: self.refresh_history() if idx == 1 else None)
        root.addWidget(self.tabs, 1)

        self.ctx.project_changed.connect(self._on_project_changed)
        self._on_project_changed(self.ctx.current_project)
        self.refresh_history()

    def _safe_cli(self) -> KiCadCLI | None:
        if self._cli_cache is not None:
            return self._cli_cache
        try:
            self._cli_cache = self.ctx.cli()
            return self._cli_cache
        except Exception:  # noqa: BLE001
            return None

    def _active_project_dir(self) -> Path | None:
        return self.ctx.current_project.directory if self.ctx.current_project is not None else None

    def _on_project_changed(self, _proj: object) -> None:
        p = self._active_project_dir()
        if p is not None:
            self.scope_proj_radio.setChecked(True)
            self.scope_proj_radio.setText(f"Active Project ({p.name}/KES_Libraries)")
        else:
            self.scope_global_radio.setChecked(True)
            self.scope_proj_radio.setText("Active Project (none open)")
        self.scope_proj_radio.setEnabled(p is not None)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.toLocalFile().lower().endswith(".zip"):
                    event.acceptProposedAction()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            local = url.toLocalFile()
            if local.lower().endswith(".zip"):
                self.zip_edit.setText(local)
                self.start_zip_analysis(local)
                return
        super().dropEvent(event)

    # ------------------------------------------------------------------ tabs
    def _build_guided_tab(self) -> QWidget:
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(10)

        self.stepper = WorkflowStepper(["Select Source", "Preview & Configure", "Review & Install"])
        self.stepper.step_clicked.connect(self._on_stepper_clicked)
        lay.addWidget(self.stepper)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._wrap_scroll(self._build_step1_source()))
        self.stack.addWidget(self._wrap_scroll(self._build_step2_preview()))
        self.stack.addWidget(self._wrap_scroll(self._build_step3_install()))
        lay.addWidget(self.stack, 1)
        return host

    def _wrap_scroll(self, widget: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QScrollArea.Shape.NoFrame)
        sc.setWidget(widget)
        return sc

    def _build_step1_source(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setSpacing(12)

        cards = QHBoxLayout()
        cards.setSpacing(12)

        # Card 1: LCSC / EasyEDA
        c_lcsc, l_lcsc = make_card("Option A — LCSC / EasyEDA Part ID")
        l_lcsc.addWidget(
            QLabel("Fetch symbol, footprint & 3D STEP/WRL from LCSC in isolated staging.")
        )
        lcsc_row = QHBoxLayout()
        self.lcsc_edit = QLineEdit()
        self.lcsc_edit.setPlaceholderText("e.g. C2040")
        self.lcsc_edit.returnPressed.connect(lambda: self.start_lcsc_retrieve())
        self.lcsc_go_btn = QPushButton("Retrieve Part →")
        self.lcsc_go_btn.setObjectName("Primary")
        self.lcsc_go_btn.clicked.connect(lambda: self.start_lcsc_retrieve())
        lcsc_row.addWidget(self.lcsc_edit, 1)
        lcsc_row.addWidget(self.lcsc_go_btn)
        l_lcsc.addLayout(lcsc_row)
        binfo = self.lcsc_ctrl.probe_backend()
        self.lcsc_backend_lbl = QLabel(
            f"Backend: easyeda2kicad v{binfo.version}" if binfo.available else "Backend: easyeda2kicad not detected"
        )
        self.lcsc_backend_lbl.setObjectName("PageSubtitle")
        l_lcsc.addWidget(self.lcsc_backend_lbl)
        l_lcsc.addStretch()
        cards.addWidget(c_lcsc, 1)

        # Card 2: Vendor ZIP Archive
        c_zip, l_zip = make_card("Option B — Vendor CAD ZIP Archive")
        l_zip.addWidget(
            QLabel("Import SnapEDA, Ultra Librarian, or vendor CAD .zip packages (or drag & drop a .zip here).")
        )
        zip_row = QHBoxLayout()
        self.zip_edit = QLineEdit()
        self.zip_edit.setPlaceholderText("Select or drop a component .zip archive...")
        self.zip_browse_btn = QPushButton("Browse...")
        self.zip_browse_btn.clicked.connect(self._browse_zip)
        self.zip_go_btn = QPushButton("Analyze ZIP →")
        self.zip_go_btn.setObjectName("Primary")
        self.zip_go_btn.clicked.connect(lambda: self.start_zip_analysis())
        zip_row.addWidget(self.zip_edit, 1)
        zip_row.addWidget(self.zip_browse_btn)
        zip_row.addWidget(self.zip_go_btn)
        l_zip.addLayout(zip_row)
        zip_hint = QLabel("Automatically checks security, detects formats, upgrades legacy libs & links 3D models.")
        zip_hint.setObjectName("PageSubtitle")
        zip_hint.setWordWrap(True)
        l_zip.addWidget(zip_hint)
        l_zip.addStretch()
        cards.addWidget(c_zip, 1)

        lay.addLayout(cards)

        # Card 3: Local library / power shortcuts
        local_card, local_lay = make_card("Option C — Local Files & Bulk Workflows")
        lrow = QHBoxLayout()
        l_lbl = QLabel("Already have an extracted `.kicad_sym` / `.pretty` folder on disk, or importing many ZIPs at once?")
        l_lbl.setWordWrap(True)
        self.local_import_btn = QPushButton("Open Local Library Wizard...")
        self.local_import_btn.clicked.connect(self._open_local_import_dialog)
        self.bulk_zip_btn = QPushButton("Open Bulk ZIP Batch...")
        self.bulk_zip_btn.clicked.connect(self._open_bulk_zip_page)
        lrow.addWidget(l_lbl, 1)
        lrow.addWidget(self.local_import_btn)
        lrow.addWidget(self.bulk_zip_btn)
        local_lay.addLayout(lrow)
        lay.addWidget(local_card)
        lay.addStretch()
        return box

    def _build_step2_preview(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setSpacing(10)

        # Compatibility / source strip
        top_strip, ts_lay = make_card("Visual Preview & Essentials")
        compat_row = QHBoxLayout()
        self.compat_badge = StatusBadge("Ready", "success")
        self.compat_summary_lbl = QLabel("")
        self.compat_summary_lbl.setWordWrap(True)
        self.compat_summary_lbl.setStyleSheet("background: transparent;")
        self.convert_btn = QPushButton("Convert Legacy Files")
        self.convert_btn.setObjectName("Primary")
        self.convert_btn.setVisible(False)
        self.convert_btn.clicked.connect(lambda: self.start_zip_conversion())
        compat_row.addWidget(self.compat_badge)
        compat_row.addWidget(self.compat_summary_lbl, 1)
        compat_row.addWidget(self.convert_btn)
        ts_lay.addLayout(compat_row)

        self.dup_banner = StatusBadge("", "warning")
        self.dup_banner.setVisible(False)
        ts_lay.addWidget(self.dup_banner)

        pgrid = QGridLayout()
        pgrid.setSpacing(10)
        pgrid.addWidget(QLabel("Schematic Symbol"), 0, 0)
        pgrid.addWidget(QLabel("PCB Footprint"), 0, 1)
        pgrid.addWidget(QLabel("3D Model (Drag to Rotate)"), 0, 2)
        self.sym_preview = SvgPreviewWidget("No symbol selected")
        self.fp_preview = SvgPreviewWidget("No footprint selected")
        self.mdl_preview = Model3DPreviewWidget()
        self.sym_preview.setMinimumHeight(185)
        self.fp_preview.setMinimumHeight(185)
        self.mdl_preview.setMinimumHeight(185)
        pgrid.addWidget(self.sym_preview, 1, 0)
        pgrid.addWidget(self.fp_preview, 1, 1)
        pgrid.addWidget(self.mdl_preview, 1, 2)
        pgrid.setColumnStretch(0, 1)
        pgrid.setColumnStretch(1, 1)
        pgrid.setColumnStretch(2, 2)
        ts_lay.addLayout(pgrid)

        # Essential Guided Controls (always visible, minimal clutter)
        ess = QFormLayout()
        scope_row = QHBoxLayout()
        self.scope_proj_radio = QRadioButton("Active Project (KES_Libraries)")
        self.scope_global_radio = QRadioButton("Global KES Library")
        scope_row.addWidget(self.scope_proj_radio)
        scope_row.addWidget(self.scope_global_radio)
        scope_row.addStretch()
        ess.addRow("Install Destination:", scope_row)

        self.sym_name_edit = QLineEdit()
        self.fp_name_edit = QLineEdit()
        self.mdl_name_edit = QLineEdit()
        self.sym_name_edit.textChanged.connect(self._on_field_changed)
        self.fp_name_edit.textChanged.connect(self._on_field_changed)
        self.mdl_name_edit.textChanged.connect(self._on_field_changed)
        ess.addRow("Symbol Name:", self.sym_name_edit)
        ess.addRow("Footprint Name:", self.fp_name_edit)
        ess.addRow("3D Model Name:", self.mdl_name_edit)
        ts_lay.addLayout(ess)
        lay.addWidget(top_strip)

        # Progressive disclosure Advanced Drawer (collapsed by default in Guided Mode)
        self.advanced_drawer = AdvancedDrawer(
            "Advanced Options (Asset Pickers, Templates, Libraries, Collisions & File Table)",
            expanded=self.ctx.settings.show_advanced_by_default,
        )
        adv_lay = self.advanced_drawer.content_layout()

        adv_form = QFormLayout()
        self.sym_combo = QComboBox()
        self.sym_combo.currentIndexChanged.connect(self._on_zip_asset_changed)
        self.fp_combo = QComboBox()
        self.fp_combo.currentIndexChanged.connect(self._on_zip_asset_changed)
        adv_form.addRow("ZIP Symbol Choice:", self.sym_combo)
        adv_form.addRow("ZIP Footprint Choice:", self.fp_combo)

        self.template_edit = QLineEdit()
        self.template_edit.setPlaceholderText("Optional e.g. {mfr}_{mpn} ({orig},{zip},{pkg},{prefix})")
        tpl_row = QHBoxLayout()
        apply_tpl_btn = QPushButton("Apply Template")
        apply_tpl_btn.clicked.connect(self._apply_template)
        tpl_row.addWidget(self.template_edit, 1)
        tpl_row.addWidget(apply_tpl_btn)
        adv_form.addRow("Naming Template:", tpl_row)

        self.sym_lib_edit = QLineEdit("KES_Components")
        self.fp_lib_edit = QLineEdit("KES_Packages")
        self.mfr_edit = QLineEdit()
        self.mpn_edit = QLineEdit()
        self.ref_edit = QLineEdit("U")
        self.collision_combo = QComboBox()
        self.collision_combo.addItem("Block & Ask on Conflict", "ask")
        self.collision_combo.addItem("Auto-Rename (_1, _2...)", "rename")
        self.collision_combo.addItem("Overwrite Existing", "overwrite")
        self.collision_combo.addItem("Skip Duplicate", "skip")

        adv_form.addRow("Symbol Library:", self.sym_lib_edit)
        adv_form.addRow("Footprint Library:", self.fp_lib_edit)
        adv_form.addRow("Manufacturer:", self.mfr_edit)
        adv_form.addRow("MPN / Value:", self.mpn_edit)
        adv_form.addRow("Ref Prefix:", self.ref_edit)
        adv_form.addRow("If Collision:", self.collision_combo)
        adv_lay.addLayout(adv_form)

        self.file_analysis = FileAnalysisView()
        adv_lay.addWidget(self.file_analysis)
        lay.addWidget(self.advanced_drawer)

        nav = QHBoxLayout()
        self.back_step1_btn = QPushButton("← Change Source")
        self.back_step1_btn.clicked.connect(lambda: self._go_step(0))
        self.to_step3_btn = QPushButton("Validate & Review Install →")
        self.to_step3_btn.setObjectName("Primary")
        self.to_step3_btn.clicked.connect(self.validate_and_continue)
        nav.addWidget(self.back_step1_btn)
        nav.addStretch()
        nav.addWidget(self.to_step3_btn)
        lay.addLayout(nav)
        return box

    def _build_step3_install(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setSpacing(10)

        vcard, vlay = make_card("Step 3 — Pre-Install Validation & Summary")
        top_row = QHBoxLayout()
        self.valid_badge = StatusBadge("Not Validated", "neutral")
        self.valid_headline = QLabel("Run validation to inspect pin/pad match and output paths.")
        self.valid_headline.setWordWrap(True)
        self.valid_headline.setStyleSheet("background: transparent;")
        top_row.addWidget(self.valid_badge)
        top_row.addWidget(self.valid_headline, 1)
        vlay.addLayout(top_row)

        self.valid_details_lbl = QLabel("")
        self.valid_details_lbl.setWordWrap(True)
        self.valid_details_lbl.setStyleSheet("background: transparent;")
        vlay.addWidget(self.valid_details_lbl)

        btns = QHBoxLayout()
        self.back_step2_btn = QPushButton("← Back to Preview & Name")
        self.back_step2_btn.clicked.connect(lambda: self._go_step(1))
        self.install_btn = QPushButton("Install Component")
        self.install_btn.setObjectName("Primary")
        self.install_btn.setEnabled(False)
        self.install_btn.clicked.connect(lambda: self.start_install())
        btns.addWidget(self.back_step2_btn)
        btns.addStretch()
        btns.addWidget(self.install_btn)
        vlay.addLayout(btns)
        lay.addWidget(vcard)

        # Pin <-> Pad Remapper card (shown only when symbol pins mismatch footprint pads)
        self.remap_card, rlay = make_card("Pin ↔ Pad Remapper (Resolve Mismatched Pin Numbers)")
        self.remap_table = QTableWidget(0, 2)
        self.remap_table.setHorizontalHeaderLabels(["Symbol Pin", "Map to Footprint Pad"])
        self.remap_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.remap_table.setMaximumHeight(160)
        rlay.addWidget(self.remap_table)
        self.apply_remap_btn = QPushButton("Apply Pin Mapping & Re-validate")
        self.apply_remap_btn.setObjectName("Primary")
        self.apply_remap_btn.clicked.connect(self._apply_pin_remap)
        rlay.addWidget(self.apply_remap_btn)
        self.remap_card.setVisible(False)
        lay.addWidget(self.remap_card)

        # Post-install outcome card
        self.post_install_card = EmptyStateCard(
            "Component Ready for Schematic & PCB",
            "Installed files and library table registrations will appear here after installation.",
            "Next: Schematic Assistant →",
        )
        self.post_install_card.setVisible(False)
        self.post_install_card.action_clicked.connect(
            lambda: self._navigate("Schematic Assistant") if self._navigate else None
        )
        lay.addWidget(self.post_install_card)

        self.post_actions_row = QHBoxLayout()
        self.add_another_btn = QPushButton("+ Add Another Component")
        self.add_another_btn.setVisible(False)
        self.add_another_btn.clicked.connect(lambda: self.reset_flow())
        self.open_folder_btn = QPushButton("Open Library Folder")
        self.open_folder_btn.setVisible(False)
        self.open_folder_btn.clicked.connect(self._open_last_folder)
        self.open_comps_btn = QPushButton("View in Components")
        self.open_comps_btn.setVisible(False)
        self.open_comps_btn.clicked.connect(
            lambda: self._navigate("Components") if self._navigate else None
        )
        self.post_actions_row.addWidget(self.add_another_btn)
        self.post_actions_row.addWidget(self.open_folder_btn)
        self.post_actions_row.addWidget(self.open_comps_btn)
        self.post_actions_row.addStretch()
        lay.addLayout(self.post_actions_row)
        lay.addStretch()
        self._last_install_root: Path | None = None
        return box

    def _build_history_tab(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        ref_btn = QPushButton("Refresh History")
        ref_btn.clicked.connect(lambda: self.refresh_history())
        bar.addWidget(ref_btn)
        bar.addStretch()
        lay.addLayout(bar)

        self.history_table = QTableWidget(0, 6)
        self.history_table.setHorizontalHeaderLabels(
            ["Date", "Source Type", "Source / ID", "Scope", "Symbol", "Footprint"]
        )
        self.history_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        lay.addWidget(self.history_table, 1)
        return box

    # ------------------------------------------------------------------ navigation & busy
    def _set_busy(self, busy: bool, text: str, variant: str = "info") -> None:
        self.progress.setVisible(busy)
        self.lcsc_go_btn.setEnabled(not busy)
        self.zip_go_btn.setEnabled(not busy)
        self.zip_browse_btn.setEnabled(not busy)
        self.install_btn.setEnabled(
            False
            if busy
            else bool(
                (self._mode == "zip" and self._zip_validation and self._zip_validation.can_import)
                or (self._mode == "lcsc" and self._lcsc_validation and self._lcsc_validation.can_import)
            )
        )
        self.status_badge.set_status("Working..." if busy else f"Step {self.stack.currentIndex() + 1}", variant)
        self.status_lbl.setText(text)

    def _go_step(self, idx: int) -> None:
        if idx == 1 and self._zip_session is None and self._lcsc_assets is None:
            return
        if idx == 2 and self._zip_validation is None and self._lcsc_validation is None:
            return
        self.stack.setCurrentIndex(idx)
        self.stepper.set_current_step(idx)
        if idx == 0:
            self.status_badge.set_status("Step 1", "info")
        elif idx == 1:
            self.status_badge.set_status("Step 2", "info")

    def _on_stepper_clicked(self, idx: int) -> None:
        if idx == 2 and self.stack.currentIndex() == 1 and (self._zip_session or self._lcsc_assets):
            self.validate_and_continue()
        else:
            self._go_step(idx)

    # ------------------------------------------------------------------ Source launchers
    def _browse_zip(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Select Component ZIP Archive",
            self.zip_edit.text().strip() or str(paths.app_data_dir()),
            "ZIP Archives (*.zip);;All Files (*)",
        )
        if chosen:
            self.zip_edit.setText(chosen)
            self.start_zip_analysis(chosen)

    def _open_local_import_dialog(self) -> None:
        dlg = LibraryImportDialog(self.ctx, parent=self)
        dlg.exec()

    def _open_bulk_zip_page(self) -> None:
        if self._navigate is not None:
            self._navigate("ZIP Importer")

    def start_lcsc_retrieve(self, lcsc_id: str | None = None) -> None:
        raw = str(lcsc_id or self.lcsc_edit.text()).strip()
        if not raw:
            QMessageBox.warning(self, "LCSC Part Number", "Enter an LCSC part number (e.g. C2040).")
            return
        self._mode = "lcsc"
        self.lcsc_edit.setText(raw)
        self.lcsc_ctrl.cli = self._safe_cli()
        self._lcsc_prepared = None
        self._lcsc_validation = None
        self._set_busy(True, f"Retrieving LCSC {raw} in isolated staging...")
        w = _LCSCRetrieveWorker(self.lcsc_ctrl, raw)
        self._active_worker = w
        w.finished_ok.connect(self._on_lcsc_retrieved)
        w.failed.connect(self._on_worker_failed)
        w.start()

    def _on_lcsc_retrieved(self, assets: StagedAssets, _run_res: object) -> None:
        self._active_worker = None
        self.load_lcsc_assets(assets)
        self._set_busy(False, f"Retrieved {assets.lcsc_id}. Review preview & names, then continue.", "success")

    def load_lcsc_assets(self, assets: StagedAssets) -> None:
        """Load staged LCSC assets directly into Step 2 (used interactively & in tests)."""
        self._mode = "lcsc"
        self._lcsc_assets = assets
        self._lcsc_prepared = None
        self._lcsc_validation = None
        self.convert_btn.setVisible(False)
        self.file_analysis.set_analysis(None, [])
        self.sym_combo.setVisible(False)
        self.fp_combo.setVisible(False)

        self.compat_badge.set_status("LCSC Ready", "success")
        self.compat_summary_lbl.setText(
            f"LCSC {assets.lcsc_id} — Symbol: {assets.original_symbol_name or 'No'}, "
            f"Footprint: {assets.original_footprint_name or 'No'}, 3D: {len(assets.model_files)} file(s)"
        )

        sym_svg, fp_svg = render_asset_previews(
            assets.symbol_file,
            assets.footprint_file,
            assets.svg_files,
            assets.staging_dir.parent / "_hub_svgs",
            cli=self._safe_cli(),
        )
        self.sym_preview.set_svg(sym_svg, fallback=assets.original_symbol_name or "No symbol")
        self.fp_preview.set_svg(fp_svg, fallback=assets.original_footprint_name or "No footprint")
        self.mdl_preview.set_models(assets.model_files)

        cfg = build_naming_from_preset(assets, LCSCNamingPreset.ORIGINAL)
        self._updating_ui = True
        try:
            self.sym_name_edit.setText(cfg.symbol_name)
            self.fp_name_edit.setText(cfg.footprint_name)
            self.mdl_name_edit.setText(cfg.model_base_name)
            self.sym_lib_edit.setText(cfg.library_nickname)
            self.fp_lib_edit.setText(cfg.footprint_library_nickname)
            self.mfr_edit.setText(cfg.manufacturer)
            self.mpn_edit.setText(cfg.mpn)
            self.ref_edit.setText(cfg.reference_prefix)
        finally:
            self._updating_ui = False

        self.tabs.setCurrentIndex(0)
        self._refresh_duplicate_guard()
        self._go_step(1)

    def start_zip_analysis(self, zip_path: str | Path | None = None) -> None:
        zp_txt = str(zip_path or self.zip_edit.text()).strip()
        if not zp_txt:
            QMessageBox.warning(self, "Select ZIP", "Select a .zip archive first.")
            return
        self._mode = "zip"
        self.zip_edit.setText(zp_txt)
        self.zip_ctrl.set_cli(self._safe_cli())
        self._zip_prepared = None
        self._zip_validation = None
        self._set_busy(True, f"Analyzing {Path(zp_txt).name}...")
        w = ZipAnalyzeWorker(self.zip_ctrl, Path(zp_txt))
        self._active_worker = w
        w.finished_ok.connect(self._on_zip_analyzed)
        w.failed.connect(self._on_worker_failed)
        w.start()

    def _on_zip_analyzed(self, session: ZipAnalysisSession) -> None:
        self._active_worker = None
        self._apply_zip_session(session)
        cls = session.compatibility.classification
        variant = (
            "success"
            if cls == CompatibilityClass.FULLY_COMPATIBLE
            else ("warning" if cls == CompatibilityClass.PARTIALLY_COMPATIBLE else ("info" if cls == CompatibilityClass.CONVERTIBLE else "error"))
        )
        self._set_busy(False, f"{session.zip_path.name}: {cls.value}", variant)

    def start_zip_conversion(self) -> None:
        if self._zip_session is None:
            return
        self.zip_ctrl.set_cli(self._safe_cli())
        self._set_busy(True, "Upgrading legacy KiCad libraries...")
        w = ZipConvertWorker(self.zip_ctrl, self._zip_session)
        self._active_worker = w
        w.finished_ok.connect(self._on_zip_analyzed)
        w.failed.connect(self._on_worker_failed)
        w.start()

    def _apply_zip_session(self, session: ZipAnalysisSession) -> None:
        self._mode = "zip"
        self._zip_session = session
        self._zip_prepared = None
        self._zip_validation = None
        cls = session.compatibility.classification
        vmap = {
            CompatibilityClass.FULLY_COMPATIBLE: "success",
            CompatibilityClass.PARTIALLY_COMPATIBLE: "warning",
            CompatibilityClass.CONVERTIBLE: "info",
            CompatibilityClass.UNSUPPORTED: "error",
        }
        self.compat_badge.set_status(cls.value, vmap.get(cls, "neutral"))
        self.compat_summary_lbl.setText(session.compatibility.summary)
        self.convert_btn.setVisible(bool(session.compatibility.available_conversions))
        self.file_analysis.set_analysis(session.archive_report, session.detected_files)

        self._updating_ui = True
        try:
            self.sym_combo.setVisible(True)
            self.fp_combo.setVisible(True)
            self.sym_combo.clear()
            self.sym_combo.addItem("(None)", None)
            for i, s in enumerate(session.catalog.symbols):
                self.sym_combo.addItem(f"{s.name} ({len(s.pins)} pins)", i)
            if session.catalog.symbols:
                self.sym_combo.setCurrentIndex(1)

            self.fp_combo.clear()
            self.fp_combo.addItem("(None)", None)
            for i, f in enumerate(session.catalog.footprints):
                self.fp_combo.addItem(f"{f.name} ({len(f.pad_numbers)} pads)", i)
            if session.catalog.footprints:
                self.fp_combo.setCurrentIndex(1)
        finally:
            self._updating_ui = False

        self._populate_zip_naming_and_preview()
        self.to_step3_btn.setEnabled(cls != CompatibilityClass.UNSUPPORTED)
        self.tabs.setCurrentIndex(0)
        self._refresh_duplicate_guard()
        self._go_step(1)

    def _current_zip_selection(self) -> ComponentSelection:
        if self._zip_session is None:
            return ComponentSelection()
        cat = self._zip_session.catalog
        si = self.sym_combo.currentData()
        fi = self.fp_combo.currentData()
        return ComponentSelection(
            symbol=cat.symbols[si] if isinstance(si, int) else None,
            footprint=cat.footprints[fi] if isinstance(fi, int) else None,
            models_3d=list(cat.models_3d),
            datasheet=cat.datasheets[0] if cat.datasheets else None,
        )

    def _populate_zip_naming_and_preview(self) -> None:
        if self._zip_session is None:
            return
        sel = self._current_zip_selection()
        cfg = build_default_naming(
            sel,
            self._zip_session.catalog,
            self._zip_session.zip_path,
            custom_template=self.template_edit.text().strip(),
        )
        self._updating_ui = True
        try:
            self.sym_name_edit.setText(cfg.symbol_name)
            self.fp_name_edit.setText(cfg.footprint_name)
            self.mdl_name_edit.setText(cfg.model_base_name)
            self.sym_lib_edit.setText(cfg.symbol_library)
            self.fp_lib_edit.setText(cfg.footprint_library)
            self.mfr_edit.setText(cfg.manufacturer)
            self.mpn_edit.setText(cfg.mpn)
            self.ref_edit.setText(cfg.reference_prefix)
        finally:
            self._updating_ui = False

        # Visual previews
        preview_dir = self._zip_session.extracted.workspace_dir / "_hub_previews"
        sym_file = sel.symbol.library_path if sel.symbol else None
        fp_file: Path | None = None
        if sel.footprint:
            if sel.footprint.file_path.parent.suffix.lower() == ".pretty":
                fp_file = sel.footprint.file_path
            else:
                pretty = preview_dir / "fp.pretty"
                pretty.mkdir(parents=True, exist_ok=True)
                fp_file = pretty / sel.footprint.file_path.name
                shutil.copy2(sel.footprint.file_path, fp_file)
        cli = self._safe_cli()
        sym_svg, fp_svg = (None, None)
        if cli is not None:
            sym_svg, fp_svg = render_asset_previews(sym_file, fp_file, [], preview_dir / "svgs", cli=cli)
            if sel.symbol is not None:
                cand = preview_dir / "svgs" / "sym_svg" / f"{sel.symbol.name}.svg"
                if cand.is_file():
                    sym_svg = cand
        self.sym_preview.set_svg(
            sym_svg,
            fallback=f"{sel.symbol.name}\n({len(sel.symbol.pins)} pins)" if sel.symbol else "No symbol selected",
        )
        self.fp_preview.set_svg(
            fp_svg,
            fallback=f"{sel.footprint.name}\n({len(sel.footprint.pad_numbers)} pads)" if sel.footprint else "No footprint selected",
        )
        self.mdl_preview.set_models(sel.models_3d)

    def _on_zip_asset_changed(self, _idx: int) -> None:
        if self._updating_ui or self._mode != "zip":
            return
        self._zip_prepared = None
        self._zip_validation = None
        self._populate_zip_naming_and_preview()

    def _refresh_duplicate_guard(self) -> None:
        lcsc_id = self._lcsc_assets.lcsc_id if (self._mode == "lcsc" and self._lcsc_assets) else ""
        matches = ComponentService(self.ctx.db).find_potential_duplicates(
            mpn=self.mpn_edit.text().strip(),
            lcsc_id=lcsc_id,
            symbol_name=self.sym_name_edit.text().strip(),
        )
        if matches:
            top = matches[0]
            self.dup_banner.set_status(
                f"Duplicate Notice: Already in library as {top.symbol_library}:{top.symbol_name} (MPN: {top.part_number})",
                "warning",
            )
            self.dup_banner.setVisible(True)
        else:
            self.dup_banner.setVisible(False)

    def _on_field_changed(self) -> None:
        if self._updating_ui:
            return
        self._zip_prepared = None
        self._zip_validation = None
        self._lcsc_prepared = None
        self._lcsc_validation = None
        self._refresh_duplicate_guard()

    def _apply_template(self) -> None:
        if self._mode == "zip":
            self._populate_zip_naming_and_preview()

    # ------------------------------------------------------------------ Step 3 Validate & Install
    def validate_and_continue(self) -> None:
        self.post_install_card.setVisible(False)
        self.add_another_btn.setVisible(False)
        self.open_folder_btn.setVisible(False)
        self.open_comps_btn.setVisible(False)
        proj_dir = self._active_project_dir()
        use_proj = self.scope_proj_radio.isChecked() and proj_dir is not None

        if self._mode == "zip" and self._zip_session is not None:
            sel = self._current_zip_selection()
            coll = ZipCollisionAction(str(self.collision_combo.currentData() or "ask"))
            cfg = ZipNamingConfig(
                symbol_library=self.sym_lib_edit.text().strip() or "KES_Components",
                symbol_name=self.sym_name_edit.text().strip(),
                footprint_library=self.fp_lib_edit.text().strip() or "KES_Packages",
                footprint_name=self.fp_name_edit.text().strip(),
                model_base_name=self.mdl_name_edit.text().strip(),
                datasheet_name=sel.datasheet.stem if sel.datasheet else "",
                reference_prefix=self.ref_edit.text().strip() or "U",
                default_value=self.mpn_edit.text().strip() or self.sym_name_edit.text().strip(),
                manufacturer=self.mfr_edit.text().strip(),
                mpn=self.mpn_edit.text().strip(),
                template_name=self.template_edit.text().strip() or "guided",
            )
            target = ZipImportTarget(
                scope=ZipImportScope.PROJECT if use_proj else ZipImportScope.GLOBAL,
                project_dir=proj_dir,
                global_root=paths.library_dir() / "KES_Global",
                register_tables=True,
                register_global_env_var=True,
                allow_partial_import=True,
                collision_action=coll,
            )
            rep, prep = self.zip_ctrl.prepare_and_validate(
                self._zip_session, sel, cfg, target, strip_broken_models=not sel.models_3d
            )
            off, rot = self.mdl_preview.current_transform()
            if prep.prepared_fp is not None and any(abs(v) > 1e-6 for v in (*off, *rot)):
                apply_model_transform_to_footprint(prep.prepared_fp, off, rot)
            self._zip_validation = rep
            self._zip_prepared = prep
            self._zip_cfg_cache = (sel, cfg, target)
            lines = [f"{k}: {v}" for k, v in rep.planned_paths.items()]
            if rep.issues:
                lines.extend(f"[{i.level.value.upper()}] {i.message}" for i in rep.issues)
            self.valid_badge.set_status(
                "Ready to Install" if rep.can_import else "Blocked — Check Issues",
                "success" if rep.can_import else "error",
            )
            self.valid_headline.setText(
                "All validation checks passed." if rep.can_import else "Resolve blocking issues below or expand Advanced Options."
            )
            self.valid_details_lbl.setText("\n".join(lines) or "No output paths computed.")
            self.install_btn.setEnabled(rep.can_import)
            if (
                rep.pin_pad is not None
                and rep.pin_pad.missing_pads_for_pins
                and rep.pin_pad.footprint_pads
                and sel.symbol is not None
            ):
                self._populate_remap_table(rep.pin_pad.missing_pads_for_pins, rep.pin_pad.footprint_pads)
                self.remap_card.setVisible(True)
            else:
                self.remap_card.setVisible(False)
            self.stepper.set_step_state(2, "active" if rep.can_import else "error")
            self.stack.setCurrentIndex(2)
            self.stepper.set_current_step(2)
            self.status_badge.set_status("Step 3", "success" if rep.can_import else "warning")
            return

        if self._mode == "lcsc" and self._lcsc_assets is not None:
            coll = LCSCCollisionAction(str(self.collision_combo.currentData() or "ask"))
            cfg = LCSCNamingConfig(
                lcsc_id=self._lcsc_assets.lcsc_id,
                preset=LCSCNamingPreset.CUSTOM,
                library_nickname=self.sym_lib_edit.text().strip() or "KES_Components",
                footprint_library_nickname=self.fp_lib_edit.text().strip() or "KES_Footprints",
                symbol_name=self.sym_name_edit.text().strip(),
                footprint_name=self.fp_name_edit.text().strip(),
                model_base_name=self.mdl_name_edit.text().strip(),
                reference_prefix=self.ref_edit.text().strip() or "U",
                default_value=self.mpn_edit.text().strip() or self.sym_name_edit.text().strip(),
                manufacturer=self.mfr_edit.text().strip(),
                mpn=self.mpn_edit.text().strip(),
                datasheet_url=self._lcsc_assets.datasheet_url,
            )
            target = LCSCImportTarget(
                scope=LCSCImportScope.PROJECT if use_proj else LCSCImportScope.GLOBAL,
                project_dir=proj_dir,
                global_root=paths.library_dir() / "KES_Global",
                register_tables=True,
                register_global_env_var=True,
                allow_without_3d=not bool(self._lcsc_assets.model_files),
                collision_action=coll,
            )
            rep, prep = self.lcsc_ctrl.prepare_and_validate(self._lcsc_assets, cfg, target)
            off, rot = self.mdl_preview.current_transform()
            if prep.prepared_fp is not None and any(abs(v) > 1e-6 for v in (*off, *rot)):
                apply_model_transform_to_footprint(prep.prepared_fp, off, rot)
            self._lcsc_validation = rep
            self._lcsc_prepared = prep
            self._lcsc_cfg_cache = (cfg, target)
            lines = [f"[{i.level.value.upper()}] {i.message}" for i in rep.issues]
            if rep.pin_pad is not None:
                lines.insert(
                    0,
                    f"Pin/Pad Check: {len(rep.pin_pad.symbol_pins)} pins vs {len(rep.pin_pad.footprint_pads)} pads",
                )
            self.valid_badge.set_status(
                "Ready to Install" if rep.can_import else "Blocked — Check Issues",
                "success" if rep.can_import else "error",
            )
            self.valid_headline.setText(
                "Validation passed." if rep.can_import else "Resolve blocking issues before installing."
            )
            self.valid_details_lbl.setText("\n".join(lines))
            self.install_btn.setEnabled(rep.can_import)
            self.stack.setCurrentIndex(2)
            self.stepper.set_current_step(2)

    def _populate_remap_table(self, missing_pins: list[str], fp_pads: list[str]) -> None:
        self.remap_table.setRowCount(len(missing_pins))
        for r, pin_num in enumerate(missing_pins):
            it = QTableWidgetItem(pin_num)
            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.remap_table.setItem(r, 0, it)
            cb = QComboBox()
            for pad in fp_pads:
                cb.addItem(pad)
            if r < len(fp_pads):
                cb.setCurrentIndex(r)
            self.remap_table.setCellWidget(r, 1, cb)

    def _apply_pin_remap(self) -> None:
        if self._mode != "zip" or self._zip_session is None:
            return
        sel = self._current_zip_selection()
        if sel.symbol is None:
            return
        pin_map: dict[str, str] = {}
        for r in range(self.remap_table.rowCount()):
            p_item = self.remap_table.item(r, 0)
            cb = self.remap_table.cellWidget(r, 1)
            if p_item is not None and isinstance(cb, QComboBox):
                pin_map[p_item.text()] = cb.currentText().strip()
        if not pin_map:
            return
        updated = remap_symbol_pins(sel.symbol.library_path, sel.symbol.name, pin_map)
        si = self.sym_combo.currentData()
        if isinstance(si, int) and 0 <= si < len(self._zip_session.catalog.symbols):
            self._zip_session.catalog.symbols[si] = updated
        self.validate_and_continue()

    def start_install(self) -> None:
        if self._mode == "zip" and self._zip_session is not None:
            if self._zip_validation is None or self._zip_prepared is None:
                self.validate_and_continue()
            if self._zip_validation is None or not self._zip_validation.can_import or self._zip_prepared is None:
                return
            sel, cfg, target = self._zip_cfg_cache
            self._set_busy(True, "Installing component into KiCad libraries...")
            w = ZipInstallWorker(
                self.zip_ctrl, self._zip_session, self._zip_prepared, sel, cfg, target, self._zip_validation
            )
            self._active_worker = w
            w.finished_ok.connect(self._on_zip_installed)
            w.failed.connect(self._on_worker_failed)
            w.start()
            return

        if self._mode == "lcsc" and self._lcsc_assets is not None:
            if self._lcsc_validation is None or self._lcsc_prepared is None:
                self.validate_and_continue()
            if self._lcsc_validation is None or not self._lcsc_validation.can_import or self._lcsc_prepared is None:
                return
            cfg, target = self._lcsc_cfg_cache
            try:
                summary = self.lcsc_ctrl.install(
                    self._lcsc_prepared, self._lcsc_assets, cfg, target, self._lcsc_validation
                )
                self._show_post_install(summary.library_root, summary.symbol_identifier, summary.footprint_identifier)
            except Exception as exc:  # noqa: BLE001
                self._on_worker_failed(str(exc))

    def _on_zip_installed(self, summary: ZipImportSummary) -> None:
        self._active_worker = None
        self._show_post_install(summary.library_root, summary.symbol_identifier, summary.footprint_identifier)

    def _show_post_install(self, library_root: Path, sym_id: str, fp_id: str) -> None:
        self._last_install_root = library_root
        self.stepper.set_step_state(2, "done")
        self.valid_badge.set_status("Installed Successfully", "success")
        self.valid_headline.setText(f"Installed {sym_id or fp_id} into {library_root}.")
        self.post_install_card.setVisible(True)
        self.add_another_btn.setVisible(True)
        self.open_folder_btn.setVisible(True)
        self.open_comps_btn.setVisible(True)
        self.refresh_history()
        self._set_busy(False, f"Installed {sym_id or fp_id}.", "success")

    def _on_worker_failed(self, err: str) -> None:
        self._active_worker = None
        self._set_busy(False, f"Error: {err}", "error")
        QMessageBox.critical(self, "Add Component Error", err)

    def _open_last_folder(self) -> None:
        if self._last_install_root and self._last_install_root.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_install_root)))

    def reset_flow(self) -> None:
        self._zip_prepared = None
        self._zip_validation = None
        self._lcsc_prepared = None
        self._lcsc_validation = None
        self.post_install_card.setVisible(False)
        self.add_another_btn.setVisible(False)
        self.open_folder_btn.setVisible(False)
        self.open_comps_btn.setVisible(False)
        self.install_btn.setEnabled(False)
        self.stack.setCurrentIndex(0)
        self.stepper.set_current_step(0)
        self.status_badge.set_status("Step 1", "info")
        self.status_lbl.setText("Pick LCSC part ID, Vendor ZIP archive, or Local library below.")

    def refresh_history(self) -> None:
        rows: list[tuple[str, str, str, str, str, str]] = []
        for r in self.lcsc_ctrl.list_recent_imports(limit=50):
            ts = r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "-"
            rows.append((ts, "LCSC", r.lcsc_id, r.scope, f"{r.library_nickname}:{r.symbol_name}", f"{r.footprint_library}:{r.footprint_name}"))
        for z in self.zip_ctrl.list_import_history(limit=50):
            ts = z.created_at.strftime("%Y-%m-%d %H:%M") if z.created_at else "-"
            rows.append((ts, "ZIP", Path(z.source_zip).name, z.scope, f"{z.symbol_library}:{z.symbol_name}" if z.symbol_name else "-", f"{z.footprint_library}:{z.footprint_name}" if z.footprint_name else "-"))
        rows.sort(key=lambda item: item[0], reverse=True)
        self.history_table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for c, val in enumerate(row):
                self.history_table.setItem(i, c, QTableWidgetItem(val))

    def closeEvent(self, event) -> None:  # noqa: N802
        if hasattr(self._active_worker, "isRunning") and self._active_worker.isRunning():
            self._active_worker.wait(5000)
        self.zip_ctrl.cleanup_session()
        self.lcsc_ctrl.cleanup_session()
        super().closeEvent(event)
