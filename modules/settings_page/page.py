"""Settings module: KiCad CLI path, theme and diagnostic paths."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_helpers import make_card, make_page_header
from core import paths
from modules.lcsc_importer.lcsc_backend import detect_backend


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

        acard, alay = make_card("Appearance & UI Flow")
        aform = QFormLayout()
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["dark", "light"])
        self.theme_combo.setCurrentText(self.ctx.settings.theme)
        self.theme_combo.currentTextChanged.connect(self.ctx.set_theme)
        aform.addRow("Theme:", self.theme_combo)
        self.guided_chk = QCheckBox("Guided Mode (collapse Advanced Options drawers by default)")
        self.guided_chk.setChecked(not self.ctx.settings.show_advanced_by_default)
        self.guided_chk.toggled.connect(self._on_guided_toggled)
        aform.addRow("Workflow complexity:", self.guided_chk)
        alay.addLayout(aform)
        lay.addWidget(acard)

        lcard, llay = make_card("Custom Library Search Directories (Portable Exporter Tier 4)")
        self.custom_dirs_list = QListWidget()
        self.custom_dirs_list.setMaximumHeight(110)
        for d in self.ctx.settings.custom_library_dirs:
            self.custom_dirs_list.addItem(d)
        llay.addWidget(self.custom_dirs_list)
        lbtns = QHBoxLayout()
        add_dir_btn = QPushButton("Add Directory...")
        add_dir_btn.clicked.connect(self._add_custom_dir)
        rem_dir_btn = QPushButton("Remove Selected")
        rem_dir_btn.clicked.connect(self._remove_custom_dir)
        lbtns.addWidget(add_dir_btn)
        lbtns.addWidget(rem_dir_btn)
        lbtns.addStretch()
        llay.addLayout(lbtns)
        lay.addWidget(lcard)

        ecard, elay = make_card("LCSC Importer Backend (easyeda2kicad)")
        eform = QFormLayout()
        be_row = QHBoxLayout()
        self.easyeda_edit = QLineEdit(self.ctx.settings.easyeda2kicad_path or "")
        self.easyeda_edit.setPlaceholderText("Auto-detect (easyeda2kicad on PATH or python -m easyeda2kicad)")
        be_browse = QPushButton("Browse...")
        be_browse.clicked.connect(self._browse_easyeda)
        be_row.addWidget(self.easyeda_edit, 1)
        be_row.addWidget(be_browse)
        eform.addRow("easyeda2kicad / Python:", be_row)

        g_row = QHBoxLayout()
        default_global = str(paths.library_dir() / "KES_Global")
        self.global_lib_edit = QLineEdit(self.ctx.settings.kes_global_library_dir or "")
        self.global_lib_edit.setPlaceholderText(f"Default: {default_global}")
        g_browse = QPushButton("Browse...")
        g_browse.clicked.connect(self._browse_global_lib)
        g_row.addWidget(self.global_lib_edit, 1)
        g_row.addWidget(g_browse)
        eform.addRow("Global KES library root:", g_row)

        self.easyeda_status_lbl = QLabel()
        self.easyeda_status_lbl.setStyleSheet("background: transparent;")
        eform.addRow("Backend status:", self.easyeda_status_lbl)

        note_lbl = QLabel(
            "Note: easyeda2kicad runs externally via subprocess and is distributed upstream under AGPL-3.0."
        )
        note_lbl.setWordWrap(True)
        note_lbl.setStyleSheet("background: transparent; color: #9aa0a6;")
        elay.addLayout(eform)
        elay.addWidget(note_lbl)

        ebtns = QHBoxLayout()
        save_be_btn = QPushButton("Save & Re-detect")
        save_be_btn.clicked.connect(self._save_lcsc_settings)
        ebtns.addWidget(save_be_btn)
        ebtns.addStretch()
        elay.addLayout(ebtns)
        lay.addWidget(ecard)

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
        self._update_easyeda_status()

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

    def _on_guided_toggled(self, guided: bool) -> None:
        self.ctx.settings.show_advanced_by_default = not guided
        self.ctx.settings_mgr.save()

    def _clear_kicad(self) -> None:
        self.cli_edit.clear()
        self._save_kicad()

    def _update_detected(self, inst) -> None:
        if inst is None:
            self.detected_lbl.setText("Not found")
        else:
            self.detected_lbl.setText(f"KiCad {inst.version} ({inst.cli_path})")

    def _add_custom_dir(self) -> None:
        p = QFileDialog.getExistingDirectory(self, "Add Custom Library Directory", "")
        if p and p not in self.ctx.settings.custom_library_dirs:
            self.ctx.settings.custom_library_dirs.append(p)
            self.ctx.settings_mgr.save()
            self.custom_dirs_list.addItem(p)

    def _remove_custom_dir(self) -> None:
        row = self.custom_dirs_list.currentRow()
        if row >= 0:
            item = self.custom_dirs_list.takeItem(row)
            if item and item.text() in self.ctx.settings.custom_library_dirs:
                self.ctx.settings.custom_library_dirs.remove(item.text())
                self.ctx.settings_mgr.save()

    def _browse_easyeda(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select easyeda2kicad or Python executable",
            "",
            "Executable (*.exe *.bat *.cmd *);;All Files (*)",
        )
        if file_path:
            self.easyeda_edit.setText(file_path)

    def _browse_global_lib(self) -> None:
        dir_path = QFileDialog.getExistingDirectory(self, "Select Global KES Library Root", "")
        if dir_path:
            self.global_lib_edit.setText(dir_path)

    def _save_lcsc_settings(self) -> None:
        self.ctx.settings.easyeda2kicad_path = self.easyeda_edit.text().strip() or None
        self.ctx.settings.kes_global_library_dir = self.global_lib_edit.text().strip() or None
        self.ctx.settings_mgr.save()
        self._update_easyeda_status()

    def _update_easyeda_status(self) -> None:
        info = detect_backend(self.ctx.settings.easyeda2kicad_path)
        if info.available:
            self.easyeda_status_lbl.setText(f"easyeda2kicad v{info.version} ({info.executable_path})")
        else:
            self.easyeda_status_lbl.setText(f"Not detected — {info.error}")
