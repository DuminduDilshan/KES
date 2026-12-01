"""Step 2 (v1.2) unit tests: symbol, footprint, 3D transform & datasheet extraction."""

from __future__ import annotations

import shutil

from modules.project_dependency_manager.analyzers.footprint_analyzer import extract_footprint_dependencies
from modules.project_dependency_manager.analyzers.model_analyzer import extract_model_and_doc_dependencies
from modules.project_dependency_manager.analyzers.pcb_analyzer import analyze_pcb
from modules.project_dependency_manager.analyzers.project_analyzer import discover_project
from modules.project_dependency_manager.analyzers.schematic_analyzer import analyze_schematics
from modules.project_dependency_manager.analyzers.symbol_analyzer import extract_symbol_dependencies
from modules.project_dependency_manager.models import DependencyState


def test_extract_embedded_extends_footprints_transforms_and_docs(tmp_path, fixtures_dir):
    proj_dir = tmp_path / "p"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)

    sch_file = proj_dir / "simple_project.kicad_sch"
    sch_file.write_text(
        """(kicad_sch
\t(version 20231120)
\t(generator "eeschema")
\t(uuid "7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01")
\t(lib_symbols
\t\t(symbol "Custom_MCU:ESP32_Base"
\t\t\t(property "Reference" "U" (at 0 0 0))
\t\t\t(symbol "ESP32_Base_1_1"
\t\t\t\t(pin power_in line (at 0 0 0) (length 2.54) (name "GND") (number "1"))
\t\t\t)
\t\t)
\t\t(symbol "Custom_MCU:ESP32_S3"
\t\t\t(extends "ESP32_Base")
\t\t\t(property "Reference" "U" (at 0 0 0))
\t\t)
\t)
\t(symbol
\t\t(lib_id "Custom_MCU:ESP32_S3")
\t\t(at 100 100 0)
\t\t(unit 1)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(uuid "11111111-1111-4111-8111-111111111111")
\t\t(property "Reference" "U1" (at 100 90 0))
\t\t(property "Value" "ESP32-S3" (at 100 95 0))
\t\t(property "Footprint" "Custom_MCU:ESP32_S3_MOD" (at 100 100 0))
\t\t(property "Datasheet" "C:/Docs/esp32_s3.pdf" (at 100 100 0))
\t)
\t(symbol
\t\t(lib_id "MissingLib:GhostPart")
\t\t(at 140 100 0)
\t\t(unit 1)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(uuid "22222222-1111-4111-8111-111111111111")
\t\t(property "Reference" "U2" (at 140 90 0))
\t\t(property "Value" "Ghost" (at 140 95 0))
\t\t(property "Footprint" "MissingFP:QFN16" (at 140 100 0))
\t\t(property "Datasheet" "https://example.com/ghost.pdf" (at 140 100 0))
\t)
)
""",
        encoding="utf-8",
    )

    pcb_file = proj_dir / "simple_project.kicad_pcb"
    pcb_txt = pcb_file.read_text(encoding="utf-8").rstrip()
    pcb_file.write_text(
        pcb_txt[:-1]
        + """
\t(footprint "Custom_MCU:ESP32_S3_MOD"
\t\t(layer "F.Cu")
\t\t(at 120 115)
\t\t(property "Reference" "U1" (at 0 0 0) (layer "F.SilkS"))
\t\t(property "Value" "ESP32-S3" (at 0 0 0) (layer "F.Fab"))
\t\t(pad "1" smd rect (at -5 0) (size 1 0.5) (layers "F.Cu" "F.Paste" "F.Mask"))
\t\t(pad "2" smd rect (at -5 1) (size 1 0.5) (layers "F.Cu" "F.Paste" "F.Mask"))
\t\t(model "C:/Models/ESP32_S3.step"
\t\t\t(offset (xyz 1.5 -2.0 0.2))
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
    pcb = analyze_pcb(disc)

    sym_deps = {d.identifier: d for d in extract_symbol_dependencies(disc, sch)}
    esp = sym_deps["Custom_MCU:ESP32_S3"]
    assert esp.is_embedded is True
    assert esp.state == DependencyState.EMBEDDED
    assert esp.embedded_extends == ["Custom_MCU:ESP32_Base"]
    assert esp.referencing_refs == ["U1"]

    ghost = sym_deps["MissingLib:GhostPart"]
    assert ghost.is_embedded is False
    assert ghost.state == DependencyState.MISSING

    fp_deps = {d.identifier: d for d in extract_footprint_dependencies(disc, sch, pcb)}
    assert fp_deps["Custom_MCU:ESP32_S3_MOD"].is_embedded is True
    assert fp_deps["Custom_MCU:ESP32_S3_MOD"].pad_numbers == ["1", "2"]
    assert fp_deps["MissingFP:QFN16"].is_embedded is False
    assert fp_deps["MissingFP:QFN16"].state == DependencyState.MISSING

    aux = {d.identifier: d for d in extract_model_and_doc_dependencies(disc, sch, pcb)}
    mdl = aux["C:/Models/ESP32_S3.step"]
    assert mdl.transform.offset == (1.5, -2.0, 0.2)
    assert mdl.transform.rotate == (0.0, 0.0, 90.0)
    assert "C:/Docs/esp32_s3.pdf" in aux
    assert "https://example.com/ghost.pdf" not in aux  # web URLs are not local file dependencies
