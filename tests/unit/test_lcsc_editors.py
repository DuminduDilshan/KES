"""Phase 2 tests: naming presets/validation/collisions and S-expr symbol/footprint/3D renaming."""

from __future__ import annotations

from pathlib import Path

from integrations.sexpr import find_children, parse_sexpr, text_of
from modules.lcsc_importer.asset_scanner import scan_staged_assets
from modules.lcsc_importer.footprint_editor import rewrite_footprint_file
from modules.lcsc_importer.model_path_manager import prepare_renamed_models
from modules.lcsc_importer.models import ImportScope, NamingConfig, NamingPreset
from modules.lcsc_importer.naming_manager import (
    build_naming_from_preset,
    detect_collisions,
    validate_naming,
)
from modules.lcsc_importer.symbol_editor import rewrite_symbol_library


def _write_multiunit_and_qfn(tmp_path: Path):
    sym = tmp_path / "src.kicad_sym"
    sym.write_text(
        """(kicad_symbol_lib
\t(version 20231120)
\t(generator "easyeda2kicad")
\t(symbol "OLD_IC"
\t\t(property "Reference" "U" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(property "Value" "OLD_IC" (at 0 -2 0) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "easyeda:OLD_QFN" (at 0 -4 0) (effects (font (size 1.27 1.27))))
\t\t(property "Manufacturer" "TI" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(property "MPN" "TPS5430D" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(symbol "OLD_IC_0_1"
\t\t\t(rectangle (start -5 5) (end 5 -5) (stroke (width 0.25) (type default)) (fill (type none)))
\t\t)
\t\t(symbol "OLD_IC_1_1"
\t\t\t(pin input line (at -7.62 0 0) (length 2.54) (name "IN") (number "1"))
\t\t)
\t\t(symbol "OLD_IC_2_1"
\t\t\t(pin output line (at 7.62 0 180) (length 2.54) (name "OUT") (number "2"))
\t\t)
\t)
)
""",
        encoding="utf-8",
    )
    fp_dir = tmp_path / "src.pretty"
    fp_dir.mkdir()
    mod = fp_dir / "OLD_QFN.kicad_mod"
    mod.write_text(
        """(footprint "OLD_QFN"
\t(version 20240108)
\t(generator "easyeda2kicad")
\t(layer "F.Cu")
\t(property "Reference" "REF**" (at 0 -3 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))
\t(property "Value" "OLD_QFN" (at 0 3 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))
\t(pad "1" smd rect (at -1 0) (size 0.5 0.3) (layers "F.Cu" "F.Paste" "F.Mask"))
\t(pad "2" smd rect (at 1 0) (size 0.5 0.3) (layers "F.Cu" "F.Paste" "F.Mask"))
\t(pad "EP" smd rect (at 0 0) (size 2.0 2.0) (layers "F.Cu" "F.Paste" "F.Mask"))
\t(model "old/OLD_QFN.step" (offset (xyz 0.5 -0.25 1.0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 90)))
\t(model "old/OLD_QFN.wrl" (offset (xyz 0.5 -0.25 1.0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 90)))
)
""",
        encoding="utf-8",
    )
    m_dir = tmp_path / "src.3dshapes"
    m_dir.mkdir()
    step = m_dir / "OLD_QFN.step"
    wrl = m_dir / "OLD_QFN.wrl"
    step.write_text("ISO-10303-21;\n", encoding="utf-8")
    wrl.write_text("#VRML V2.0 utf8\n", encoding="utf-8")
    return scan_staged_assets("C2040", tmp_path)


def test_naming_presets_validation_and_case_insensitive_collisions(tmp_path: Path):
    assets = _write_multiunit_and_qfn(tmp_path)
    cfg_orig = build_naming_from_preset(assets, NamingPreset.ORIGINAL)
    assert cfg_orig.symbol_name == "OLD_IC"
    assert cfg_orig.footprint_name == "OLD_QFN"

    cfg_lcsc = build_naming_from_preset(assets, NamingPreset.LCSC_ID)
    assert cfg_lcsc.symbol_name == "C2040"
    assert cfg_lcsc.footprint_name == "C2040"
    assert cfg_lcsc.model_base_name == "C2040"

    cfg_mpn = build_naming_from_preset(assets, NamingPreset.MPN)
    assert cfg_mpn.symbol_name == "TPS5430D"

    # Invalid characters, reserved names, leading spaces & colons rejected without silent mutation
    bad = NamingConfig(
        lcsc_id="C2040",
        preset=NamingPreset.CUSTOM,
        library_nickname="Lib:Bad",
        footprint_library_nickname="",
        symbol_name="CON",
        footprint_name="a/b",
        model_base_name=" ok ",
        reference_prefix="1BAD",
    )
    errs = validate_naming(bad, has_models=True)
    fields = {e.field for e in errs}
    assert fields == {
        "library_nickname",
        "footprint_library_nickname",
        "symbol_name",
        "footprint_name",
        "model_base_name",
        "reference_prefix",
    }
    assert bad.symbol_name == "CON"  # never silently mutated

    # Case-insensitive collisions detected
    lib_dir = tmp_path / "dest"
    fp_dir = lib_dir / "KES_FP.pretty"
    mdl_dir = lib_dir / "KES_3D"
    fp_dir.mkdir(parents=True)
    mdl_dir.mkdir(parents=True)
    sym_lib = lib_dir / "KES_SYM.kicad_sym"
    sym_lib.write_text(
        '(kicad_symbol_lib (version 20231120) (symbol "ExistingPart" (property "Reference" "U" (at 0 0 0))))',
        encoding="utf-8",
    )
    (fp_dir / "ExistingFP.kicad_mod").write_text('(footprint "ExistingFP")', encoding="utf-8")
    (mdl_dir / "Existing3D.step").write_text("ISO-10303-21;\n", encoding="utf-8")

    colliding = NamingConfig(
        lcsc_id="C2040",
        preset=NamingPreset.CUSTOM,
        library_nickname="KES_SYM",
        footprint_library_nickname="KES_FP",
        symbol_name="existingpart",
        footprint_name="existingfp",
        model_base_name="existing3d",
    )
    cols = detect_collisions(colliding, sym_lib, fp_dir, mdl_dir, [".step"])
    assert {c.field for c in cols} == {"symbol_name", "footprint_name", "model_base_name"}


def test_rename_modes_and_preserve_multiunit_pads_and_transforms(tmp_path: Path):
    assets = _write_multiunit_and_qfn(tmp_path)

    # Full independent rename across symbol, footprint, and 3D model
    cfg = NamingConfig(
        lcsc_id="C2040",
        preset=NamingPreset.CUSTOM,
        library_nickname="KES_Power",
        footprint_library_nickname="KES_Power_FP",
        symbol_name="TPS5430_Custom",
        footprint_name="QFN16_Custom",
        model_base_name="TPS5430_Pkg",
        reference_prefix="U",
        default_value="TPS5430",
        description="Buck Converter",
        manufacturer="Texas Instruments",
        mpn="TPS5430D",
        datasheet_url="https://example.com/ds.pdf",
    )

    prep = tmp_path / "prep"
    models, ref_by_ext, all_refs = prepare_renamed_models(
        assets.model_files, prep / "3D_Models", cfg.model_base_name, ImportScope.PROJECT
    )
    assert [m.name for m in models] == ["TPS5430_Pkg.step", "TPS5430_Pkg.wrl"]
    assert all_refs == [
        "${KIPRJMOD}/KES_Libraries/3D_Models/TPS5430_Pkg.step",
        "${KIPRJMOD}/KES_Libraries/3D_Models/TPS5430_Pkg.wrl",
    ]

    out_sym = prep / "KES_Power.kicad_sym"
    psym = rewrite_symbol_library(assets.symbol_file, out_sym, cfg, assets.original_symbol_name)
    assert psym.name == "TPS5430_Custom"
    assert psym.footprint == "KES_Power_FP:QFN16_Custom"
    assert psym.properties["LCSC"] == "C2040"
    assert [p.number for p in psym.pins] == ["1", "2"]
    sym_ast = parse_sexpr(out_sym.read_text(encoding="utf-8"))
    top_sym = find_children(sym_ast, "symbol")[0]
    sub_names = [text_of(s[1]) for s in find_children(top_sym, "symbol")]
    assert sub_names == ["TPS5430_Custom_0_1", "TPS5430_Custom_1_1", "TPS5430_Custom_2_1"]

    out_fp = prep / "QFN16_Custom.kicad_mod"
    pfp = rewrite_footprint_file(assets.footprint_file, out_fp, cfg, ref_by_ext, all_refs)
    assert pfp.header_name == "QFN16_Custom"
    assert pfp.pad_numbers == ["1", "2", "EP"]
    assert pfp.models == [
        "${KIPRJMOD}/KES_Libraries/3D_Models/TPS5430_Pkg.step",
        "${KIPRJMOD}/KES_Libraries/3D_Models/TPS5430_Pkg.wrl",
    ]
    mod_ast = parse_sexpr(out_fp.read_text(encoding="utf-8"))
    mdl_nodes = find_children(mod_ast, "model")
    assert len(mdl_nodes) == 2
    assert ["offset", ["xyz", "0.5", "-0.25", "1.0"]] in mdl_nodes[0]
    assert ["rotate", ["xyz", "0", "0", "90"]] in mdl_nodes[0]

    # Global scope generates ${KES_3D_MODELS}/...
    _, ref_global, global_refs = prepare_renamed_models(
        assets.model_files, prep / "global_3d", "Global_Pkg", ImportScope.GLOBAL
    )
    assert global_refs[0] == "${KES_3D_MODELS}/Global_Pkg.step"
    out_fp_g = prep / "Global.kicad_mod"
    pfp_g = rewrite_footprint_file(assets.footprint_file, out_fp_g, cfg, ref_global, global_refs)
    assert pfp_g.models[0] == "${KES_3D_MODELS}/Global_Pkg.step"


def test_apply_model_transform_to_footprint_and_widget(qtbot, tmp_path: Path):
    from modules.lcsc_importer.ui.model_3d_preview import (
        Model3DPreviewWidget,
        apply_model_transform_to_footprint,
    )

    fp = tmp_path / "Sample.kicad_mod"
    fp.write_text(
        '(footprint "Sample"\n'
        '  (layer "F.Cu")\n'
        '  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))\n'
        '  (model "${KIPRJMOD}/KES_Libraries/3D_Models/Sample.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))\n'
        ')\n',
        encoding="utf-8",
    )
    apply_model_transform_to_footprint(fp, (1.5, -0.5, 0.25), (0.0, 0.0, 180.0))
    mod_ast = parse_sexpr(fp.read_text(encoding="utf-8"))
    mdl_nodes = find_children(mod_ast, "model")
    assert ["offset", ["xyz", "1.5", "-0.5", "0.25"]] in mdl_nodes[0]
    assert ["rotate", ["xyz", "0", "0", "180"]] in mdl_nodes[0]

    w = Model3DPreviewWidget()
    qtbot.addWidget(w)
    w.rot_z_combo.setCurrentIndex(2)  # 180°
    w.offset_x_spin.setValue(1.5)
    off, rot = w.current_transform()
    assert off == (1.5, 0.0, 0.0)
    assert rot == (0.0, 0.0, 180.0)
    w.reset_transform()
    assert w.current_transform() == ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
