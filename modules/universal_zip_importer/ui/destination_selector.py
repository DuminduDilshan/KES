"""Destination scope, KiCad registration, collision handling & validation preview widget."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from application.ui_components import AdvancedDrawer
from application.ui_helpers import make_card
from core import paths
from modules.universal_zip_importer.models import (
    CollisionAction,
    ComponentSelection,
    ImportScope,
    ValidationLevel,
    ZipImportTarget,
    ZipNamingConfig,
    ZipValidationReport,
)
from modules.universal_zip_importer.naming_manager import resolve_zip_destination_layout


class DestinationSelectorWidget(QWidget):
    """Configures Project vs Global destination, collision handling, and shows validation output."""

    target_changed = Signal()

    def __init__(self, project_dir: Path | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        card, lay = make_card("Step 7 & 8 — Destination Scope, Validation & Conflict Resolution")

        scope_row = QHBoxLayout()
        self.project_radio = QRadioButton("Active KiCad Project (./KES_Libraries)")
        self.global_radio = QRadioButton("Global KES Shared Library")
        if project_dir is not None:
            self.project_radio.setChecked(True)
        else:
            self.global_radio.setChecked(True)
        self.project_radio.toggled.connect(lambda _v: self._emit_changed())
        self.global_radio.toggled.connect(lambda _v: self._emit_changed())
        scope_row.addWidget(self.project_radio)
        scope_row.addWidget(self.global_radio)
        scope_row.addStretch()
        lay.addLayout(scope_row)

        self.advanced_drawer = AdvancedDrawer("Advanced Destination & Collision Options", expanded=False)
        adv_lay = self.advanced_drawer.content_layout()

        dirs = QGridLayout()
        dirs.setSpacing(6)
        dirs.addWidget(QLabel("Project Folder:"), 0, 0)
        self.project_edit = QLineEdit(str(project_dir) if project_dir is not None else "")
        self.project_edit.textChanged.connect(lambda _t: self._emit_changed())
        proj_btn = QPushButton("Browse...")
        proj_btn.clicked.connect(lambda: self._pick_dir(self.project_edit, "Select KiCad Project Directory"))
        dirs.addWidget(self.project_edit, 0, 1)
        dirs.addWidget(proj_btn, 0, 2)

        dirs.addWidget(QLabel("Global Library Root:"), 1, 0)
        self.global_edit = QLineEdit(str(paths.library_dir() / "KES_Global"))
        self.global_edit.textChanged.connect(lambda _t: self._emit_changed())
        glob_btn = QPushButton("Browse...")
        glob_btn.clicked.connect(lambda: self._pick_dir(self.global_edit, "Select Global KES Library Root"))
        dirs.addWidget(self.global_edit, 1, 1)
        dirs.addWidget(glob_btn, 1, 2)
        dirs.setColumnStretch(1, 1)
        adv_lay.addLayout(dirs)

        opts = QHBoxLayout()
        self.register_tables_chk = QCheckBox("Register in sym-lib-table / fp-lib-table")
        self.register_tables_chk.setChecked(True)
        self.strip_broken_chk = QCheckBox("Strip broken external 3D references if none selected")
        self.strip_broken_chk.setChecked(False)
        opts.addWidget(self.register_tables_chk)
        opts.addWidget(self.strip_broken_chk)
        opts.addWidget(QLabel("If Collision:"))
        self.collision_combo = QComboBox()
        self.collision_combo.addItem("Block & Ask", CollisionAction.ASK.value)
        self.collision_combo.addItem("Auto-Rename (_1, _2...)", CollisionAction.RENAME.value)
        self.collision_combo.addItem("Overwrite Existing", CollisionAction.OVERWRITE.value)
        self.collision_combo.addItem("Skip Duplicate", CollisionAction.SKIP.value)
        opts.addWidget(self.collision_combo)
        opts.addStretch()
        adv_lay.addLayout(opts)
        lay.addWidget(self.advanced_drawer)

        self.planned_lbl = QLabel("Planned paths will appear after analysis.")
        self.planned_lbl.setWordWrap(True)
        self.planned_lbl.setStyleSheet("opacity: 0.9; background: transparent;")
        lay.addWidget(self.planned_lbl)

        self.validation_box = QPlainTextEdit()
        self.validation_box.setReadOnly(True)
        self.validation_box.setMinimumHeight(130)
        self.validation_box.setPlaceholderText("Click Validate to inspect pin/pad checks, library linking, and collisions.")
        lay.addWidget(self.validation_box)

        root.addWidget(card)

    def _pick_dir(self, target_edit: QLineEdit, title: str) -> None:
        chosen = QFileDialog.getExistingDirectory(self, title, target_edit.text().strip() or str(paths.app_data_dir()))
        if chosen:
            target_edit.setText(chosen)

    def set_project_dir(self, project_dir: Path | None) -> None:
        if project_dir is not None:
            self.project_edit.setText(str(project_dir))
            self.project_radio.setChecked(True)

    def build_target(self) -> ZipImportTarget:
        scope = ImportScope.PROJECT if self.project_radio.isChecked() else ImportScope.GLOBAL
        proj_txt = self.project_edit.text().strip()
        glob_txt = self.global_edit.text().strip()
        coll_raw = str(self.collision_combo.currentData() or CollisionAction.ASK.value)
        return ZipImportTarget(
            scope=scope,
            project_dir=Path(proj_txt) if proj_txt else None,
            global_root=Path(glob_txt) if glob_txt else (paths.library_dir() / "KES_Global"),
            register_tables=self.register_tables_chk.isChecked(),
            register_global_env_var=True,
            allow_partial_import=True,
            collision_action=CollisionAction(coll_raw),
        )

    def strip_broken_models(self) -> bool:
        return self.strip_broken_chk.isChecked()

    def update_planned_paths(self, config: ZipNamingConfig | None, selection: ComponentSelection | None) -> None:
        if config is None or selection is None:
            self.planned_lbl.setText("Planned paths will appear after analysis.")
            return
        try:
            target = self.build_target()
            layout = resolve_zip_destination_layout(config, target, selection)
            lines = [f"Library Root: {layout.library_root}"]
            if layout.symbol_lib_path:
                lines.append(f"Symbol: {layout.symbol_lib_path}  ({config.symbol_library}:{config.symbol_name})")
            if layout.footprint_file_path:
                lines.append(
                    f"Footprint: {layout.footprint_file_path}  ({config.footprint_library}:{config.footprint_name})"
                )
            if selection.models_3d:
                lines.append(f"3D Folder: {layout.model_dir}")
            if layout.datasheet_path:
                lines.append(f"Datasheet: {layout.datasheet_path}")
            self.planned_lbl.setText("\n".join(lines))
        except Exception as exc:  # noqa: BLE001
            self.planned_lbl.setText(f"Target configuration note: {exc}")

    def set_validation_report(self, report: ZipValidationReport | None) -> None:
        if report is None:
            self.validation_box.clear()
            return
        lines: list[str] = [
            f"Validation Status: {'READY TO IMPORT' if report.can_import else 'BLOCKED'}"
        ]
        if report.pin_pad is not None:
            pp = report.pin_pad
            lines.append(
                f"Pin/Pad Check: {len(pp.symbol_pins)} symbol pins vs {len(pp.footprint_pads)} footprint pads"
                + (
                    f" (missing pads: {', '.join(pp.missing_pads_for_pins)})"
                    if pp.missing_pads_for_pins
                    else " (matched)"
                )
            )
        for iss in report.issues:
            tag = iss.level.value.upper()
            lines.append(f"[{tag}] ({iss.code}) {iss.message}")
            if iss.detail:
                lines.append(f"    {iss.detail}")
        if report.manual_checks:
            lines.append("Recommended Manual Checks:")
            lines.extend(f"  - {c}" for c in report.manual_checks)
        self.validation_box.setPlainText("\n".join(lines))

    def _emit_changed(self) -> None:
        self.target_changed.emit()
