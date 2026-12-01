"""KES v2.0 integration suite: all 15 Test Project Matrix scenarios (§16) + 6-tab PySide6 UI workflow."""

from __future__ import annotations

import shutil

import pytest

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from core.exceptions import KESError, KiCadNotFoundError
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_version import detect_kicad
from modules.project_dependency_manager.issue_engine.issue_resolver import (
    approve_dependency_file,
)
from modules.project_dependency_manager.models import (
    DependencyState,
    ExportConfig,
    ExportMode,
    IssueCategory,
    IssueSeverity,
    PortabilityStatus,
)
from modules.project_dependency_manager.pipeline import (
    analyze_project_dependencies,
    execute_export,
)
from modules.project_dependency_manager.ui.page import PortableExporterPage
from tests.unit.test_component_manager import SAMPLE_MOD, SAMPLE_SYM


def _base_proj(tmp_path, fixtures_dir, name="p"):
    d = tmp_path / name
    shutil.copytree(fixtures_dir / "simple_project", d)
    return d


# 1. Standard KiCad libraries only
@pytest.mark.kicad
def test_matrix_01_standard_kicad_libraries_only(tmp_path, fixtures_dir):
    try:
        inst = detect_kicad()
    except KiCadNotFoundError:
        pytest.skip("KiCad not installed")
    cli = KiCadCLI(inst.cli_path)
    p = _base_proj(tmp_path, fixtures_dir, "m01")
    (p / "simple_project.kicad_sch").write_text(
        '(kicad_sch (version 20231120) (uuid "7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01") (lib_symbols) '
        '(symbol (lib_id "Device:R") (at 101.6 101.6 0) (unit 1) (in_bom yes) (on_board yes) '
        '(uuid "11111111-1111-4111-8111-111111111111") '
        '(property "Reference" "R1" (at 0 0 0)) (property "Value" "10k" (at 0 0 0)) '
        '(property "Footprint" "Resistor_SMD:R_0603_1608Metric" (at 0 0 0)) '
        '(property "Datasheet" "https://example.com/r.pdf" (at 0 0 0))))\n',
        encoding="utf-8",
    )
    sess = analyze_project_dependencies(p / "simple_project.kicad_pro", cli=cli)
    by_id = {d.identifier: d for d in sess.bundle.dependencies}
    assert by_id["Device:R"].state == DependencyState.RESOLVED
    assert by_id["Device:R"].source_type == "kicad_std"
    assert by_id["Resistor_SMD:R_0603_1608Metric"].state == DependencyState.RESOLVED
    out = execute_export(sess, ExportConfig(destination_dir=tmp_path / "m01_out", create_zip=False), cli=cli)
    assert (out.export_dir / "Libraries/Symbols/Device.kicad_sym").is_file()
    assert (out.export_dir / "Libraries/Footprints/Resistor_SMD.pretty/R_0603_1608Metric.kicad_mod").is_file()


# 2 & 3 & 4. Custom symbols + Custom footprints + External absolute 3D model paths
def test_matrix_02_03_04_custom_sym_fp_and_external_abs_3d(tmp_path, fixtures_dir):
    p = _base_proj(tmp_path, fixtures_dir, "m02")
    ext = tmp_path / "ext02"
    (ext / "TestLib.pretty").mkdir(parents=True)
    (ext / "TestLib.kicad_sym").write_text(SAMPLE_SYM, encoding="utf-8")
    step = ext / "ESP32.step"
    step.write_text("ISO-10303-21;", encoding="utf-8")
    (ext / "TestLib.pretty/ESP32-S3-MINI-1.kicad_mod").write_text(
        SAMPLE_MOD.replace("${KIPRJMOD}/ESP32-S3-MINI-1.step", step.as_posix()), encoding="utf-8"
    )
    (p / "simple_project.kicad_sch").write_text(
        '(kicad_sch (version 20231120) (uuid "7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01") (lib_symbols) '
        '(symbol (lib_id "TestLib:ESP32-S3-MINI-1") (at 100 100 0) (unit 1) (in_bom yes) (on_board yes) '
        '(uuid "11111111-1111-4111-8111-111111111111") '
        '(property "Reference" "U1" (at 0 0 0)) (property "Value" "ESP32" (at 0 0 0)) '
        '(property "Footprint" "TestLib:ESP32-S3-MINI-1" (at 0 0 0))))\n',
        encoding="utf-8",
    )
    sess = analyze_project_dependencies(
        p / "simple_project.kicad_pro", custom_library_dirs=[ext], enable_global_kicad=False
    )
    out = execute_export(sess, ExportConfig(destination_dir=tmp_path / "m02_out", create_zip=False))
    mod_txt = (out.export_dir / "Libraries/Footprints/TestLib.pretty/ESP32-S3-MINI-1.kicad_mod").read_text(encoding="utf-8")
    assert "${KIPRJMOD}/Libraries/3D_Models/ESP32.step" in mod_txt


# 5 & 6. Missing footprint libraries + Missing 3D models
def test_matrix_05_06_missing_footprint_and_missing_3d_model(tmp_path, fixtures_dir):
    p = _base_proj(tmp_path, fixtures_dir, "m05")
    (p / "simple_project.kicad_sch").write_text(
        '(kicad_sch (version 20231120) (uuid "7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01") '
        '(lib_symbols (symbol "L:S" (property "Reference" "U" (at 0 0 0)))) '
        '(symbol (lib_id "L:S") (at 100 100 0) (unit 1) (in_bom yes) (on_board yes) '
        '(uuid "11111111-1111-4111-8111-111111111111") '
        '(property "Reference" "U1" (at 0 0 0)) (property "Footprint" "GoneFP:QFN" (at 0 0 0))))\n',
        encoding="utf-8",
    )
    pcb = p / "simple_project.kicad_pcb"
    pcb.write_text(
        pcb.read_text(encoding="utf-8").rstrip()[:-1]
        + '\n\t(footprint "Emb:FP" (layer "F.Cu") (at 110 110) (property "Reference" "U9" (at 0 0 0) (layer "F.SilkS")) '
        '(model "C:/Nowhere/missing.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0))))\n)\n',
        encoding="utf-8",
    )
    sess = analyze_project_dependencies(p / "simple_project.kicad_pro", enable_global_kicad=False)
    cats = {i.category for i in sess.bundle.issues if i.blocks_export}
    assert IssueCategory.FOOTPRINTS in cats
    assert IssueCategory.MODELS_3D in cats
    with pytest.raises(KESError):
        execute_export(sess, ExportConfig(destination_dir=tmp_path / "blocked", allow_partial_export=False))


# 7 & 8 & 9. Embedded symbols + Embedded PCB footprint data + Hierarchical sheets
def test_matrix_07_08_09_embedded_sym_fp_and_hierarchical_sheets(tmp_path, fixtures_dir):
    p = _base_proj(tmp_path, fixtures_dir, "m07")
    (p / "child.kicad_sch").write_text(
        '(kicad_sch (version 20231120) (uuid "aaaaaaaa-1111-4111-8111-111111111111") '
        '(lib_symbols (symbol "EmbLib:Chip" (property "Reference" "U" (at 0 0 0)))) '
        '(symbol (lib_id "EmbLib:Chip") (at 100 100 0) (unit 1) (in_bom yes) (on_board yes) '
        '(uuid "bbbbbbbb-1111-4111-8111-111111111111") '
        '(property "Reference" "U1" (at 0 0 0)) (property "Footprint" "EmbFP:SOT23" (at 0 0 0))))\n',
        encoding="utf-8",
    )
    (p / "simple_project.kicad_sch").write_text(
        '(kicad_sch (version 20231120) (uuid "7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01") (lib_symbols) '
        '(sheet (at 50 50) (size 20 20) (uuid "cccccccc-1111-4111-8111-111111111111") '
        '(property "Sheetname" "Child" (at 50 49 0)) (property "Sheetfile" "child.kicad_sch" (at 50 71 0))))\n',
        encoding="utf-8",
    )
    pcb = p / "simple_project.kicad_pcb"
    pcb.write_text(
        pcb.read_text(encoding="utf-8").rstrip()[:-1]
        + '\n\t(footprint "EmbFP:SOT23" (layer "F.Cu") (at 115 115) (property "Reference" "U1" (at 0 0 0) (layer "F.SilkS")) '
        '(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu")))\n)\n',
        encoding="utf-8",
    )
    sess = analyze_project_dependencies(p / "simple_project.kicad_pro", enable_global_kicad=False)
    out = execute_export(sess, ExportConfig(destination_dir=tmp_path / "m07_out", create_zip=False))
    assert (out.export_dir / "child.kicad_sch").is_file()
    assert (out.export_dir / "Libraries/Symbols/EmbLib.kicad_sym").is_file()
    assert (out.export_dir / "Libraries/Footprints/EmbFP.pretty/SOT23.kicad_mod").is_file()


# 10, 11, 12, 13, 14, 15: Duplicate nicknames, Used/Unused libs, Broken env vars, Multiple candidate footprints, Missing datasheets, Mixed KiCad versions
def test_matrix_10_to_15_conflicts_candidates_env_datasheets_and_versions(tmp_path, fixtures_dir):
    p = _base_proj(tmp_path, fixtures_dir, "m10")
    d1, d2 = tmp_path / "d1", tmp_path / "d2"
    (d1 / "AltA.pretty").mkdir(parents=True)
    (d2 / "AltB.pretty").mkdir(parents=True)
    (d1 / "DupNick.kicad_sym").write_text(SAMPLE_SYM, encoding="utf-8")
    (d2 / "DupNick.kicad_sym").write_text(SAMPLE_SYM, encoding="utf-8")
    # Two candidate footprints for `UnknownLib:ESP32-S3-MINI-1`
    (d1 / "AltA.pretty/ESP32-S3-MINI-1.kicad_mod").write_text(SAMPLE_MOD, encoding="utf-8")
    (d2 / "AltB.pretty/ESP32-S3-MINI-1.kicad_mod").write_text(SAMPLE_MOD, encoding="utf-8")

    # Schematic saved with older generator_version "7.0", missing local datasheet & broken env var on 3D model
    (p / "simple_project.kicad_sch").write_text(
        '(kicad_sch (version 20211123) (generator "eeschema") (generator_version "7.0") '
        '(uuid "7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01") (lib_symbols) '
        '(symbol (lib_id "DupNick:ESP32-S3-MINI-1") (at 100 100 0) (unit 1) (in_bom yes) (on_board yes) '
        '(uuid "11111111-1111-4111-8111-111111111111") '
        '(property "Reference" "U1" (at 0 0 0)) '
        '(property "Footprint" "UnknownLib:ESP32-S3-MINI-1" (at 0 0 0)) '
        '(property "Datasheet" "C:/MissingDocs/absent.pdf" (at 0 0 0))))\n',
        encoding="utf-8",
    )
    pcb = p / "simple_project.kicad_pcb"
    pcb.write_text(
        pcb.read_text(encoding="utf-8").rstrip()[:-1]
        + '\n\t(footprint "Local:P" (layer "F.Cu") (at 115 115) (property "Reference" "J1" (at 0 0 0) (layer "F.SilkS")) '
        '(model "${UNDEFINED_3D_ROOT}/conn.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0))))\n)\n',
        encoding="utf-8",
    )

    sess = analyze_project_dependencies(
        p / "simple_project.kicad_pro", custom_library_dirs=[d1, d2], enable_global_kicad=False
    )
    cats = {i.category for i in sess.bundle.issues}
    assert IssueCategory.DUPLICATES in cats  # #10
    assert IssueCategory.EXPORT_PORTABILITY in cats  # #11 unused item in DupNick
    assert IssueCategory.EXTERNAL_PATHS in cats  # #12 broken ${UNDEFINED_3D_ROOT}
    assert IssueCategory.FOOTPRINTS in cats  # #13 multiple candidate footprints
    assert IssueCategory.DATASHEETS in cats  # #14 missing datasheet
    assert IssueCategory.KICAD_VERSION in cats  # #15 mixed versions ("7.0" sch vs "8.0" pcb)

    # Approve one of the 2 candidate footprints via issue resolver!
    fp_issue = next(i for i in sess.bundle.issues if i.dependency_key == "footprint:UnknownLib:ESP32-S3-MINI-1")
    approve_dependency_file(sess.bundle, fp_issue.issue_id, d1 / "AltA.pretty/ESP32-S3-MINI-1.kicad_mod")
    assert fp_issue.severity == IssueSeverity.RESOLVED


def test_portable_exporter_6_step_ui_end_to_end(qtbot, tmp_path, fixtures_dir):
    p = _base_proj(tmp_path, fixtures_dir, "ui_proj")
    ctx = ApplicationContext()
    win = KESMainWindow(ctx)
    qtbot.addWidget(win)

    win.open_module("Portable Exporter")
    page = win._pages_by_name["Portable Exporter"]
    assert isinstance(page, PortableExporterPage)

    page.run_analysis(p / "simple_project.kicad_pro")
    assert page.session is not None
    assert page.overview_sub.inv_table.rowCount() >= 3

    out_dir = tmp_path / "ui_exported_portable"
    page.export_sub.dest_edit.setText(str(out_dir))
    page.export_sub.run_export()
    assert (out_dir / "simple_project.kicad_pro").is_file()
    assert out_dir.with_suffix(".zip").is_file()
    assert page.export_sub._last_outcome is not None
    assert page.export_sub._last_outcome.status in (
        PortabilityStatus.PORTABLE,
        PortabilityStatus.PORTABLE_WITH_WARNINGS,
    )
    ctx.shutdown()
