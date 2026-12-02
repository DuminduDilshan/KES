"""Step 5 (v1.5) unit + real KiCad CLI tests for symbol, footprint, 3D & doc collectors."""

from __future__ import annotations

import shutil

import pytest

from core.exceptions import KiCadNotFoundError
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_library_parser import parse_symbol_library
from integrations.kicad_version import detect_kicad
from modules.project_dependency_manager.analyzers.footprint_analyzer import extract_footprint_dependencies
from modules.project_dependency_manager.analyzers.model_analyzer import extract_model_and_doc_dependencies
from modules.project_dependency_manager.analyzers.pcb_analyzer import analyze_pcb
from modules.project_dependency_manager.analyzers.project_analyzer import discover_project
from modules.project_dependency_manager.analyzers.schematic_analyzer import analyze_schematics
from modules.project_dependency_manager.analyzers.symbol_analyzer import extract_symbol_dependencies
from modules.project_dependency_manager.collectors.documentation_collector import collect_documentation
from modules.project_dependency_manager.collectors.footprint_collector import collect_footprints
from modules.project_dependency_manager.collectors.model_collector import collect_models
from modules.project_dependency_manager.collectors.symbol_collector import collect_symbols
from modules.project_dependency_manager.models import DependencyState
from modules.project_dependency_manager.resolvers.library_resolver import build_library_index
from modules.project_dependency_manager.resolvers.model_resolver import resolve_models_and_docs
from modules.project_dependency_manager.resolvers.path_resolver import build_path_context
from tests.unit.test_component_manager import SAMPLE_SYM


@pytest.mark.kicad
def test_reconstructed_embedded_symbol_and_footprint_pass_real_kicad_cli(tmp_path, fixtures_dir):
    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)

    ext_step = tmp_path / "ext_models" / "MCU.step"
    ext_step.parent.mkdir()
    ext_step.write_text("ISO-10303-21;HEADER;ENDSEC;DATA;ENDSEC;END-ISO-10303-21;\n", encoding="utf-8")
    ext_pdf = tmp_path / "ext_docs" / "MCU.pdf"
    ext_pdf.parent.mkdir()
    ext_pdf.write_bytes(b"%PDF-1.4 sample")

    # Embedded symbol with `(extends ...)` parent, NO external .kicad_sym anywhere!
    (proj_dir / "simple_project.kicad_sch").write_text(
        f"""(kicad_sch
\t(version 20231120)
\t(generator "eeschema")
\t(uuid "7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01")
\t(lib_symbols
\t\t(symbol "ReconstructedLib:MCU_Base"
\t\t\t(property "Reference" "U" (at 0 0 0))
\t\t\t(property "Value" "MCU_Base" (at 0 0 0))
\t\t\t(symbol "MCU_Base_1_1"
\t\t\t\t(pin power_in line (at -5.08 0 0) (length 2.54) (name "VCC") (number "1"))
\t\t\t\t(pin power_in line (at -5.08 -2.54 0) (length 2.54) (name "GND") (number "2"))
\t\t\t)
\t\t)
\t\t(symbol "ReconstructedLib:MCU_Pro"
\t\t\t(extends "MCU_Base")
\t\t\t(property "Reference" "U" (at 0 0 0))
\t\t\t(property "Value" "MCU_Pro" (at 0 0 0))
\t\t)
\t)
\t(symbol
\t\t(lib_id "ReconstructedLib:MCU_Pro")
\t\t(at 101.6 101.6 0) (unit 1) (in_bom yes) (on_board yes)
\t\t(uuid "11111111-1111-4111-8111-111111111111")
\t\t(property "Reference" "U1" (at 101.6 95 0))
\t\t(property "Value" "MCU_Pro" (at 101.6 98 0))
\t\t(property "Footprint" "ReconstructedFP:SOIC_2" (at 101.6 101.6 0))
\t\t(property "Datasheet" "{ext_pdf.as_posix()}" (at 101.6 101.6 0))
\t)
)
""",
        encoding="utf-8",
    )

    # Embedded footprint on PCB, NO external .pretty anywhere!
    pcb = proj_dir / "simple_project.kicad_pcb"
    ptxt = pcb.read_text(encoding="utf-8").rstrip()
    pcb.write_text(
        ptxt[:-1]
        + f"""
\t(net 1 "VCC")
\t(footprint "ReconstructedFP:SOIC_2"
\t\t(layer "F.Cu")
\t\t(uuid "aaaaaaaa-1111-4222-8333-444444444444")
\t\t(at 120 115 90)
\t\t(property "Reference" "U1" (at 0 -2 0) (layer "F.SilkS") (uuid "bbbbbbbb-1111-4222-8333-444444444444"))
\t\t(property "Value" "MCU_Pro" (at 0 2 0) (layer "F.Fab"))
\t\t(pad "1" smd rect (at -1 0) (size 1.2 0.6) (layers "F.Cu" "F.Paste" "F.Mask") (net 1 "VCC") (uuid "cccccccc-1111-4222-8333-444444444444"))
\t\t(pad "2" smd rect (at 1 0) (size 1.2 0.6) (layers "F.Cu" "F.Paste" "F.Mask"))
\t\t(model "{ext_step.as_posix()}"
\t\t\t(offset (xyz 0 0 0.1))
\t\t\t(scale (xyz 1 1 1))
\t\t\t(rotate (xyz 0 0 90))
\t\t)
\t)
)
""",
        encoding="utf-8",
    )

    disc = discover_project(proj_dir / "simple_project.kicad_pro")
    sch = analyze_schematics(disc)
    pcb_a = analyze_pcb(disc)
    deps = (
        extract_symbol_dependencies(disc, sch)
        + extract_footprint_dependencies(disc, sch, pcb_a)
        + extract_model_and_doc_dependencies(disc, sch, pcb_a)
    )
    pctx = build_path_context(disc.root_dir, include_os_env=False)
    idx = build_library_index(disc, pctx, enable_global_kicad=False)
    resolve_models_and_docs(deps, idx, pctx)

    export_root = tmp_path / "export_out"
    sym_libs = collect_symbols(export_root, deps, sch)
    fp_dirs = collect_footprints(export_root, deps, pcb_a)
    model_rewrites = collect_models(export_root, deps)
    doc_rewrites = collect_documentation(export_root, deps)

    assert "ReconstructedLib" in sym_libs
    # Both parent MCU_Base and derived MCU_Pro must be present in reconstructed .kicad_sym
    names = {s.name for s in parse_symbol_library(sym_libs["ReconstructedLib"])}
    assert names == {"MCU_Base", "MCU_Pro"}

    assert "ReconstructedFP" in fp_dirs
    assert model_rewrites[ext_step.as_posix()] == "${KIPRJMOD}/Libraries/3D_Models/MCU.step"
    assert doc_rewrites[ext_pdf.as_posix()] == "${KIPRJMOD}/Datasheets/MCU.pdf"
    assert all(d.state == DependencyState.COLLECTED for d in deps)

    try:
        inst = detect_kicad()
    except KiCadNotFoundError:
        pytest.skip("KiCad not installed")
    cli = KiCadCLI(inst.cli_path)
    s_res = cli.export_symbol_svg(sym_libs["ReconstructedLib"], tmp_path / "svg_sym", symbol="MCU_Pro")
    f_res = cli.export_footprint_svg(fp_dirs["ReconstructedFP"], tmp_path / "svg_fp", footprint="SOIC_2")
    assert s_res.ok and s_res.outputs
    assert f_res.ok and f_res.outputs


def test_keep_full_custom_library_preserves_unused_editable_symbols(tmp_path):
    custom_sym = tmp_path / "CustomFull.kicad_sym"
    custom_sym.write_text(SAMPLE_SYM, encoding="utf-8")
    from modules.project_dependency_manager.analyzers.schematic_analyzer import SchematicAnalysis
    from modules.project_dependency_manager.models import DependencyItem, DependencyKind

    dep = DependencyItem(
        key="symbol:CustomFull:ESP32-S3-MINI-1",
        kind=DependencyKind.SYMBOL,
        identifier="CustomFull:ESP32-S3-MINI-1",
        library_nickname="CustomFull",
        item_name="ESP32-S3-MINI-1",
        state=DependencyState.RESOLVED,
        resolved_path=custom_sym,
        source_type="custom",
    )
    out = collect_symbols(tmp_path / "exp", [dep], SchematicAnalysis(), keep_full_custom_libraries=True)
    # Both ESP32-S3-MINI-1 (used) and ESP32-S3-MINI-1U (unused sibling) remain editable in the exported lib!
    exported_names = {s.name for s in parse_symbol_library(out["CustomFull"])}
    assert exported_names == {"ESP32-S3-MINI-1", "ESP32-S3-MINI-1U"}


def test_keep_full_custom_pretty_collects_unused_sibling_3d_models(tmp_path: Path):
    from modules.project_dependency_manager.models import ExportConfig, ExportMode, PortabilityStatus
    from modules.project_dependency_manager.pipeline import analyze_project_dependencies, execute_export

    proj = tmp_path / "SiblingProj"
    proj.mkdir()
    lib_dir = proj / "KES_Libraries"
    (lib_dir / "Symbols").mkdir(parents=True)
    fp_dir = lib_dir / "Footprints" / "SharedVendor.pretty"
    fp_dir.mkdir(parents=True)
    mdl_dir = lib_dir / "3D_Models"
    mdl_dir.mkdir(parents=True)

    (mdl_dir / "used.step").write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")
    (mdl_dir / "unused_sibling.step").write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")

    (lib_dir / "Symbols" / "SharedLib.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20231120)\n'
        '  (symbol "USED_PART" (in_bom yes) (on_board yes)\n'
        '    (property "Reference" "U" (at 0 0 0))\n'
        '    (property "Value" "USED_PART" (at 0 0 0))\n'
        '    (property "Footprint" "SharedVendor:USED_FP" (at 0 0 0))\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )
    (fp_dir / "USED_FP.kicad_mod").write_text(
        '(footprint "USED_FP" (layer "F.Cu")\n'
        '  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))\n'
        '  (model "${KIPRJMOD}/KES_Libraries/3D_Models/used.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))\n'
        ')\n',
        encoding="utf-8",
    )
    (fp_dir / "UNUSED_SIBLING_FP.kicad_mod").write_text(
        '(footprint "UNUSED_SIBLING_FP" (layer "F.Cu")\n'
        '  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))\n'
        '  (model "${KIPRJMOD}/KES_Libraries/3D_Models/unused_sibling.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))\n'
        ')\n',
        encoding="utf-8",
    )
    (proj / "sym-lib-table").write_text(
        '(sym_lib_table (version 7)\n  (lib (name "SharedLib")(type "KiCad")(uri "${KIPRJMOD}/KES_Libraries/Symbols/SharedLib.kicad_sym")(options "")(descr ""))\n)\n',
        encoding="utf-8",
    )
    (proj / "fp-lib-table").write_text(
        '(fp_lib_table (version 7)\n  (lib (name "SharedVendor")(type "KiCad")(uri "${KIPRJMOD}/KES_Libraries/Footprints/SharedVendor.pretty")(options "")(descr ""))\n)\n',
        encoding="utf-8",
    )
    (proj / "SiblingProj.kicad_pro").write_text('{"meta": {"filename": "SiblingProj.kicad_pro", "version": 3}}', encoding="utf-8")
    (proj / "SiblingProj.kicad_sch").write_text(
        '(kicad_sch (version 20231120) (generator "eeschema") (uuid "7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01") (lib_symbols)\n'
        '  (symbol (lib_id "SharedLib:USED_PART") (at 10 10 0) (unit 1) (in_bom yes) (on_board yes) (uuid "11111111-1111-4111-8111-111111111111")\n'
        '    (property "Reference" "U1" (at 0 0 0)) (property "Value" "USED_PART" (at 0 0 0)) (property "Footprint" "SharedVendor:USED_FP" (at 0 0 0))\n'
        '  )\n)\n',
        encoding="utf-8",
    )
    (proj / "SiblingProj.kicad_pcb").write_text(
        '(kicad_pcb (version 20240108) (generator "pcbnew") (layers (0 "F.Cu" signal) (44 "Edge.Cuts" user)) (net 0 ""))\n',
        encoding="utf-8",
    )

    sess = analyze_project_dependencies(proj / "SiblingProj.kicad_pro", enable_global_kicad=False)
    try:
        out = execute_export(
            sess,
            ExportConfig(mode=ExportMode.COMPLETE_PORTABLE, destination_dir=tmp_path / "Out", create_zip=False),
        )
        assert out.status in (PortabilityStatus.PORTABLE, PortabilityStatus.PORTABLE_WITH_WARNINGS)
        assert (out.export_dir / "Libraries" / "3D_Models" / "unused_sibling.step").is_file()
        rewritten = (
            out.export_dir / "Libraries" / "Footprints" / "SharedVendor.pretty" / "UNUSED_SIBLING_FP.kicad_mod"
        ).read_text(encoding="utf-8")
        assert "${KIPRJMOD}/Libraries/3D_Models/unused_sibling.step" in rewritten
    finally:
        sess.cleanup()
