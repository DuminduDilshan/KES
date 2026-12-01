"""Settings module: KiCad CLI path, theme and diagnostic paths."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_helpers import make_card, make_page_header
from core import paths


class SettingsPage(QWidget):
    def __init__(self, ctx: ApplicationContext):
        super().__init__()
        self.ctx = ctx

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)
        lay.addWidget(make_page_header("Settings", "Paths, appearance and diagnostics."))

        kcard, klay = make_card("KiCad Configuration")
        form = QFormLayout()
        path_row = QHBoxLayout()
        self.cli_edit = QLineEdit(self.ctx.settings.kicad_cli_path or "")
        self.cli_edit.setPlaceholderText("Auto-detect from PATH and Program Files")
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse_cli)
        path_row.addWidget(self.cli_edit, 1)
        path_row.addWidget(browse_btn)
        form.addRow("kicad-cli executable:", path_row)

        self.detected_lbl = QLabel()
        self.detected_lbl.setStyleSheet("background: transparent;")
        form.addRow("Detected:", self.detected_lbl)
        klay.addLayout(form)

        btn_row = QHBoxLayout()
        save_btn = QPushButton("Save & Re-detect")
        save_btn.setObjectName("Primary")
        save_btn.clicked.connect(self._save_kicad)
        clear_btn = QPushButton("Use Auto-detect")
        clear_btn.clicked.connect(self._clear_kicad)
        btn_row.addWidget(save_btn)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch()
        klay.addLayout(btn_row)
        lay.addWidget(kcard)

        acard, alay = make_card("Appearance")
        aform = QFormLayout()
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["dark", "light"])
        self.theme_combo.setCurrentText(self.ctx.settings.theme)
        self.theme_combo.currentTextChanged.connect(self.ctx.set_theme)
        aform.addRow("Theme:", self.theme_combo)
        alay.addLayout(aform)
        lay.addWidget(acard)

        dcard, dlay = make_card("Local Data Locations")
        info = QLabel(
            f"Data directory: {paths.app_data_dir()}\n"
            f"Database: {paths.database_path()}\n"
            f"Logs: {paths.log_dir()}\n"
            f"Backups: {paths.backup_dir()}"
        )
        info.setTextInteractionFlags(info.textInteractionFlags())
        info.setStyleSheet("background: transparent;")
        dlay.addWidget(info)
        lay.addWidget(dcard)

        lay.addStretch()
        self.ctx.kicad_changed.connect(self._update_detected)
        self._update_detected(self.ctx.kicad)

    def _browse_cli(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Select kicad-cli", "", "Executable (kicad-cli.exe kicad-cli);;All Files (*)"
        )
        if file_path:
            self.cli_edit.setText(file_path)

    def _save_kicad(self) -> None:
        text = self.cli_edit.text().strip()
        self.ctx.settings.kicad_cli_path = text or None
        self.ctx.settings_mgr.save()
        self.ctx.refresh_kicad()

    def _clear_kicad(self) -> None:
        self.cli_edit.clear()
        self._save_kicad()

    def _update_detected(self, inst) -> None:
        if inst is None:
            self.detected_lbl.setText("Not found")
        else:
            self.detected_lbl.setText(f"KiCad {inst.version} ({inst.cli_path})")
