"""Step 8 (v1.8) tests: isolated clean-machine portability, Not Tested honesty, tamper/leak detection & reports."""

from __future__ import annotations

import json
import shutil
import zipfile

import pytest

from core.exceptions import KiCadNotFoundError
from database.database import Database
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_version import detect_kicad
from modules.project_dependency_manager.models import (
    CheckState,
    ExportConfig,
    ExportMode,
    PortabilityStatus,
)
from modules.project_dependency_manager.pipeline import (
    analyze_project_dependencies,
    execute_export,
)
from modules.project_dependency_manager.validators.exported_project_validator import (
    _isolated_kicad_env,
)
from modules.project_dependency_manager.validators.integrity_validator import (
    validate_file_integrity,
    validate_portable_paths,
)
from tests.unit.test_component_manager import SAMPLE_MOD, SAMPLE_SYM


def _setup_external_custom_project(tmp_path, fixtures_dir):
    proj_dir = tmp_path / "dev_pc_project"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)

    ext_libs = tmp_path / "dev_pc_only_libs"
    (ext_libs / "TestLib.pretty").mkdir(parents=True)
    sym_file = ext_libs / "TestLib.kicad_sym"
    sym_file.write_text(SAMPLE_SYM, encoding="utf-8")
    mod_file = ext_libs / "TestLib.pretty" / "ESP32-S3-MINI-1.kicad_mod"
    step_file = ext_libs / "ESP32-S3-MINI-1.step"
    step_file.write_text("ISO-10303-21;HEADER;ENDSEC;DATA;ENDSEC;END-ISO-10303-21;\n", encoding="utf-8")
    mod_file.write_text(
        SAMPLE_MOD.replace("${KIPRJMOD}/ESP32-S3-MINI-1.step", step_file.as_posix()),
        encoding="utf-8",
    )

    from integrations.sexpr import Quoted, find_children, parse_sexpr, serialize_sexpr

    parsed_lib = parse_sexpr(SAMPLE_SYM)
    emb_sym = find_children(parsed_lib, "symbol")[0]
    emb_sym[1] = Quoted("TestLib:ESP32-S3-MINI-1")

    sch_path = proj_dir / "simple_project.kicad_sch"
    sch_tree = parse_sexpr(sch_path.read_text(encoding="utf-8"))
    for ch in sch_tree:
        if isinstance(ch, list) and ch and ch[0] == "lib_symbols":
            ch.append(emb_sym)
    sch_tree.append(
        [
            "symbol",
            ["lib_id", Quoted("TestLib:ESP32-S3-MINI-1")],
            ["at", "101.6", "101.6", "0"],
            ["unit", "1"],
            ["in_bom", "yes"],
            ["on_board", "yes"],
            ["uuid", Quoted("11111111-2222-4333-8444-555555555555")],
            ["property", Quoted("Reference"), Quoted("U1"), ["at", "101.6", "95", "0"]],
            ["property", Quoted("Value"), Quoted("ESP32-S3-MINI-1"), ["at", "101.6", "98", "0"]],
            ["property", Quoted("Footprint"), Quoted("TestLib:ESP32-S3-MINI-1"), ["at", "101.6", "101.6", "0"]],
            ["property", Quoted("Datasheet"), Quoted("https://espressif.com/ds.pdf"), ["at", "0", "0", "0"]],
            ["instances", ["project", Quoted("simple_project"), ["path", Quoted("/7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01"), ["reference", Quoted("U1")], ["unit", "1"]]]],
        ]
    )
    sch_path.write_text(serialize_sexpr(sch_tree) + "\n", encoding="utf-8")

    pcb_path = proj_dir / "simple_project.kicad_pcb"
    ptxt = pcb_path.read_text(encoding="utf-8").rstrip()
    pcb_path.write_text(
        ptxt[:-1]
        + f"""
\t(footprint "TestLib:ESP32-S3-MINI-1"
\t\t(layer "F.Cu")
\t\t(at 125 115)
\t\t(property "Reference" "U1" (at 0 0 0) (layer "F.SilkS"))
\t\t(property "Value" "ESP32-S3-MINI-1" (at 0 0 0) (layer "F.Fab"))
\t\t(pad "1" smd rect (at -5 0) (size 0.8 0.4) (layers "F.Cu" "F.Paste" "F.Mask"))
\t\t(pad "2" smd rect (at -5 1) (size 0.8 0.4) (layers "F.Cu" "F.Paste" "F.Mask"))
\t\t(pad "3" smd rect (at -5 2) (size 0.8 0.4) (layers "F.Cu" "F.Paste" "F.Mask"))
\t\t(model "{step_file.as_posix()}"
\t\t\t(offset (xyz 0 0 0))
\t\t\t(scale (xyz 1 1 1))
\t\t\t(rotate (xyz 0 0 0))
\t\t)
\t)
)
""",
        encoding="utf-8",
    )
    return proj_dir, ext_libs


@pytest.mark.kicad
def test_clean_computer_portability_after_deleting_original_libraries(tmp_path, fixtures_dir):
    try:
        inst = detect_kicad()
    except KiCadNotFoundError:
        pytest.skip("KiCad not installed")
    cli = KiCadCLI(inst.cli_path)

    proj_dir, ext_libs = _setup_external_custom_project(tmp_path, fixtures_dir)
    orig_snapshot = {p.name: p.read_bytes() for p in proj_dir.iterdir() if p.is_file()}

    db = Database()
    db.migrate()
    session = analyze_project_dependencies(
        proj_dir / "simple_project.kicad_pro",
        db=db,
        cli=cli,
        custom_library_dirs=[ext_libs],
        enable_global_kicad=False,
    )

    out_dir = tmp_path / "ESP32_Portable"
    outcome = execute_export(
        session,
        ExportConfig(mode=ExportMode.COMPLETE_PORTABLE, destination_dir=out_dir, create_zip=True),
        cli=cli,
        db=db,
    )

    # Original project untouched
    assert {p.name: p.read_bytes() for p in proj_dir.iterdir() if p.is_file()} == orig_snapshot
    assert outcome.zip_path is not None and outcome.zip_path.is_file()
    assert outcome.manifest_path.is_file()
    assert outcome.html_report_path is not None and outcome.html_report_path.is_file()
    assert outcome.json_report_path is not None and outcome.json_report_path.is_file()
    assert outcome.csv_issues_path is not None and outcome.csv_issues_path.is_file()
    assert outcome.readme_path.is_file()
    assert all(c.state == CheckState.PASSED for c in outcome.checks)

    # NOW simulate moving the ZIP to a brand-new PC: DELETE both original project & external libraries!
    shutil.rmtree(proj_dir)
    shutil.rmtree(ext_libs)

    other_pc = tmp_path / "clean_pc"
    with zipfile.ZipFile(outcome.zip_path, "r") as zf:
        zf.extractall(other_pc)
    extracted = other_pc / "ESP32_Portable"

    clean_env = _isolated_kicad_env(tmp_path / "clean_pc_home")
    assert cli.run(["sch", "erc", "--format", "json", "--output", other_pc / "erc.json", extracted / "simple_project.kicad_sch"], env=clean_env).ok
    assert cli.run(["pcb", "drc", "--format", "json", "--output", other_pc / "drc.json", extracted / "simple_project.kicad_pcb"], env=clean_env).ok
    assert cli.run(["sym", "export", "svg", "--output", other_pc / "sym_svg", extracted / "Libraries/Symbols/TestLib.kicad_sym"], env=clean_env).ok
    assert cli.run(["fp", "export", "svg", "--output", other_pc / "fp_svg", extracted / "Libraries/Footprints/TestLib.pretty"], env=clean_env).ok
    db.close()


def test_untested_cli_marked_not_tested_never_passed_and_tamper_detected(tmp_path, fixtures_dir):
    proj_dir, ext_libs = _setup_external_custom_project(tmp_path, fixtures_dir)
    session = analyze_project_dependencies(
        proj_dir / "simple_project.kicad_pro",
        cli=None,
        custom_library_dirs=[ext_libs],
        enable_global_kicad=False,
    )
    out_dir = tmp_path / "NoCLI_Export"
    outcome = execute_export(
        session,
        ExportConfig(mode=ExportMode.COMPLETE_PORTABLE, destination_dir=out_dir, create_zip=False),
        cli=None,
    )
    cli_states = [c.state for c in outcome.checks if "KiCad" in c.name]
    assert cli_states == [CheckState.NOT_TESTED, CheckState.NOT_TESTED, CheckState.NOT_TESTED]
    assert outcome.status == PortabilityStatus.PORTABLE_WITH_WARNINGS
    manifest = json.loads(outcome.manifest_path.read_text(encoding="utf-8"))
    assert manifest["validation"]["passed"] is False

    # Corrupt collected STEP file -> SHA-256 integrity validator MUST fail!
    step_out = out_dir / "Libraries" / "3D_Models" / "ESP32-S3-MINI-1.step"
    step_out.write_text("CORRUPTED!", encoding="utf-8")
    assert validate_file_integrity(out_dir, session.bundle.dependencies).state == CheckState.FAILED

    # Inject a leaked absolute path into PCB -> leaked-path validator MUST fail!
    pcb_out = out_dir / "simple_project.kicad_pcb"
    pcb_out.write_text(
        pcb_out.read_text(encoding="utf-8").replace(
            "${KIPRJMOD}/Libraries/3D_Models/ESP32-S3-MINI-1.step", "D:/SecretUser/ESP32.step"
        ),
        encoding="utf-8",
    )
    path_chks = validate_portable_paths(out_dir, ExportMode.COMPLETE_PORTABLE)
    assert any(c.state == CheckState.FAILED for c in path_chks)
