"""Integration tests for KES v2.2 Universal ZIP Component Importer UI, Bulk, History & Portable Exporter."""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

from PySide6.QtCore import Qt

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from integrations.kicad_library_parser import parse_footprint_file, parse_symbol_library
from modules.component_manager.page import ComponentManagerPage
from modules.project_dependency_manager.models import DependencyState, ExportConfig, ExportMode, PortabilityStatus
from modules.project_dependency_manager.pipeline import analyze_project_dependencies, execute_export
from modules.universal_zip_importer.manifest_manager import load_zip_manifest
from modules.universal_zip_importer.ui.zip_import_dialog import UniversalZipImporterPage


def _sym_block(name: str, mfr: str = "Texas Instruments", mpn: str = "NE555P") -> str:
    return (
        f'\t(symbol "{name}" (in_bom yes) (on_board yes)\n'
        f'\t\t(property "Reference" "U" (at 0 2.54 0))\n'
        f'\t\t(property "Value" "{name}" (at 0 -2.54 0))\n'
        f'\t\t(property "Footprint" "OrigLib:ORIG_FP" (at 0 0 0))\n'
        f'\t\t(property "Manufacturer" "{mfr}" (at 0 0 0))\n'
        f'\t\t(property "MPN" "{mpn}" (at 0 0 0))\n'
        f'\t\t(symbol "{name}_1_1"\n'
        f'\t\t\t(pin passive line (at -5.08 0 0) (length 2.54) (name "IN" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))\n'
        f'\t\t\t(pin passive line (at 5.08 0 180) (length 2.54) (name "OUT" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))\n'
        f'\t\t)\n'
        f'\t)\n'
    )


def _fp_text(name: str) -> str:
    return (
        f'(footprint "{name}"\n'
        f'\t(layer "F.Cu")\n'
        f'\t(pad "1" smd rect (at -1.0 0) (size 0.8 0.8) (layers "F.Cu" "F.Mask"))\n'
        f'\t(pad "2" smd rect (at 1.0 0) (size 0.8 0.8) (layers "F.Cu" "F.Mask"))\n'
        f'\t(model "OLD_PATH/orig_model.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))\n'
        f')\n'
    )


def _wrl_mesh_text() -> str:
    return (
        "#VRML V2.0 utf8\n"
        "Shape { appearance Appearance { material Material { diffuseColor 0.2 0.2 0.2 } }\n"
        "  geometry IndexedFaceSet { "
        "coord Coordinate { point [ 0 0 0, 4 0 0, 4 3 0, 0 3 0, 0 0 1.2, 4 0 1.2, 4 3 1.2, 0 3 1.2 ] } "
        "coordIndex [ 0 1 2 3 -1 4 5 6 7 -1 ] } }\n"
    )


def _step_text() -> str:
    return "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1=CARTESIAN_POINT('',(0.0,0.0,0.0));\n#2=CARTESIAN_POINT('',(4.0,3.0,1.2));\nENDSEC;\nEND-ISO-10303-21;\n"


def _make_multi_asset_zip(zip_path: Path) -> Path:
    with zipfile.ZipFile(zip_path, "w") as zf:
        sym_lib = (
            '(kicad_symbol_lib (version 20231120) (generator "kes_test")\n'
            + _sym_block("PART_ALPHA", mfr="AcmeSemi", mpn="ACM-100")
            + _sym_block("PART_BETA", mfr="AcmeSemi", mpn="ACM-200")
            + ")\n"
        )
        zf.writestr("KiCad/VendorLib.kicad_sym", sym_lib)
        zf.writestr("KiCad/VendorPkg.pretty/FP_ONE.kicad_mod", _fp_text("FP_ONE"))
        zf.writestr("KiCad/VendorPkg.pretty/FP_TWO.kicad_mod", _fp_text("FP_TWO"))
        zf.writestr("3D/model_a.wrl", _wrl_mesh_text())
        zf.writestr("3D/model_b.step", _step_text())
        zf.writestr("Docs/datasheet.pdf", b"%PDF-1.4\n%KES test datasheet\n%%EOF\n")
    return zip_path


def _make_single_zip(zip_path: Path, sym_name: str, fp_name: str) -> Path:
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(
            f"{sym_name}.kicad_sym",
            '(kicad_symbol_lib (version 20231120) (generator "kes_test")\n' + _sym_block(sym_name, mfr="TI", mpn=sym_name) + ")\n",
        )
        zf.writestr(f"{fp_name}.kicad_mod", _fp_text(fp_name))
        zf.writestr(f"{sym_name}.step", _step_text())
    return zip_path


def _make_eagle_zip(zip_path: Path) -> Path:
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("vendor.lbr", '<?xml version="1.0"?><eagle version="9.6"><drawing><library/></drawing></eagle>')
    return zip_path


def _make_legacy_lib_zip(zip_path: Path) -> Path:
    legacy = (
        "EESchema-LIBRARY Version 2.4\n"
        "#encoding utf-8\n"
        "DEF LEG_ZIP_PART U 0 40 Y Y 1 F N\n"
        'F0 "U" 0 50 50 H V C CNN\n'
        'F1 "LEG_ZIP_PART" 0 -50 50 H V C CNN\n'
        "DRAW\n"
        "X IN 1 -100 0 100 R 50 50 1 1 P\n"
        "X OUT 2 100 0 100 L 50 50 1 1 P\n"
        "ENDDRAW\n"
        "ENDDEF\n"
    )
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("legacy/LEGACY_TEST.lib", legacy)
    return zip_path


def test_universal_zip_importer_ui_full_workflow_bulk_history_and_exporter(
    qtbot, tmp_path: Path, fixtures_dir: Path, monkeypatch
):
    from PySide6.QtWidgets import QMessageBox

    modal_errors: list[str] = []
    monkeypatch.setattr(QMessageBox, "critical", lambda _p, t, m, *a, **kw: modal_errors.append(f"CRITICAL {t}: {m}"))
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, t, m, *a, **kw: modal_errors.append(f"WARNING {t}: {m}"))

    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)
    pro_file = proj_dir / "simple_project.kicad_pro"

    ctx = ApplicationContext()
    ctx.refresh_kicad()
    ctx.open_project(pro_file)

    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    try:
        # 1. Verify ComponentManagerPage "Import from ZIP..." button navigates to ZIP Importer
        from PySide6.QtWidgets import QPushButton

        win.open_module("Components")
        comp_page = win._pages_by_name["Components"]
        assert isinstance(comp_page, ComponentManagerPage)
        assert any(b.text() == "Import from ZIP..." for b in comp_page.findChildren(QPushButton))
        win.open_module("ZIP Importer")

        page = win._pages_by_name["ZIP Importer"]
        assert isinstance(page, UniversalZipImporterPage)
        assert page.dest_view.project_radio.isChecked() is True
        assert Path(page.dest_view.project_edit.text()) == proj_dir

        # 2. Analyze multi-asset ZIP via UI worker
        multi_zip = _make_multi_asset_zip(tmp_path / "multi_vendor_pkg.zip")
        page.start_analysis(multi_zip)
        qtbot.waitUntil(lambda: page._active_worker is None, timeout=15000)

        assert page.file_view.table.rowCount() >= 6
        assert page.compat_view.badge_lbl.text() == "Fully Compatible"
        assert page.stack.currentIndex() == 1
        assert page.preview_view.sym_combo.count() == 3  # (None) + 2 symbols
        assert page.preview_view.fp_combo.count() == 3   # (None) + 2 footprints
        assert page.preview_view.mdl_list.count() == 2

        # Select 2nd symbol & 2nd footprint & check both 3D models
        page.preview_view.sym_combo.setCurrentIndex(2)
        page.preview_view.fp_combo.setCurrentIndex(2)
        for i in range(page.preview_view.mdl_list.count()):
            page.preview_view.mdl_list.item(i).setCheckState(Qt.CheckState.Checked)

        # Verify Back / Next navigation
        page.go_to_stage(0)
        assert page.stack.currentIndex() == 0
        page.next_btn.click()
        assert page.stack.currentIndex() == 1
        page.next_btn.click()
        assert page.stack.currentIndex() == 2

        # Naming template + custom override
        page.naming_view.template_edit.setText("{mfr}_{orig}")
        page.naming_view.apply_tpl_btn.click()
        assert page.naming_view.sym_name_edit.text().startswith("AcmeSemi_")
        page.naming_view.sym_lib_edit.setText("KES_ZipLib")
        page.naming_view.sym_name_edit.setText("ACM200_CUSTOM")
        page.naming_view.fp_lib_edit.setText("KES_ZipPkg")
        page.naming_view.fp_name_edit.setText("FP_TWO_CUSTOM")
        page.naming_view.mdl_name_edit.setText("ACM200_3D")

        # Validate & Install into project KES_Libraries
        rep = page.run_validation()
        assert rep is not None and rep.can_import is True
        assert page.import_btn.isEnabled() is True

        page.start_install()
        qtbot.waitUntil(lambda: page._active_worker is None, timeout=15000)
        assert not modal_errors
        assert page.stack.currentIndex() == 4

        sym_lib_file = proj_dir / "KES_Libraries" / "Symbols" / "KES_ZipLib.kicad_sym"
        fp_file = proj_dir / "KES_Libraries" / "Footprints" / "KES_ZipPkg.pretty" / "FP_TWO_CUSTOM.kicad_mod"
        assert sym_lib_file.is_file()
        assert fp_file.is_file()
        assert (proj_dir / "KES_Libraries" / "3D_Models" / "ACM200_3D.wrl").is_file()
        assert (proj_dir / "KES_Libraries" / "3D_Models" / "ACM200_3D.step").is_file()
        assert (proj_dir / "KES_Libraries" / "Datasheets" / "datasheet.pdf").is_file()
        assert [
            s.footprint for s in parse_symbol_library(sym_lib_file) if s.name == "ACM200_CUSTOM"
        ] == ["KES_ZipPkg:FP_TWO_CUSTOM"]
        fp_parsed = parse_footprint_file(fp_file)
        assert any("ACM200_3D.wrl" in m for m in fp_parsed.models)
        assert any("ACM200_3D.step" in m for m in fp_parsed.models)

        # Manifest JSON check
        manifests = list((proj_dir / "KES_Libraries" / "Manifests").glob("*.json"))
        assert len(manifests) == 1
        mdata = load_zip_manifest(manifests[0])
        assert mdata["source"]["filename"] == "multi_vendor_pkg.zip"
        assert mdata["original_names"]["symbol"] == "PART_BETA"
        assert mdata["custom_names"]["symbol"] == "ACM200_CUSTOM"

        # Import Another Component from This ZIP (first symbol + first footprint into SAME library)
        page.summary_view.import_another_btn.click()
        assert page.stack.currentIndex() == 1
        page.preview_view.sym_combo.setCurrentIndex(1)
        page.preview_view.fp_combo.setCurrentIndex(1)
        page.naming_view.sym_lib_edit.setText("KES_ZipLib")
        page.naming_view.fp_lib_edit.setText("KES_ZipPkg")
        rep2 = page.run_validation()
        assert rep2 is not None and rep2.can_import is True
        page.start_install()
        qtbot.waitUntil(lambda: page._active_worker is None, timeout=15000)
        assert not modal_errors
        assert page.stack.currentIndex() == 4

        sym_names = {s.name for s in parse_symbol_library(sym_lib_file)}
        assert {"ACM200_CUSTOM", "PART_ALPHA"} <= sym_names

        # 3. Unsupported ZIP -> disabled Validate/Import
        eagle_zip = _make_eagle_zip(tmp_path / "eagle_only.zip")
        page.start_analysis(eagle_zip)
        qtbot.waitUntil(lambda: page._active_worker is None, timeout=15000)
        assert page.compat_view.badge_lbl.text() == "Unsupported"
        assert page.validate_btn.isEnabled() is False
        assert page.import_btn.isEnabled() is False

        # 4. Convertible legacy .lib ZIP -> test upgrade if kicad-cli available
        legacy_zip = _make_legacy_lib_zip(tmp_path / "legacy_only.zip")
        page.start_analysis(legacy_zip)
        qtbot.waitUntil(lambda: page._active_worker is None, timeout=15000)
        if page._safe_cli() is not None:
            assert page.compat_view.badge_lbl.text() == "Convertible"
            assert page.compat_view.convert_btn.isVisibleTo(page.compat_view)
            page.start_conversion()
            qtbot.waitUntil(lambda: page._active_worker is None, timeout=15000)
            assert page.compat_view.badge_lbl.text() == "Partially Compatible"

        # 5. Bulk ZIP Import tab + Import History tab
        bulk_z1 = _make_single_zip(tmp_path / "bulk_a.zip", "BULK_U1", "BULK_FP1")
        bulk_z2 = _make_single_zip(tmp_path / "bulk_b.zip", "BULK_U2", "BULK_FP2")
        page.tabs.setCurrentIndex(1)
        page.bulk_list.clear()
        page.bulk_list.addItem(str(bulk_z1))
        page.bulk_list.addItem(str(bulk_z2))
        page.bulk_list.addItem(str(eagle_zip))
        page.start_bulk_import()
        qtbot.waitUntil(lambda: page._active_worker is None, timeout=20000)

        assert page.bulk_table.rowCount() == 3
        statuses = [page.bulk_table.item(r, 1).text() for r in range(3)]
        assert statuses == ["Imported", "Imported", "Failed"]

        page.tabs.setCurrentIndex(2)
        page.refresh_history()
        assert page.history_table.rowCount() >= 4

        # 6. Component Manager search & Portable Exporter round-trip
        win.open_module("Components")
        comp_page.search_edit.setText("ACM200_CUSTOM")
        comp_page.refresh_results()
        assert comp_page.results_table.rowCount() >= 1

        (proj_dir / "simple_project.kicad_sch").write_text(
            """(kicad_sch
\t(version 20231120)
\t(generator "eeschema")
\t(uuid "7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01")
\t(lib_symbols)
\t(symbol
\t\t(lib_id "KES_ZipLib:ACM200_CUSTOM")
\t\t(at 100 100 0) (unit 1) (in_bom yes) (on_board yes)
\t\t(uuid "22222222-2222-4222-8222-222222222222")
\t\t(property "Reference" "U1" (at 0 0 0))
\t\t(property "Value" "ACM-200" (at 0 0 0))
\t\t(property "Footprint" "KES_ZipPkg:FP_TWO_CUSTOM" (at 0 0 0))
\t)
\t(symbol
\t\t(lib_id "KES_ZipLib:PART_ALPHA")
\t\t(at 140 100 0) (unit 1) (in_bom yes) (on_board yes)
\t\t(uuid "33333333-3333-4333-8333-333333333333")
\t\t(property "Reference" "U2" (at 0 0 0))
\t\t(property "Value" "ACM-100" (at 0 0 0))
\t\t(property "Footprint" "KES_ZipPkg:FP_ONE" (at 0 0 0))
\t)
)
""",
            encoding="utf-8",
        )
        sess = analyze_project_dependencies(pro_file, cli=page._safe_cli(), enable_global_kicad=False)
        try:
            by_id = {d.identifier: d for d in sess.bundle.dependencies}
            assert by_id["KES_ZipLib:ACM200_CUSTOM"].state == DependencyState.RESOLVED
            assert by_id["KES_ZipPkg:FP_TWO_CUSTOM"].state == DependencyState.RESOLVED
            assert by_id["KES_ZipLib:PART_ALPHA"].state == DependencyState.RESOLVED
            assert by_id["KES_ZipPkg:FP_ONE"].state == DependencyState.RESOLVED
            out = execute_export(
                sess,
                ExportConfig(mode=ExportMode.COMPLETE_PORTABLE, destination_dir=tmp_path / "Portable_Zip_Out", create_zip=False),
                cli=page._safe_cli(),
            )
            assert out.status in (PortabilityStatus.PORTABLE, PortabilityStatus.PORTABLE_WITH_WARNINGS)
            exported_syms = parse_symbol_library(out.export_dir / "Libraries" / "Symbols" / "KES_ZipLib.kicad_sym")
            assert any(s.name == "ACM200_CUSTOM" for s in exported_syms)
            exported_fp = parse_footprint_file(
                out.export_dir / "Libraries" / "Footprints" / "KES_ZipPkg.pretty" / "FP_TWO_CUSTOM.kicad_mod"
            )
            assert any("ACM200_3D.step" in m for m in exported_fp.models)
        finally:
            sess.cleanup()
    finally:
        page.close()
        ctx.shutdown()
    assert not modal_errors
