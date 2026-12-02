"""Shared UI/UX design-system components for KES v2.3+."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext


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


class ProjectContextBar(QFrame):
    """Persistent top bar showing active project, KiCad status, quick backup, theme & next step."""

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
        self.project_combo.setMinimumWidth(240)
        self.project_combo.activated.connect(self._on_recent_selected)
        lay.addWidget(self.project_combo)

        self.open_btn = QPushButton("Open...")
        self.open_btn.clicked.connect(lambda: self.open_project_requested.emit())
        lay.addWidget(self.open_btn)

        self.backup_btn = QPushButton("Quick Backup")
        self.backup_btn.setEnabled(False)
        self.backup_btn.clicked.connect(self._quick_backup)
        lay.addWidget(self.backup_btn)

        lay.addStretch(1)

        self.next_btn = QPushButton("Next: Open Project →")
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
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        if proj is None:
            self.project_combo.addItem("(No project open)", "")
            self._next_target = "Projects"
            self.next_btn.setText("Next: Open / Create Project →")
            self.backup_btn.setEnabled(False)
        else:
            self.project_combo.addItem(f"{proj.name}  ({proj.directory.name})", str(proj.project_file))
            self._next_target = "Add Component"
            self.next_btn.setText("Next: Add Component →")
            self.backup_btn.setEnabled(True)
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

    def _quick_backup(self) -> None:
        if self.ctx.current_project is not None:
            self.ctx.backup_current_project("quick")

    def _toggle_theme(self) -> None:
        nxt = "light" if self.ctx.settings.theme == "dark" else "dark"
        self.ctx.set_theme(nxt)
