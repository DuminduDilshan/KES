"""Phase 5 integration tests: PySide6 LCSC Importer UI workflow, previews & Portable Exporter round-trip."""

from __future__ import annotations

import shutil
from pathlib import Path

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from integrations.kicad_library_parser import parse_footprint_file, parse_symbol_library
from modules.component_manager.page import ComponentManagerPage
from modules.lcsc_importer.asset_scanner import scan_staged_assets
from modules.lcsc_importer.manifest_manager import load_manifest
from modules.lcsc_importer.models import NamingPreset
from modules.lcsc_importer.ui.model_3d_preview import inspect_3d_model
from modules.lcsc_importer.ui.page import LCSCImporterPage
from modules.project_dependency_manager.models import DependencyState, ExportConfig, ExportMode, PortabilityStatus
from modules.project_dependency_manager.pipeline import analyze_project_dependencies, execute_export
from tests.unit.test_lcsc_backend import _write_sample_staged_files


def test_lcsc_importer_ui_workflow_and_portable_exporter_roundtrip(qtbot, tmp_path: Path, fixtures_dir: Path):
    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)
    pro_file = proj_dir / "simple_project.kicad_pro"

    ctx = ApplicationContext()
    ctx.refresh_kicad()
    ctx.open_project(pro_file)

    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    win.open_module("LCSC Importer")
    page = win._pages_by_name["LCSC Importer"]
    assert isinstance(page, LCSCImporterPage)
    assert page.scope_proj_radio.isChecked() is True

    # Stage a realistic C2040 component (Symbol + Footprint + STEP + WRL + fallback SVGs)
    stage_dir = tmp_path / "ui_stage"
    stage_dir.mkdir()
    _write_sample_staged_files(stage_dir, with_3d=True)
    # Add realistic multi-shape VRML mesh vertices for 3D shaded + wireframe test
    (stage_dir / "staged.3dshapes" / "SOIC-8_EP.wrl").write_text(
        "#VRML V2.0 utf8\n"
        "Shape { appearance Appearance { material Material { diffuseColor 0.2 0.2 0.2 } }\n"
        "  geometry IndexedFaceSet { "
        "coord Coordinate { point [ 0 0 0, 5 0 0, 5 4 0, 0 4 0, 0 0 1.5, 5 0 1.5, 5 4 1.5, 0 4 1.5 ] } "
        "coordIndex [ 0 1 2 3 -1 4 5 6 7 -1 0 1 5 4 -1 ] } }\n"
        "Shape { appearance Appearance { material Material { diffuseColor 0.85 0.85 0.85 } }\n"
        "  geometry IndexedFaceSet { "
        "coord Coordinate { point [ 0 -1 0, 5 -1 0, 5 0 0, 0 0 0 ] } "
        "coordIndex [ 0 1 2 3 -1 ] } }\n",
        encoding="utf-8",
    )
    (stage_dir / "staged_sym.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50"><rect width="40" height="40"/></svg>', encoding="utf-8")
    (stage_dir / "staged_fp.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50"><circle cx="25" cy="25" r="20"/></svg>', encoding="utf-8")

    # Verify multi-shape 3D inspection validates all shapes & combined bounding box
    info3d = inspect_3d_model(stage_dir / "staged.3dshapes" / "SOIC-8_EP.wrl")
    assert info3d.valid is True
    assert info3d.shape_count == 2
    assert info3d.bbox_mm == (5.0, 5.0, 1.5)
    assert len(info3d.triangles) >= 4
    assert len({tri[3] for tri in info3d.triangles}) == 2
    assert len(info3d.edges) >= 4

    # Validate / Import / Cancel buttons must sit in always-visible top bar (not inside scroll area)
    assert not page.workflow_scroll.isAncestorOf(page.validate_btn)
    assert not page.workflow_scroll.isAncestorOf(page.import_btn)
    assert not page.workflow_scroll.isAncestorOf(page.cancel_btn)

    assets = scan_staged_assets("C2040", stage_dir, backend_version="1.0.1", raw_logs="staged ok")
    page.load_staged_assets(assets)
    assert not page.mdl_preview.canvas.grab().isNull()
    assert page.validate_btn.isEnabled() is True
    assert page.import_btn.isEnabled() is False

    # Switch to LCSC ID preset then edit names independently (auto-switches preset to Custom)
    lcsc_idx = page.preset_combo.findText(NamingPreset.LCSC_ID.value)
    page.preset_combo.setCurrentIndex(lcsc_idx)
    assert page.sym_name_edit.text() == "C2040"

    page.lib_nick_edit.setText("KES_Components")
    page.fp_lib_nick_edit.setText("KES_Footprints")
    page.sym_name_edit.setText("TPS5430_UI")
    page.sym_name_edit.textEdited.emit("TPS5430_UI")
    page.fp_name_edit.setText("SOIC8_EP_UI")
    page.model_name_edit.setText("TPS5430_Pkg_UI")
    assert NamingPreset(page.preset_combo.currentData()) == NamingPreset.CUSTOM

    report = page.run_validation()
    assert report is not None and report.can_import is True
    assert page.import_btn.isEnabled() is True

    summary = page.run_import()
    assert summary is not None
    assert summary.symbol_identifier == "KES_Components:TPS5430_UI"
    assert summary.footprint_identifier == "KES_Footprints:SOIC8_EP_UI"
    assert summary.symbol_lib_path.is_file()
    assert summary.footprint_path.is_file()
    assert [p.name for p in summary.model_paths] == ["TPS5430_Pkg_UI.step", "TPS5430_Pkg_UI.wrl"]

    # Check manifest & Components page lookup
    manifest = load_manifest(summary.manifest_path)
    assert len(manifest) == 1
    assert manifest[0]["names"]["original_symbol_name"] == "TPS5430DDAR"
    assert manifest[0]["names"]["symbol_name"] == "TPS5430_UI"

    comp_page = win._pages_by_name["Components"]
    assert isinstance(comp_page, ComponentManagerPage)
    comp_page.search_edit.setText("C2040")
    comp_page.refresh_results()
    assert comp_page.results_table.rowCount() == 1

    # History tab displays the new LCSC import
    assert page.hist_table.rowCount() == 1
    assert page.hist_table.item(0, 1).text() == "C2040"

    # Place the imported symbol into the project schematic & verify Portable Exporter exports cleanly!
    (proj_dir / "simple_project.kicad_sch").write_text(
        """(kicad_sch
\t(version 20231120)
\t(generator "eeschema")
\t(uuid "7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01")
\t(lib_symbols)
\t(symbol
\t\t(lib_id "KES_Components:TPS5430_UI")
\t\t(at 100 100 0) (unit 1) (in_bom yes) (on_board yes)
\t\t(uuid "11111111-1111-4111-8111-111111111111")
\t\t(property "Reference" "U1" (at 0 0 0))
\t\t(property "Value" "TPS5430DDAR" (at 0 0 0))
\t\t(property "Footprint" "KES_Footprints:SOIC8_EP_UI" (at 0 0 0))
\t)
)
""",
        encoding="utf-8",
    )
    sess = analyze_project_dependencies(pro_file, cli=page._safe_cli(), enable_global_kicad=False)
    try:
        by_id = {d.identifier: d for d in sess.bundle.dependencies}
        assert by_id["KES_Components:TPS5430_UI"].state == DependencyState.RESOLVED
        assert by_id["KES_Footprints:SOIC8_EP_UI"].state == DependencyState.RESOLVED
        out = execute_export(
            sess,
            ExportConfig(mode=ExportMode.COMPLETE_PORTABLE, destination_dir=tmp_path / "Portable_Out", create_zip=False),
            cli=page._safe_cli(),
        )
        assert out.status in (PortabilityStatus.PORTABLE, PortabilityStatus.PORTABLE_WITH_WARNINGS)
        exported_syms = parse_symbol_library(out.export_dir / "Libraries" / "Symbols" / "KES_Components.kicad_sym")
        assert any(s.name == "TPS5430_UI" for s in exported_syms)
        exported_fp = parse_footprint_file(
            out.export_dir / "Libraries" / "Footprints" / "KES_Footprints.pretty" / "SOIC8_EP_UI.kicad_mod"
        )
        assert any("TPS5430_Pkg_UI.step" in m for m in exported_fp.models)
    finally:
        sess.cleanup()
        ctx.shutdown()
