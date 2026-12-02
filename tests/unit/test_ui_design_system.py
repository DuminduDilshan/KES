"""Unit tests for KES v2.3 UI design-system components & flow shell."""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtWidgets import QPushButton

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from application.ui_components import (
    AdvancedDrawer,
    CommandPaletteDialog,
    EmptyStateCard,
    SidebarSection,
    StatusBadge,
    WorkflowStepper,
)
from database.models import PortableExportRecord, Project, ValidationReport
from integrations import kicad_project as kp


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
        assert win.project_bar.kicad_open_btn.isEnabled() is True
        assert "Schematic ERC" in win.project_bar.next_btn.text()
        assert "simple_project" in win.project_bar.project_combo.currentText()

        # Verify smart Next-Step progression: ERC ok -> DRC ok -> Portable ZIP -> Manufacturing
        with ctx.db.session() as s:
            prec = s.query(Project).filter(Project.name == "simple_project").one()
            s.add(ValidationReport(project_id=prec.id, report_type="erc", status="ok", summary="0 err", report_path="r"))
        win.project_bar.refresh_state()
        assert "PCB DRC" in win.project_bar.next_btn.text()

        with ctx.db.session() as s:
            prec = s.query(Project).filter(Project.name == "simple_project").one()
            s.add(ValidationReport(project_id=prec.id, report_type="drc", status="ok", summary="0 err", report_path="r"))
        win.project_bar.refresh_state()
        assert "Portable" in win.project_bar.next_btn.text()

        with ctx.db.session() as s:
            s.add(
                PortableExportRecord(
                    project_name="simple_project",
                    export_mode="complete_portable",
                    portability_status="Portable",
                    export_dir="d",
                    zip_path=None,
                    manifest_path="m",
                )
            )
        win.project_bar.refresh_state()
        assert "Manufacturing" in win.project_bar.next_btn.text()

        win.project_bar.theme_btn.click()
        assert ctx.settings.theme == "light"
        assert "#f5f7fa" in win.styleSheet()
    finally:
        win.close()


def test_command_palette_and_launch_in_kicad(qtbot, tmp_path: Path, monkeypatch):
    triggered: list[str] = []
    dlg = CommandPaletteDialog(
        [
            ("Module", "Dashboard", lambda: triggered.append("dash")),
            ("Module", "Portable Exporter", lambda: triggered.append("port")),
            ("Action", "Quick Backup Active Project", lambda: triggered.append("bkp")),
        ]
    )
    qtbot.addWidget(dlg)
    dlg.query_edit.setText("port")
    assert dlg.results_list.count() == 1
    dlg._execute_current()
    assert triggered == ["port"]

    pro = tmp_path / "demo.kicad_pro"
    pro.write_text("{}", encoding="utf-8")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_cli = fake_bin / "kicad-cli.exe"
    fake_gui = fake_bin / "kicad.exe"
    fake_cli.write_bytes(b"")
    fake_gui.write_bytes(b"")
    spawned: list[list[str]] = []
    monkeypatch.setattr(kp.subprocess, "Popen", lambda cmd: spawned.append(cmd))
    cmd = kp.launch_in_kicad(pro, kicad_cli_path=fake_cli)
    assert cmd == [str(fake_gui), str(pro)]
    assert spawned == [cmd]


def test_callable_worker_signals(qtbot):
    from application.ui_components import CallableWorker

    res: list[object] = []
    errs: list[str] = []
    w1 = CallableWorker(lambda: {"ok": 42})
    w1.finished_ok.connect(res.append)
    w1.start()
    qtbot.waitUntil(lambda: bool(res), timeout=5000)
    assert res == [{"ok": 42}]

    w2 = CallableWorker(lambda: (_ for _ in ()).throw(RuntimeError("worker fail")))
    w2.failed.connect(errs.append)
    w2.start()
    qtbot.waitUntil(lambda: bool(errs), timeout=5000)
    assert errs == ["worker fail"]
