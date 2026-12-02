"""Phase 3 tests: naming templates, symbol/footprint/3D linking, transforms & validation engine."""

from __future__ import annotations

from pathlib import Path

from integrations.kicad_library_parser import parse_footprint_file, parse_symbol_library
from integrations.sexpr import find_children, parse_sexpr, text_of
from modules.universal_zip_importer.footprint_manager import prepare_footprint
from modules.universal_zip_importer.model_manager import prepare_models
from modules.universal_zip_importer.models import (
    ArchiveValidationReport,
    ComponentSelection,
    ImportScope,
    ZipImportTarget,
)
from modules.universal_zip_importer.naming_manager import build_default_naming
from modules.universal_zip_importer.symbol_manager import prepare_symbol
from modules.universal_zip_importer.validation_engine import validate_zip_import
from modules.universal_zip_importer.models import ParsedComponentCatalog


def _make_sample_sources(tmp_path: Path):
    sym = tmp_path / "src.kicad_sym"
    sym.write_text(
        """(kicad_symbol_lib
\t(version 20231120)
\t(generator "snapeda")
\t(symbol "STM32F103C8T6"
\t\t(property "Reference" "U" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(property "Value" "STM32F103C8T6" (at 0 -2 0) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "QFP48" (at 0 -4 0) (effects (font (size 1.27 1.27))))
\t\t(property "Manufacturer" "STMicro" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(property "MPN" "STM32F103C8T6" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(symbol "STM32F103C8T6_1_1"
\t\t\t(pin input line (at -5 0 0) (length 2.54) (name "VDD") (number "1"))
\t\t)
\t\t(symbol "STM32F103C8T6_2_1"
\t\t\t(pin output line (at 5 0 180) (length 2.54) (name "PA0") (number "2"))
\t\t)
\t)
)
""",
        encoding="utf-8",
    )
    fp = tmp_path / "LQFP48.kicad_mod"
    fp.write_text(
        """(footprint "LQFP48"
\t(version 20240108)
\t(generator "snapeda")
\t(layer "F.Cu")
\t(pad "1" smd rect (at -1 0) (size 0.5 0.3) (layers "F.Cu"))
\t(pad "2" smd rect (at 1 0) (size 0.5 0.3) (layers "F.Cu"))
\t(pad "EP" smd rect (at 0 0) (size 2 2) (layers "F.Cu"))
\t(pad "" np_thru_hole circle (at 3 0) (size 1 1) (drill 0.8) (layers "*.Cu" "*.Mask"))
\t(model "C:/Vendor/old/LQFP48.step" (offset (xyz 0 0 0.25)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 90)))
)
""",
        encoding="utf-8",
    )
    mdl = tmp_path / "OrigModel.step"
    mdl.write_text("ISO-10303-21;\nHEADER;ENDSEC;\n", encoding="utf-8")

    psym = parse_symbol_library(sym)[0]
    pfp = parse_footprint_file(fp)
    cat = ParsedComponentCatalog(symbols=[psym], footprints=[pfp], models_3d=[mdl])
    return psym, pfp, mdl, cat


def test_template_linking_transform_preservation_and_validation(tmp_path: Path):
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    psym, pfp, mdl, cat = _make_sample_sources(tmp_path)
    sel = ComponentSelection(symbol=psym, footprint=pfp, models_3d=[mdl])

    cfg = build_default_naming(
        sel,
        cat,
        tmp_path / "STM32_Component.zip",
        custom_template="{mfr}_{mpn}",
        symbol_library="KES_Components",
        footprint_library="KES_Packages",
    )
    assert cfg.symbol_name == "STMicro_STM32F103C8T6"

    # Explicit custom names matching spec §3 Step 6
    cfg.symbol_name = "STM32F103_Custom"
    cfg.footprint_name = "LQFP-48_7x7mm"
    cfg.model_base_name = "STM32F103_3D"

    prep = tmp_path / "prep"
    models, rmap, all_refs = prepare_models([mdl], prep / "3D_Models", cfg.model_base_name, ImportScope.PROJECT)
    out_sym = prep / "KES_Components.kicad_sym"
    out_fp = prep / "LQFP-48_7x7mm.kicad_mod"
    sym_p = prepare_symbol(sel, cfg, out_sym)
    fp_p = prepare_footprint(pfp.file_path, out_fp, cfg, rmap, all_refs)

    assert sym_p.footprint == "KES_Packages:LQFP-48_7x7mm"
    sym_ast = parse_sexpr(out_sym.read_text(encoding="utf-8"))
    top_sym = find_children(sym_ast, "symbol")[0]
    assert [text_of(s[1]) for s in find_children(top_sym, "symbol")] == [
        "STM32F103_Custom_1_1",
        "STM32F103_Custom_2_1",
    ]
    assert fp_p.models == ["${KIPRJMOD}/KES_Libraries/3D_Models/STM32F103_3D.step"]
    fp_ast = parse_sexpr(out_fp.read_text(encoding="utf-8"))
    mdl_node = find_children(fp_ast, "model")[0]
    assert ["offset", ["xyz", "0", "0", "0.25"]] in mdl_node
    assert ["rotate", ["xyz", "0", "0", "90"]] in mdl_node

    arch_rep = ArchiveValidationReport(zip_path=tmp_path / "x.zip", valid=True, archive_sha256="abc", entry_count=3)
    target = ZipImportTarget(scope=ImportScope.PROJECT, project_dir=proj_dir)
    rep = validate_zip_import(arch_rep, sel, out_sym, out_fp, models, cfg, target)
    assert rep.can_import is True
    assert rep.pin_pad is not None
    assert rep.pin_pad.exposed_or_thermal_pads == ["EP"]
    assert len(rep.pin_pad.mechanical_or_unnumbered_pads) == 1


def test_partial_imports_and_broken_model_handling(tmp_path: Path):
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    psym, pfp, mdl, cat = _make_sample_sources(tmp_path)
    arch_rep = ArchiveValidationReport(zip_path=tmp_path / "x.zip", valid=True, archive_sha256="abc", entry_count=1)
    target = ZipImportTarget(scope=ImportScope.PROJECT, project_dir=proj_dir, allow_partial_import=True)

    # 1. Symbol-only partial import
    sel_sym = ComponentSelection(symbol=psym)
    cfg_sym = build_default_naming(sel_sym, cat, tmp_path / "sym.zip")
    out_s = tmp_path / "s_only.kicad_sym"
    prepare_symbol(sel_sym, cfg_sym, out_s)
    r_sym = validate_zip_import(arch_rep, sel_sym, out_s, None, [], cfg_sym, target)
    assert r_sym.can_import is True and r_sym.symbol_valid is True

    # 2. Footprint without 3D model retains C:/Vendor/... ref -> flagged unless stripped
    sel_fp = ComponentSelection(footprint=pfp)
    cfg_fp = build_default_naming(sel_fp, cat, tmp_path / "fp.zip")
    out_f_bad = tmp_path / "bad_p" / f"{cfg_fp.footprint_name}.kicad_mod"
    prepare_footprint(pfp.file_path, out_f_bad, cfg_fp, {}, [], strip_broken_models=False)
    r_bad = validate_zip_import(arch_rep, sel_fp, None, out_f_bad, [], cfg_fp, target)
    assert r_bad.can_import is False
    assert any(i.code == "MODEL_BROKEN_REF" for i in r_bad.issues)

    out_f_clean = tmp_path / "clean_p" / f"{cfg_fp.footprint_name}.kicad_mod"
    prepare_footprint(pfp.file_path, out_f_clean, cfg_fp, {}, [], strip_broken_models=True)
    r_clean = validate_zip_import(arch_rep, sel_fp, None, out_f_clean, [], cfg_fp, target)
    assert r_clean.can_import is True

    # 3. 3D-only partial import
    sel_3d = ComponentSelection(models_3d=[mdl])
    cfg_3d = build_default_naming(sel_3d, cat, tmp_path / "m.zip")
    m_out, _, _ = prepare_models([mdl], tmp_path / "m_prep", cfg_3d.model_base_name, ImportScope.PROJECT)
    r_3d = validate_zip_import(arch_rep, sel_3d, None, None, m_out, cfg_3d, target)
    assert r_3d.can_import is True and r_3d.model_valid is True


def test_remap_symbol_pins_resolves_diode_mismatch(tmp_path: Path):
    from integrations.kicad_library_parser import parse_footprint_file, parse_symbol_library
    from modules.lcsc_importer.validation_engine import compare_pins_and_pads
    from modules.universal_zip_importer.symbol_manager import remap_symbol_pins

    sym_p = tmp_path / "Diode.kicad_sym"
    sym_p.write_text(
        '(kicad_symbol_lib (version 20231120)\n'
        '  (symbol "D_Test" (in_bom yes)\n'
        '    (property "Reference" "D" (at 0 0 0))\n'
        '    (property "Value" "1N4148" (at 0 0 0))\n'
        '    (symbol "D_Test_1_1"\n'
        '      (pin passive line (at -2.54 0 0) (length 2.54) (name "A" (effects (font (size 1 1)))) (number "A" (effects (font (size 1 1)))))\n'
        '      (pin passive line (at 2.54 0 180) (length 2.54) (name "K" (effects (font (size 1 1)))) (number "K" (effects (font (size 1 1)))))\n'
        '    )\n'
        '  )\n'
        ')\n',
        encoding="utf-8",
    )
    fp_p = tmp_path / "SOD-123.kicad_mod"
    fp_p.write_text(
        '(footprint "SOD-123" (layer "F.Cu")\n'
        '  (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu"))\n'
        '  (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu"))\n'
        ')\n',
        encoding="utf-8",
    )
    sym_before = parse_symbol_library(sym_p)[0]
    fp = parse_footprint_file(fp_p)
    cmp_before = compare_pins_and_pads(sym_before, fp)
    assert set(cmp_before.missing_pads_for_pins) == {"A", "K"}

    sym_after = remap_symbol_pins(sym_p, "D_Test", {"A": "1", "K": "2"})
    cmp_after = compare_pins_and_pads(sym_after, fp)
    assert cmp_after.missing_pads_for_pins == []
