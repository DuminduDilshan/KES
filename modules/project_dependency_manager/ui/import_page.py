"""Page 1 — Import Project with drag-and-drop, file/folder/ZIP pickers & multi-project selector (§13)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_helpers import make_card


class DropZoneFrame(QFrame):
    def __init__(self, on_path_dropped: Callable[[Path], None]):
        super().__init__()
        self.on_path_dropped = on_path_dropped
        self.setObjectName("Card")
        self.setAcceptDrops(True)
        self.setMinimumHeight(110)
        lay = QVBoxLayout(self)
        lbl = QLabel(
            "Drag & drop a .kicad_pro, .kicad_sch, .kicad_pcb, project folder, or .zip archive here"
        )
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("font-size: 14px; color: #93c5fd; background: transparent;")
        lay.addWidget(lbl)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        urls = event.mimeData().urls()
        if urls:
            local = urls[0].toLocalFile()
            if local:
                self.on_path_dropped(Path(local))


class ImportProjectSubPage(QWidget):
    def __init__(self, ctx: ApplicationContext, on_analyze: Callable[[Path, Path | None], None]):
        super().__init__()
        self.ctx = ctx
        self.on_analyze = on_analyze
        self._candidates: list[Path] = []

        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        self.drop_zone = DropZoneFrame(self.set_input_path)
        lay.addWidget(self.drop_zone)

        icard, ilay = make_card("Select Project Source")
        row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Path to .kicad_pro, .kicad_sch, .kicad_pcb, folder or .zip...")
        file_btn = QPushButton("Browse File...")
        file_btn.clicked.connect(self._pick_file)
        dir_btn = QPushButton("Browse Folder...")
        dir_btn.clicked.connect(self._pick_dir)
        zip_btn = QPushButton("Import ZIP...")
        zip_btn.clicked.connect(self._pick_zip)
        cur_btn = QPushButton("Use Open Project")
        cur_btn.clicked.connect(self._use_current)
        row.addWidget(self.path_edit, 1)
        row.addWidget(file_btn)
        row.addWidget(dir_btn)
        row.addWidget(zip_btn)
        row.addWidget(cur_btn)
        ilay.addLayout(row)

        # Multi-project disambiguation selector (shown when needed)
        crow = QHBoxLayout()
        self.cand_lbl = QLabel("Multiple projects found — select target:")
        self.cand_combo = QComboBox()
        self.cand_lbl.setVisible(False)
        self.cand_combo.setVisible(False)
        crow.addWidget(self.cand_lbl)
        crow.addWidget(self.cand_combo, 1)
        ilay.addLayout(crow)

        brow = QHBoxLayout()
        self.kicad_lbl = QLabel()
        self.kicad_lbl.setStyleSheet("background: transparent;")
        self.analyze_btn = QPushButton("Analyse Project & Dependencies")
        self.analyze_btn.setObjectName("Primary")
        self.analyze_btn.clicked.connect(self._trigger_analyze)
        brow.addWidget(self.kicad_lbl, 1)
        brow.addWidget(self.analyze_btn)
        ilay.addLayout(brow)

        lay.addWidget(icard)
        lay.addStretch()

        self.ctx.kicad_changed.connect(self._update_kicad)
        self.ctx.project_changed.connect(self._on_project_changed)
        self._update_kicad(self.ctx.kicad)
        if self.ctx.current_project is not None:
            self.path_edit.setText(str(self.ctx.current_project.project_file))

    def _on_project_changed(self, proj) -> None:
        if proj is not None:
            self.set_input_path(proj.project_file)

    def _update_kicad(self, inst) -> None:
        self.kicad_lbl.setText(
            f"Detected KiCad CLI: {inst.version} ({inst.cli_path})"
            if inst
            else "KiCad CLI: not detected (analysis works offline; isolated CLI validation will report Not Tested)"
        )

    def set_input_path(self, path: Path) -> None:
        self.path_edit.setText(str(path))
        self.clear_candidates()

    def set_candidates(self, candidates: list[Path]) -> None:
        self._candidates = candidates
        self.cand_combo.clear()
        for c in candidates:
            self.cand_combo.addItem(f"{c.name}  ({c.parent})", str(c))
        show = len(candidates) > 1
        self.cand_lbl.setVisible(show)
        self.cand_combo.setVisible(show)

    def clear_candidates(self) -> None:
        self._candidates = []
        self.cand_combo.clear()
        self.cand_lbl.setVisible(False)
        self.cand_combo.setVisible(False)

    def _pick_file(self) -> None:
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Select KiCad File",
            self.ctx.settings.last_open_dir or "",
            "KiCad Files (*.kicad_pro *.kicad_sch *.kicad_pcb);;All Files (*)",
        )
        if p:
            self.set_input_path(Path(p))

    def _pick_dir(self) -> None:
        p = QFileDialog.getExistingDirectory(self, "Select Project Folder", self.ctx.settings.last_open_dir or "")
        if p:
            self.set_input_path(Path(p))

    def _pick_zip(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Select Project ZIP", "", "ZIP Archives (*.zip)")
        if p:
            self.set_input_path(Path(p))

    def _use_current(self) -> None:
        if self.ctx.current_project is not None:
            self.set_input_path(self.ctx.current_project.project_file)

    def _trigger_analyze(self) -> None:
        raw = self.path_edit.text().strip()
        if not raw:
            return
        selected = Path(self.cand_combo.currentData()) if self.cand_combo.isVisible() and self.cand_combo.currentData() else None
        self.on_analyze(Path(raw), selected)
