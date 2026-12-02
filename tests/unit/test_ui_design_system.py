"""Unit tests for KES v2.3 UI design-system components & flow shell."""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtWidgets import QPushButton

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from application.ui_components import (
    AdvancedDrawer,
    EmptyStateCard,
    SidebarSection,
    StatusBadge,
    WorkflowStepper,
)


def test_design_system_widgets_and_theme_toggling(qtbot):
    stepper = WorkflowStepper(["Select Source", "Preview & Name", "Install"])
    qtbot.addWidget(stepper)
    clicked: list[int] = []
    stepper.step_clicked.connect(clicked.append)

    stepper.set_current_step(1)
    assert stepper.current_step() == 1
    assert "✓ 1." in stepper._buttons[0].text()
    assert "2. Preview & Name" in stepper._buttons[1].text()
    stepper._buttons[2].click()
    assert clicked == [2]

    drawer = AdvancedDrawer("Advanced Naming", expanded=False)
    qtbot.addWidget(drawer)
    assert drawer.is_expanded() is False
    assert drawer._body.isHidden() is True
    drawer.toggle_btn.click()
    assert drawer.is_expanded() is True
    assert drawer._body.isHidden() is False

    badge = StatusBadge("OK", "success")
    qtbot.addWidget(badge)
    assert badge.variant == "success"
    badge.set_status("Failed", "error")
    assert badge.variant == "error"
    assert badge.text() == "Failed"

    empty = EmptyStateCard("No project", "Open one", "Open...")
    qtbot.addWidget(empty)
    fired: list[bool] = []
    empty.action_clicked.connect(lambda: fired.append(True))
    empty.action_btn.click()
    assert fired == [True]


def test_sidebar_sections_collapse_filter_and_project_bar(qtbot, tmp_path: Path, fixtures_dir: Path):
    sec = SidebarSection("Libraries", expanded=True)
    b1 = QPushButton("Components")
    b2 = QPushButton("LCSC Importer")
    sec.add_button("Components", b1)
    sec.add_button("LCSC Importer", b2)
    qtbot.addWidget(sec)

    sec.set_expanded(False, user_initiated=True)
    assert sec.is_expanded() is False

    # Matching filter auto-expands section and hides non-matching button
    assert sec.apply_filter("lcsc") is True
    assert sec.is_expanded() is True
    assert not b2.isHidden()
    assert b1.isHidden()

    # Clearing filter restores user's collapsed preference
    sec.apply_filter("")
    assert sec.is_expanded() is False

    # Full MainWindow ProjectContextBar integration
    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)
    ctx = ApplicationContext()
    ctx.refresh_kicad()
    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    try:
        assert win.project_bar.backup_btn.isEnabled() is False
        assert "Open" in win.project_bar.next_btn.text()

        ctx.open_project(proj_dir / "simple_project.kicad_pro")
        assert win.project_bar.backup_btn.isEnabled() is True
        assert "Add Component" in win.project_bar.next_btn.text()
        assert "simple_project" in win.project_bar.project_combo.currentText()

        win.project_bar.theme_btn.click()
        assert ctx.settings.theme == "light"
        assert "#f5f7fa" in win.styleSheet()
    finally:
        win.close()
