"""Phase 2 tests: signature classification, misleading extensions, compatibility & real kicad-cli upgrade."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from core.exceptions import KiCadNotFoundError
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_version import detect_kicad
from modules.universal_zip_importer.compatibility_analyzer import analyze_compatibility
from modules.universal_zip_importer.component_parser import parse_detected_components
from modules.universal_zip_importer.conversion_manager import ConversionManager
from modules.universal_zip_importer.file_detector import detect_files
from modules.universal_zip_importer.models import CompatibilityClass, FormatKind
from modules.universal_zip_importer.zip_extractor import extract_zip_safely


LEGACY_LIB = """EESchema-LIBRARY Version 2.4
#encoding utf-8
DEF LegacyOpAmp U 0 40 Y Y 1 F N
F0 "U" 0 100 50 H V C CNN
F1 "LegacyOpAmp" 0 -100 50 H V C CNN
F2 "" 0 0 50 H I C CNN
F3 "" 0 0 50 H I C CNN
DRAW
S -100 100 100 -100 0 1 0 N
X IN+ 1 -200 50 100 R 50 50 1 1 I
X IN- 2 -200 -50 100 R 50 50 1 1 I
ENDDRAW
ENDDEF
#End Library
"""


def _zip_from(tmp_path: Path, name: str, entries: dict[str, str | bytes]) -> Path:
    zp = tmp_path / name
    with zipfile.ZipFile(zp, "w") as zf:
        for k, v in entries.items():
            zf.writestr(k, v)
    return zp


def test_compatibility_classifications_and_misleading_extensions(tmp_path: Path):
    conv = ConversionManager(cli=None)

    # 1. Fully Compatible (Symbol + Footprint + STEP)
    z_full = _zip_from(
        tmp_path,
        "full.zip",
        {
            "Sym.kicad_sym": '(kicad_symbol_lib (version 20231120) (symbol "PartA" (property "Reference" "U" (at 0 0 0))))',
            "Pkg.pretty/FP_A.kicad_mod": '(footprint "FP_A" (layer "F.Cu"))',
            "Model.step": "ISO-10303-21;\nHEADER;ENDSEC;\n",
        },
    )
    ext = extract_zip_safely(z_full)
    try:
        files = detect_files(ext)
        comp = analyze_compatibility(files, conv)
        assert comp.classification == CompatibilityClass.FULLY_COMPATIBLE
        assert comp.has_symbol and comp.has_footprint and comp.has_model_3d
    finally:
        ext.cleanup()

    # 2. Partially Compatible: symbol-only, footprint-only, STEP-only
    for zname, entry, exp in (
        ("sym_only.zip", {"Only.kicad_sym": '(kicad_symbol_lib (version 20231120) (symbol "S" (property "Reference" "U" (at 0 0 0))))'}, (True, False, False)),
        ("fp_only.zip", {"Pkg.pretty/F.kicad_mod": '(footprint "F" (layer "F.Cu"))'}, (False, True, False)),
        ("step_only.zip", {"Body.step": "ISO-10303-21;\n"}, (False, False, True)),
    ):
        zp = _zip_from(tmp_path, zname, entry)
        e = extract_zip_safely(zp)
        try:
            comp = analyze_compatibility(detect_files(e), conv)
            assert comp.classification == CompatibilityClass.PARTIALLY_COMPATIBLE
            assert (comp.has_symbol, comp.has_footprint, comp.has_model_3d) == exp
        finally:
            e.cleanup()

    # 3. Eagle XML library -> classified UNSUPPORTED with clear reason (no untested converter lied about!)
    z_eagle = _zip_from(
        tmp_path,
        "eagle.zip",
        {"Vendor.lbr": '<?xml version="1.0"?><eagle version="9.6"><drawing><library/></drawing></eagle>'},
    )
    ee = extract_zip_safely(z_eagle)
    try:
        files_e = detect_files(ee)
        assert files_e[0].format_kind == FormatKind.EAGLE_LBR
        comp_e = analyze_compatibility(files_e, conv)
        assert comp_e.classification == CompatibilityClass.UNSUPPORTED
        assert any("Eagle" in r for r in comp_e.unsupported_reasons)
    finally:
        ee.cleanup()

    # 4. Misleading extensions (PDF renamed `.kicad_sym`, STEP renamed `.txt`) + STL + junk
    z_mis = _zip_from(
        tmp_path,
        "misleading.zip",
        {
            "fake_sym.kicad_sym": b"%PDF-1.4\n1 0 obj\n",
            "disguised.txt": "ISO-10303-21;\nHEADER;ENDSEC;\n",
            "mesh.stl": "solid part\n  facet normal 0 0 1\nendsolid part\n",
            "readme.md": "Notes",
        },
    )
    em = extract_zip_safely(z_mis)
    try:
        files_m = detect_files(em)
        by_rel = {f.relative_path: f for f in files_m}
        assert by_rel["fake_sym.kicad_sym"].format_kind == FormatKind.DATASHEET_PDF
        assert by_rel["fake_sym.kicad_sym"].extension_mismatch is True
        assert by_rel["disguised.txt"].format_kind == FormatKind.MODEL_STEP
        assert by_rel["disguised.txt"].extension_mismatch is True
        assert by_rel["mesh.stl"].format_kind == FormatKind.MODEL_STL
    finally:
        em.cleanup()


def test_legacy_kicad_lib_upgrade_with_real_kicad_cli(tmp_path: Path):
    try:
        inst = detect_kicad()
    except KiCadNotFoundError:
        pytest.skip("KiCad CLI not installed")
    cli = KiCadCLI(inst.cli_path)
    conv = ConversionManager(cli=cli)

    zp = _zip_from(tmp_path, "legacy.zip", {"OldLib/LegacyPart.lib": LEGACY_LIB})
    ext = extract_zip_safely(zp)
    try:
        files = detect_files(ext)
        assert files[0].format_kind == FormatKind.LEGACY_KICAD_LIB
        comp = analyze_compatibility(files, conv)
        assert comp.classification == CompatibilityClass.CONVERTIBLE
        assert len(comp.available_conversions) == 1

        ran = conv.run_conversions(comp.available_conversions, ext.workspace_dir / "_converted")
        assert ran[0].ok is True
        assert ran[0].output_files and ran[0].output_files[0].suffix == ".kicad_sym"

        files_after = detect_files(ext)
        cat = parse_detected_components(files_after)
        assert any(s.name == "LegacyOpAmp" for s in cat.symbols)
    finally:
        ext.cleanup()
