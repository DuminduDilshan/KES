"""KES v1.0 integrated regression & release test."""

from __future__ import annotations

from pathlib import Path

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from application.ui_helpers import PlaceholderModulePage
from core.services.bom_service import BOMService
from core.services.circuit_block_service import BlockManifest, CircuitBlockService
from core.services.library_importer import commit_import, scan_source
from integrations.kicad_project import create_new_project, restore_backup
from modules.reports.page import ReportsPage
from tests.unit.test_circuit_blocks import _write_block_inputs
from tests.unit.test_component_manager import _make_bundle_zip


def test_all_13_modules_are_live_no_placeholders_remain(qtbot):
    ctx = ApplicationContext()
    win = KESMainWindow(ctx)
    qtbot.addWidget(win)

    assert len(win.module_names) == 16
    for name in win.module_names:
        widget = win._pages_by_name[name]
        assert not isinstance(widget, PlaceholderModulePage), f"{name} is still a placeholder!"
    ctx.shutdown()


def test_end_to_end_v10_workflow_and_backup_restore(qtbot, tmp_path):
    """Full lifecycle: create project -> import lib -> insert block -> BOM -> backup -> Reports -> restore."""
    ctx = ApplicationContext()

    # 1. Create a brand-new KiCad project safely
    created = create_new_project(tmp_path / "workspace", "SensorBoard_v1")
    proj = ctx.open_project(created.project_file)
    assert proj.is_valid

    # 2. Import component library bundle into the project
    bundle = _make_bundle_zip(tmp_path)
    prev = scan_source(bundle, db=ctx.db)
    imp = commit_import(prev, db=ctx.db, scope="project", project_dir=proj.directory)
    prev.cleanup()
    assert imp.imported_components == 2

    # 3. Create and insert a reusable circuit block as a hierarchical sheet
    sch, lib = _write_block_inputs(tmp_path)
    blk_svc = CircuitBlockService(ctx.db)
    block = blk_svc.create_block_package(
        BlockManifest(slug="PullBlock", name="Pullup Block"),
        source_schematic=sch,
        symbol_libs=[lib],
    )
    ins_rep = blk_svc.insert_into_project(block.id, proj)
    assert ins_rep.sheet_file.is_file()

    # 4. Generate BOM across root + inserted hierarchical sheet
    bom = BOMService(ctx.db).generate_bom(proj)
    assert len(bom.lines) == 1
    assert bom.lines[0].part_number == "RC0603FR-0710KL"

    # 5. Create manual backup, inspect Reports UI and restore backup into a clean directory
    bzip = ctx.backup_current_project("release_check")
    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    win.open_module("Reports")
    rep_page = win._pages_by_name["Reports"]
    assert isinstance(rep_page, ReportsPage)
    rep_page.refresh()
    assert rep_page.table.rowCount() >= 1

    restored_dir = tmp_path / "restored_copy"
    files = restore_backup(Path(bzip), restored_dir)
    assert (restored_dir / "SensorBoard_v1.kicad_pro").is_file()
    assert len(files) >= 4
    ctx.shutdown()
