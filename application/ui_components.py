"""Shared UI/UX design-system components for KES v2.3+."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import func, select

from application.application_context import ApplicationContext
from database.models import (
    BOMRecord,
    Component,
    LCSCImportRecord,
    PortableExportRecord,
    Project,
    ValidationReport,
    ZipImportRecord,
)
from integrations.kicad_project import launch_in_kicad


class StatusBadge(QLabel):
    """Semantic status pill styled dynamically via theme QSS (`statusVariant`)."""

    VALID_VARIANTS = ("neutral", "success", "warning", "info", "error")

    def __init__(self, text: str = "", variant: str = "neutral", parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setObjectName("StatusBadge")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._variant = "neutral"
        self.set_status(text, variant)

    @property
    def variant(self) -> str:
        return self._variant

    def set_status(self, text: str, variant: str = "neutral") -> None:
        clean = variant if variant in self.VALID_VARIANTS else "neutral"
        self._variant = clean
        self.setText(text)
        self.setProperty("statusVariant", clean)
        self.style().unpolish(self)
        self.style().polish(self)


class AdvancedDrawer(QFrame):
    """Progressive-disclosure collapsible drawer (collapsed by default in Guided Mode)."""

    toggled = Signal(bool)

    def __init__(
        self,
        title: str = "Advanced Options",
        expanded: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("AdvancedDrawer")
        self._base_title = title
        self._expanded = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.toggle_btn = QPushButton()
        self.toggle_btn.setObjectName("AdvancedDrawerToggle")
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.clicked.connect(lambda checked: self.set_expanded(checked))
        root.addWidget(self.toggle_btn)

        self._body = QWidget()
        self._body.setObjectName("AdvancedDrawerBody")
        self._body_lay = QVBoxLayout(self._body)
        self._body_lay.setContentsMargins(12, 8, 12, 12)
        self._body_lay.setSpacing(8)
        root.addWidget(self._body)

        self.set_expanded(expanded, emit_signal=False)

    def content_layout(self) -> QVBoxLayout:
        return self._body_lay

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool, emit_signal: bool = True) -> None:
        self._expanded = bool(expanded)
        arrow = "▾" if self._expanded else "▸"
        self.toggle_btn.blockSignals(True)
        self.toggle_btn.setChecked(self._expanded)
        self.toggle_btn.blockSignals(False)
        self.toggle_btn.setText(f"{arrow}  {self._base_title}")
        self._body.setVisible(self._expanded)
        if emit_signal:
            self.toggled.emit(self._expanded)


class WorkflowStepper(QFrame):
    """Horizontal numbered workflow stepper showing active, completed, pending & blocked steps."""

    step_clicked = Signal(int)

    def __init__(self, steps: list[str] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("WorkflowStepper")
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(8, 6, 8, 6)
        self._lay.setSpacing(6)
        self._buttons: list[QPushButton] = []
        self._labels: list[str] = []
        self._states: list[str] = []
        self._current = 0
        if steps:
            self.set_steps(steps)

    def set_steps(self, steps: list[str]) -> None:
        while self._lay.count():
            item = self._lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._buttons.clear()
        self._labels = list(steps)
        self._states = ["pending"] * len(steps)
        for idx, title in enumerate(steps):
            btn = QPushButton(f"{idx + 1}. {title}")
            btn.setObjectName("WorkflowStepBtn")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _c=False, i=idx: self.step_clicked.emit(i))
            self._buttons.append(btn)
            self._lay.addWidget(btn)
            if idx < len(steps) - 1:
                sep = QLabel("→")
                sep.setObjectName("WorkflowStepArrow")
                self._lay.addWidget(sep)
        self._lay.addStretch(1)
        if steps:
            self.set_current_step(0)

    def set_current_step(self, index: int) -> None:
        if not self._buttons:
            return
        self._current = max(0, min(index, len(self._buttons) - 1))
        for i in range(len(self._buttons)):
            if i < self._current:
                self._states[i] = "done"
            elif i == self._current:
                self._states[i] = "active"
            elif self._states[i] == "error":
                pass
            else:
                self._states[i] = "pending"
        self._refresh()

    def set_step_state(self, index: int, state: str) -> None:
        if 0 <= index < len(self._buttons):
            self._states[index] = state
            self._refresh()

    def current_step(self) -> int:
        return self._current

    def _refresh(self) -> None:
        for idx, (btn, title, state) in enumerate(zip(self._buttons, self._labels, self._states)):
            prefix = "✓ " if state == "done" else ("! " if state == "error" else "")
            btn.setText(f"{prefix}{idx + 1}. {title}")
            btn.setChecked(idx == self._current)
            btn.setProperty("stepState", state)
            btn.style().unpolish(btn)
            btn.style().polish(btn)


class EmptyStateCard(QFrame):
    """Consistent friendly prompt card when a workspace or dataset is not ready."""

    action_clicked = Signal()

    def __init__(
        self,
        title: str,
        description: str,
        action_text: str = "Get Started",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("EmptyStateCard")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(12)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self.title_lbl = QLabel(title)
        self.title_lbl.setStyleSheet("font-weight: 600; font-size: 13px; background: transparent;")
        self.desc_lbl = QLabel(description)
        self.desc_lbl.setWordWrap(True)
        self.desc_lbl.setObjectName("PageSubtitle")
        self.desc_lbl.setStyleSheet("background: transparent;")
        text_col.addWidget(self.title_lbl)
        text_col.addWidget(self.desc_lbl)
        lay.addLayout(text_col, 1)

        self.action_btn = QPushButton(action_text)
        self.action_btn.setObjectName("Primary")
        self.action_btn.clicked.connect(lambda: self.action_clicked.emit())
        lay.addWidget(self.action_btn)


class SidebarSection(QWidget):
    """Collapsible workflow group in the KES sidebar."""

    def __init__(self, title: str, expanded: bool = True, parent: QWidget | None = None):
        super().__init__(parent)
        self._title = title
        self._user_expanded = expanded
        self._buttons: list[tuple[str, QPushButton]] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 2)
        lay.setSpacing(1)

        self.header_btn = QPushButton()
        self.header_btn.setObjectName("SidebarSectionHeader")
        self.header_btn.setCheckable(True)
        self.header_btn.clicked.connect(lambda checked: self.set_expanded(checked, user_initiated=True))
        lay.addWidget(self.header_btn)

        self._items_box = QWidget()
        self._items_lay = QVBoxLayout(self._items_box)
        self._items_lay.setContentsMargins(0, 0, 0, 0)
        self._items_lay.setSpacing(1)
        lay.addWidget(self._items_box)

        self.set_expanded(expanded, user_initiated=False)

    def add_button(self, name: str, button: QPushButton) -> None:
        self._buttons.append((name, button))
        self._items_lay.addWidget(button)

    def is_expanded(self) -> bool:
        return self._items_box.isVisible()

    def set_expanded(self, expanded: bool, user_initiated: bool = False) -> None:
        if user_initiated:
            self._user_expanded = bool(expanded)
        arrow = "▾" if expanded else "▸"
        self.header_btn.blockSignals(True)
        self.header_btn.setChecked(expanded)
        self.header_btn.blockSignals(False)
        self.header_btn.setText(f"{arrow}  {self._title.upper()}")
        self._items_box.setVisible(bool(expanded))

    def contains_module(self, name: str) -> bool:
        return any(m == name for m, _ in self._buttons)

    def apply_filter(self, query: str) -> bool:
        q = query.strip().lower()
        if not q:
            for _, btn in self._buttons:
                btn.setVisible(True)
            self.setVisible(True)
            self.set_expanded(self._user_expanded, user_initiated=False)
            return True

        any_match = False
        for name, btn in self._buttons:
            matched = q in name.lower() or q in self._title.lower()
            btn.setVisible(matched)
            if matched:
                any_match = True
        self.setVisible(any_match)
        if any_match:
            self.set_expanded(True, user_initiated=False)
        return any_match


def compute_project_workflow_state(ctx: ApplicationContext) -> dict:
    """Inspect active project status & latest DB validation/export records for live workflow cues."""
    proj = ctx.current_project
    state = {
        "has_project": proj is not None,
        "project_name": proj.name if proj is not None else "",
        "parts_count": 0,
        "erc_status": "missing",  # ok | issues | missing
        "drc_status": "missing",  # ok | issues | missing
        "bom_count": 0,
        "export_status": "missing",
        "next_label": "Next: Open / Create Project →",
        "next_target": "Projects",
    }
    try:
        with ctx.db.session() as s:
            c_cnt = int(s.execute(select(func.count(Component.id))).scalar_one() or 0)
            l_cnt = int(s.execute(select(func.count(LCSCImportRecord.id))).scalar_one() or 0)
            z_cnt = int(s.execute(select(func.count(ZipImportRecord.id))).scalar_one() or 0)
            state["parts_count"] = max(c_cnt, l_cnt + z_cnt)

            if proj is None:
                return state

            proj_rec = s.execute(
                select(Project).where(Project.project_file == str(proj.project_file))
            ).scalar_one_or_none()
            if proj_rec is None:
                proj_rec = s.execute(select(Project).where(Project.name == proj.name)).scalar_one_or_none()

            if proj_rec is not None:
                erc_rep = s.execute(
                    select(ValidationReport)
                    .where(ValidationReport.project_id == proj_rec.id, ValidationReport.report_type == "erc")
                    .order_by(ValidationReport.id.desc())
                    .limit(1)
                ).scalar_one_or_none()
                if erc_rep is not None:
                    state["erc_status"] = "ok" if erc_rep.status.lower() == "ok" else "issues"

                drc_rep = s.execute(
                    select(ValidationReport)
                    .where(ValidationReport.project_id == proj_rec.id, ValidationReport.report_type == "drc")
                    .order_by(ValidationReport.id.desc())
                    .limit(1)
                ).scalar_one_or_none()
                if drc_rep is not None:
                    state["drc_status"] = "ok" if drc_rep.status.lower() == "ok" else "issues"

                state["bom_count"] = int(
                    s.execute(select(func.count(BOMRecord.id)).where(BOMRecord.project_id == proj_rec.id)).scalar_one()
                    or 0
                )

            exp_rec = s.execute(
                select(PortableExportRecord)
                .where(PortableExportRecord.project_name == proj.name)
                .order_by(PortableExportRecord.id.desc())
                .limit(1)
            ).scalar_one_or_none()
            if exp_rec is not None:
                state["export_status"] = exp_rec.portability_status

        if state["erc_status"] != "ok":
            state["next_label"] = "Next: Run Schematic ERC →"
            state["next_target"] = "Schematic Assistant"
        elif state["drc_status"] != "ok":
            state["next_label"] = "Next: Run PCB DRC →"
            state["next_target"] = "PCB Assistant"
        elif state["export_status"] == "missing":
            state["next_label"] = "Next: Export Portable ZIP →"
            state["next_target"] = "Portable Exporter"
        else:
            state["next_label"] = "Next: Manufacturing Package →"
            state["next_target"] = "Manufacturing"
    except Exception:  # noqa: BLE001
        pass
    return state


class ProjectContextBar(QFrame):
    """Persistent top bar showing active project, KiCad launcher, backup, theme & live next step."""

    open_project_requested = Signal()

    def __init__(
        self,
        ctx: ApplicationContext,
        navigate: Callable[[str], None],
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.ctx = ctx
        self.navigate = navigate
        self._next_target = "Projects"
        self.setObjectName("ProjectBar")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 7, 14, 7)
        lay.setSpacing(8)

        lbl = QLabel("Active Project:")
        lbl.setStyleSheet("font-weight: 600; background: transparent;")
        lay.addWidget(lbl)

        self.project_combo = QComboBox()
        self.project_combo.setMinimumWidth(220)
        self.project_combo.activated.connect(self._on_recent_selected)
        lay.addWidget(self.project_combo)

        self.open_btn = QPushButton("Open...")
        self.open_btn.clicked.connect(lambda: self.open_project_requested.emit())
        lay.addWidget(self.open_btn)

        self.kicad_open_btn = QPushButton("Open in KiCad")
        self.kicad_open_btn.setEnabled(False)
        self.kicad_open_btn.clicked.connect(self._open_in_kicad)
        lay.addWidget(self.kicad_open_btn)

        self.backup_btn = QPushButton("Quick Backup")
        self.backup_btn.setEnabled(False)
        self.backup_btn.clicked.connect(self._quick_backup)
        lay.addWidget(self.backup_btn)

        lay.addStretch(1)

        self.next_btn = QPushButton("Next: Open / Create Project →")
        self.next_btn.setObjectName("Primary")
        self.next_btn.clicked.connect(lambda: self.navigate(self._next_target))
        lay.addWidget(self.next_btn)

        self.kicad_badge = StatusBadge("KiCad: checking...", "warning")
        self.kicad_badge.setCursor(Qt.CursorShape.PointingHandCursor)
        lay.addWidget(self.kicad_badge)

        self.theme_btn = QPushButton()
        self.theme_btn.clicked.connect(self._toggle_theme)
        lay.addWidget(self.theme_btn)

        self.refresh_state()

    def refresh_state(self) -> None:
        proj = self.ctx.current_project
        wf = compute_project_workflow_state(self.ctx)
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        if proj is None:
            self.project_combo.addItem("(No project open)", "")
            self.backup_btn.setEnabled(False)
            self.kicad_open_btn.setEnabled(False)
        else:
            self.project_combo.addItem(f"{proj.name}  ({proj.directory.name})", str(proj.project_file))
            self.backup_btn.setEnabled(True)
            self.kicad_open_btn.setEnabled(True)
        self._next_target = wf["next_target"]
        self.next_btn.setText(wf["next_label"])
        for p in self.ctx.settings.recent_projects:
            if proj is None or Path(p) != proj.project_file:
                self.project_combo.addItem(f"{Path(p).stem} — {Path(p).parent.name}", p)
        self.project_combo.setCurrentIndex(0)
        self.project_combo.blockSignals(False)

        inst = self.ctx.kicad
        if inst is not None:
            self.kicad_badge.set_status(f"KiCad {inst.version}", "success")
            self.kicad_badge.setToolTip(str(inst.cli_path))
        else:
            self.kicad_badge.set_status("KiCad Not Detected", "warning")
            self.kicad_badge.setToolTip("Open Settings to configure kicad-cli")

        self.theme_btn.setText("Light Mode" if self.ctx.settings.theme == "dark" else "Dark Mode")

    def _on_recent_selected(self, idx: int) -> None:
        path = self.project_combo.itemData(idx)
        if not path:
            return
        try:
            self.ctx.open_project(path)
        except Exception:  # noqa: BLE001
            self.refresh_state()

    def _open_in_kicad(self) -> None:
        if self.ctx.current_project is None:
            return
        try:
            cli_p = self.ctx.kicad.cli_path if self.ctx.kicad is not None else None
            launch_in_kicad(self.ctx.current_project.project_file, kicad_cli_path=cli_p)
            self.ctx.status_message.emit(f"Launched KiCad for {self.ctx.current_project.name}")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Could Not Open KiCad", str(exc))

    def _quick_backup(self) -> None:
        if self.ctx.current_project is not None:
            self.ctx.backup_current_project("quick")

    def _toggle_theme(self) -> None:
        nxt = "light" if self.ctx.settings.theme == "dark" else "dark"
        self.ctx.set_theme(nxt)


class CommandPaletteDialog(QDialog):
    """Quick keyboard command palette (Ctrl+K) for modules, actions & recent projects."""

    def __init__(
        self,
        entries: list[tuple[str, str, Callable[[], None]]],
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Quick Command Palette")
        self.resize(520, 360)
        self._entries = entries
        self._callbacks: list[Callable[[], None]] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(8)

        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("Type a module, action, or recent project...")
        self.query_edit.textChanged.connect(self._populate)
        self.query_edit.returnPressed.connect(self._execute_current)
        lay.addWidget(self.query_edit)

        self.results_list = QListWidget()
        self.results_list.itemActivated.connect(lambda _item: self._execute_current())
        lay.addWidget(self.results_list, 1)

        self._populate("")
        self.query_edit.setFocus()

    def _populate(self, query: str) -> None:
        q = query.strip().lower()
        self.results_list.clear()
        self._callbacks.clear()
        for category, label, cb in self._entries:
            combined = f"{category} {label}".lower()
            if q and q not in combined:
                continue
            item = QListWidgetItem(f"[{category}]  {label}")
            self.results_list.addItem(item)
            self._callbacks.append(cb)
        if self.results_list.count() > 0:
            self.results_list.setCurrentRow(0)

    def _execute_current(self) -> None:
        row = self.results_list.currentRow()
        if 0 <= row < len(self._callbacks):
            cb = self._callbacks[row]
            self.accept()
            cb()


class CallableWorker(QThread):
    """Generic background QThread executing a zero-arg callable safely off the UI thread."""

    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[[], object], parent: QWidget | None = None):
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            self.finished_ok.emit(self._fn())
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
