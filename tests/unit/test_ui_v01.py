"""Qt tests covering the KES v0.1 completion criteria."""

import shutil
from pathlib import Path

from sqlalchemy import select

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from database.models import Project, ValidationReport


def test_navigation_all_pages(qtbot):
    ctx = ApplicationContext()
    win = KESMainWindow(ctx)
    qtbot.addWidget(win)

    assert len(win.module_names) == 16
    for name in win.module_names:
        win.open_module(name)
        assert win.pages.currentWidget() is win._pages_by_name[name]
        assert win._buttons_by_name[name].isChecked()


def test_sidebar_filter(qtbot):
    ctx = ApplicationContext()
    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    win.nav_filter.setText("bom")
    assert not win._buttons_by_name["BOM Manager"].isHidden()
    assert win._buttons_by_name["Dashboard"].isHidden()


def test_theme_switching_persists(qtbot):
    ctx = ApplicationContext()
    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    ctx.set_theme("light")
    assert "#f5f7fa" in win.styleSheet()
    assert ctx.settings_mgr.load().theme == "light"


def test_v01_completion_workflow(qtbot, tmp_path, fixtures_dir):
    """Spec §21: Launch KES, detect KiCad, open a test project, back it up, navigate all modules."""
    dest = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", dest)
    pro_file = dest / "simple_project.kicad_pro"
    before = {p.name: p.read_bytes() for p in dest.iterdir()}

    ctx = ApplicationContext()
    ctx.refresh_kicad()
    win = KESMainWindow(ctx)
    qtbot.addWidget(win)

    project = ctx.open_project(pro_file)
    assert project.name == "simple_project"
    assert "simple_project" in win.project_status.text()
    # Opening must never touch project files on disk
    assert {p.name: p.read_bytes() for p in dest.iterdir()} == before

    backup = ctx.backup_current_project("v01")
    assert Path(backup).exists()

    with ctx.db.session() as s:
        assert s.execute(select(Project)).scalar_one().name == "simple_project"
        assert s.execute(select(ValidationReport)).scalar_one().report_type == "backup"

    win.close()
    assert ctx.settings_mgr.load().window_geometry is not None
