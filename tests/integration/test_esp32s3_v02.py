"""UI tests + real KiCad 10 ESP32-S3 completion test for KES v0.2."""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

import pytest

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from core.exceptions import KiCadNotFoundError
from core.services.component_service import ComponentFilter, ComponentService
from core.services.library_importer import commit_import, scan_source
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_version import detect_kicad
from integrations.sexpr import find_children, parse_sexpr, serialize_sexpr, text_of
from modules.component_manager.import_dialog import LibraryImportDialog
from modules.component_manager.page import ComponentManagerPage
from tests.unit.test_component_manager import _make_bundle_zip


def test_component_manager_ui_and_import_dialog(qtbot, tmp_path, fixtures_dir):
    proj_copy = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_copy)

    ctx = ApplicationContext()
    ctx.open_project(proj_copy / "simple_project.kicad_pro")
    win = KESMainWindow(ctx)
    qtbot.addWidget(win)

    win.open_module("Components")
    page = win._pages_by_name["Components"]
    assert isinstance(page, ComponentManagerPage)

    archive = _make_bundle_zip(tmp_path)
    dlg = LibraryImportDialog(ctx, page)
    qtbot.addWidget(dlg)
    dlg.load_source(archive)
    assert dlg.table.rowCount() == 2
    assert dlg.import_btn.isEnabled()
    dlg._do_import()
    assert dlg.result_info is not None and dlg.result_info.imported_components == 2

    page.refresh_facets()
    page.refresh_results()
    assert page.results_table.rowCount() == 2
    page.results_table.selectRow(0)
    assert "ESP32-S3-MINI-1" in page.params_text.toPlainText()


@pytest.mark.kicad
def test_esp32_s3_end_to_end_with_kicad(tmp_path, fixtures_dir):
    """Spec §8.10 & §21: Import an ESP32-S3 library ZIP, render previews and use its
    symbol and footprint in a real KiCad 10 test project validated by ERC & DRC."""
    try:
        inst = detect_kicad()
    except KiCadNotFoundError:
        pytest.skip("KiCad not installed")

    share = inst.bin_dir.parent / "share" / "kicad"
    rf_sym = share / "symbols" / "RF_Module.kicad_sym"
    esp_mod = share / "footprints" / "RF_Module.pretty" / "ESP32-S3-WROOM-1.kicad_mod"
    esp_step = share / "3dmodels" / "RF_Module.3dshapes" / "ESP32-S3-WROOM-1.step"
    if not (rf_sym.is_file() and esp_mod.is_file()):
        pytest.skip("Bundled KiCad ESP32-S3 library files not installed")

    # Build a self-contained ESP32-S3 library ZIP from the real KiCad 10 definitions
    tree = parse_sexpr(rf_sym.read_text(encoding="utf-8"))
    esp_sym_nodes = [
        s for s in find_children(tree, "symbol") if len(s) > 1 and text_of(s[1]) == "ESP32-S3-WROOM-1"
    ]
    assert len(esp_sym_nodes) == 1
    mini_lib = serialize_sexpr(
        ["kicad_symbol_lib", ["version", "20231120"], ["generator", "kes_test"], esp_sym_nodes[0]]
    )

    bundle_zip = tmp_path / "ESP32_S3_Lib.zip"
    with zipfile.ZipFile(bundle_zip, "w") as zf:
        zf.writestr("RF_Module.kicad_sym", mini_lib + "\n")
        zf.writestr("RF_Module.pretty/ESP32-S3-WROOM-1.kicad_mod", esp_mod.read_bytes())
        if esp_step.is_file():
            zf.writestr("3d/ESP32-S3-WROOM-1.step", esp_step.read_bytes())

    proj_dir = tmp_path / "esp_proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)

    ctx = ApplicationContext()
    ctx.kicad = inst
    ctx.open_project(proj_dir / "simple_project.kicad_pro")
    cli = KiCadCLI(inst.cli_path)

    preview = scan_source(bundle_zip, db=ctx.db)
    res = commit_import(preview, db=ctx.db, scope="project", project_dir=proj_dir, cli=cli)
    preview.cleanup()
    assert res.imported_components == 1

    svc = ComponentService(ctx.db)
    comp = svc.search(ComponentFilter(query="ESP32-S3-WROOM-1", exact=True))[0]
    assert comp.pin_count == 41
    assert comp.pad_count == 62
    detail = svc.get_detail(comp.id)
    sym_svg = svc.render_symbol_svg(detail, cli)
    fp_svg = svc.render_footprint_svg(detail, cli)
    assert sym_svg is not None and sym_svg.stat().st_size > 500
    assert fp_svg is not None and fp_svg.stat().st_size > 500

    # Place the imported symbol in the schematic & footprint in the PCB and verify with KiCad CLI
    lib_sym = parse_sexpr(mini_lib)
    embedded_sym = find_children(lib_sym, "symbol")[0]
    embedded_sym[1] = text_of(embedded_sym[1])  # normalize before prefixing
    from integrations.sexpr import Quoted

    embedded_sym[1] = Quoted("RF_Module:ESP32-S3-WROOM-1")

    sch_path = proj_dir / "simple_project.kicad_sch"
    sch_tree = parse_sexpr(sch_path.read_text(encoding="utf-8"))
    for child in sch_tree:
        if isinstance(child, list) and child and child[0] == "lib_symbols":
            child.append(embedded_sym)
            break
    sch_tree.append(
        [
            "symbol",
            ["lib_id", Quoted("RF_Module:ESP32-S3-WROOM-1")],
            ["at", "120", "100", "0"],
            ["unit", "1"],
            ["in_bom", "yes"],
            ["on_board", "yes"],
            ["uuid", Quoted("11111111-2222-4333-8444-555555555555")],
            ["property", Quoted("Reference"), Quoted("U1"), ["at", "120", "90", "0"]],
            ["property", Quoted("Value"), Quoted("ESP32-S3-WROOM-1"), ["at", "120", "95", "0"]],
            [
                "property",
                Quoted("Footprint"),
                Quoted("RF_Module:ESP32-S3-WROOM-1"),
                ["at", "120", "100", "0"],
            ],
            ["instances", ["project", Quoted("simple_project"), ["path", Quoted("/"), ["reference", Quoted("U1")], ["unit", "1"]]]],
        ]
    )
    sch_path.write_text(serialize_sexpr(sch_tree) + "\n", encoding="utf-8")

    pcb_path = proj_dir / "simple_project.kicad_pcb"
    pcb_tree = parse_sexpr(pcb_path.read_text(encoding="utf-8"))
    fp_tree = parse_sexpr(Path(comp.footprint_file).read_text(encoding="utf-8"))
    fp_tree[1] = Quoted("RF_Module:ESP32-S3-WROOM-1")
    fp_tree.insert(2, ["at", "125", "115"])
    pcb_tree.append(fp_tree)
    pcb_path.write_text(serialize_sexpr(pcb_tree) + "\n", encoding="utf-8")

    erc_out = tmp_path / "erc.json"
    drc_out = tmp_path / "drc.json"
    assert cli.run_erc(sch_path, erc_out).ok
    assert cli.run_drc(pcb_path, drc_out).ok
    erc_json = json.loads(erc_out.read_text(encoding="utf-8"))
    drc_json = json.loads(drc_out.read_text(encoding="utf-8"))
    assert "sheets" in erc_json
    assert "violations" in drc_json
    ctx.shutdown()
