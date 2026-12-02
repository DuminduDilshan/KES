"""Phase 3 tests: validation engine across all 10 spec §13 component archetypes."""

from __future__ import annotations

from pathlib import Path

import pytest

from modules.lcsc_importer.asset_scanner import scan_staged_assets
from modules.lcsc_importer.footprint_editor import rewrite_footprint_file
from modules.lcsc_importer.model_path_manager import prepare_renamed_models
from modules.lcsc_importer.models import (
    CollisionAction,
    ImportScope,
    ImportTarget,
    NamingConfig,
    NamingPreset,
    ValidationLevel,
)
from modules.lcsc_importer.symbol_editor import rewrite_symbol_library
from modules.lcsc_importer.validation_engine import MANDATORY_MANUAL_CHECKS, validate_staged_import


def _build_component_stage(
    root: Path,
    lcsc_id: str,
    sym_name: str,
    pins: list[str],
    pads: list[tuple[str, str]],  # (pad_num, pad_type)
    *,
    with_3d: bool = True,
    multi_unit: bool = False,
):
    root.mkdir(parents=True, exist_ok=True)
    if multi_unit and len(pins) >= 2:
        half = len(pins) // 2
        u1_pins = "\n".join(
            f'\t\t\t(pin passive line (at -5 0 0) (length 2.54) (name "P{p}") (number "{p}"))' for p in pins[:half]
        )
        u2_pins = "\n".join(
            f'\t\t\t(pin passive line (at 5 0 180) (length 2.54) (name "P{p}") (number "{p}"))' for p in pins[half:]
        )
        unit_blocks = f'\t\t(symbol "{sym_name}_1_1"\n{u1_pins}\n\t\t)\n\t\t(symbol "{sym_name}_2_1"\n{u2_pins}\n\t\t)'
    else:
        pin_lines = "\n".join(
            f'\t\t\t(pin passive line (at -5 0 0) (length 2.54) (name "P{p}") (number "{p}"))' for p in pins
        )
        unit_blocks = f'\t\t(symbol "{sym_name}_1_1"\n{pin_lines}\n\t\t)'

    (root / "staged.kicad_sym").write_text(
        f"""(kicad_symbol_lib
\t(version 20231120)
\t(generator "easyeda2kicad")
\t(symbol "{sym_name}"
\t\t(property "Reference" "U" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(property "Value" "{sym_name}" (at 0 -2 0) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "staged:{sym_name}" (at 0 -4 0) (effects (font (size 1.27 1.27))))
{unit_blocks}
\t)
)
""",
        encoding="utf-8",
    )

    pad_blocks = "\n".join(
        f'\t(pad "{pnum}" {ptype} rect (at {i} 0) (size 0.8 0.8) (layers "F.Cu"))'
        if ptype != "np_thru_hole"
        else f'\t(pad "{pnum}" np_thru_hole circle (at {i} 0) (size 1.0 1.0) (drill 0.8) (layers "*.Cu" "*.Mask"))'
        for i, (pnum, ptype) in enumerate(pads)
    )
    mdl_line = (
        f'\n\t(model "staged.3dshapes/{sym_name}.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))'
        if with_3d
        else ""
    )
    fp_dir = root / "staged.pretty"
    fp_dir.mkdir(parents=True, exist_ok=True)
    (fp_dir / f"{sym_name}.kicad_mod").write_text(
        f"""(footprint "{sym_name}"
\t(version 20240108)
\t(generator "easyeda2kicad")
\t(layer "F.Cu")
{pad_blocks}{mdl_line}
)
""",
        encoding="utf-8",
    )
    if with_3d:
        mdir = root / "staged.3dshapes"
        mdir.mkdir(parents=True, exist_ok=True)
        (mdir / f"{sym_name}.step").write_text("ISO-10303-21;\n", encoding="utf-8")

    return scan_staged_assets(lcsc_id, root)


@pytest.mark.parametrize(
    ("name", "pins", "pads", "with_3d", "multi_unit", "expect_ep", "expect_mech"),
    [
        ("Resistor_0603", ["1", "2"], [("1", "smd"), ("2", "smd")], True, False, False, False),
        ("Cap_0603", ["1", "2"], [("1", "smd"), ("2", "smd")], True, False, False, False),
        ("Diode_AK", ["1", "2"], [("1", "smd"), ("2", "smd")], True, False, False, False),
        ("SOT23_MOSFET", ["1", "2", "3"], [("1", "smd"), ("2", "smd"), ("3", "smd")], True, False, False, False),
        (
            "SOIC8_IC",
            [str(i) for i in range(1, 9)],
            [(str(i), "smd") for i in range(1, 9)],
            True,
            False,
            False,
            False,
        ),
        (
            "QFN16_ThermalEP",
            [str(i) for i in range(1, 17)],
            [(str(i), "smd") for i in range(1, 17)] + [("EP", "smd")],
            True,
            False,
            True,
            False,
        ),
        (
            "THT_Connector_NPTH",
            ["1", "2", "3", "4"],
            [(str(i), "thru_hole") for i in range(1, 5)] + [("", "np_thru_hole"), ("", "np_thru_hole")],
            True,
            False,
            False,
            True,
        ),
        ("MultiUnit_OpAmp", [str(i) for i in range(1, 9)], [(str(i), "smd") for i in range(1, 9)], True, True, False, False),
    ],
)
def test_validation_component_archetypes(
    tmp_path: Path,
    name: str,
    pins: list[str],
    pads: list[tuple[str, str]],
    with_3d: bool,
    multi_unit: bool,
    expect_ep: bool,
    expect_mech: bool,
):
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir(exist_ok=True)
    assets = _build_component_stage(tmp_path / "stage" / name, "C2040", name, pins, pads, with_3d=with_3d, multi_unit=multi_unit)
    cfg = NamingConfig(
        lcsc_id="C2040",
        preset=NamingPreset.CUSTOM,
        library_nickname="KES_Components",
        footprint_library_nickname="KES_Footprints",
        symbol_name=name,
        footprint_name=name,
        model_base_name=name,
    )
    target = ImportTarget(scope=ImportScope.PROJECT, project_dir=proj_dir)
    prep = tmp_path / "prep" / name
    models, rmap, all_refs = prepare_renamed_models(assets.model_files, prep / "KES_3D", cfg.model_base_name, target.scope)
    psym = prep / "KES_Components.kicad_sym"
    pfp = prep / f"{name}.kicad_mod"
    rewrite_symbol_library(assets.symbol_file, psym, cfg, assets.original_symbol_name)
    rewrite_footprint_file(assets.footprint_file, pfp, cfg, rmap, all_refs)

    report = validate_staged_import(assets, psym, pfp, models, cfg, target)
    assert report.can_import is True
    assert report.manual_checks == MANDATORY_MANUAL_CHECKS
    assert report.pin_pad is not None
    assert report.pin_pad.missing_pads_for_pins == []
    assert bool(report.pin_pad.exposed_or_thermal_pads) is expect_ep
    assert bool(report.pin_pad.mechanical_or_unnumbered_pads) is expect_mech


def test_missing_3d_policy_collision_and_broken_refs(tmp_path: Path):
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()

    # Archetype 8: Component with NO 3D model
    assets_no3d = _build_component_stage(tmp_path / "s_no3d", "C5555", "NoModelChip", ["1", "2"], [("1", "smd"), ("2", "smd")], with_3d=False)
    cfg = NamingConfig(
        lcsc_id="C5555",
        preset=NamingPreset.CUSTOM,
        library_nickname="KES_Components",
        footprint_library_nickname="KES_Footprints",
        symbol_name="NoModelChip",
        footprint_name="NoModelChip",
        model_base_name="NoModelChip",
    )
    prep = tmp_path / "p_no3d"
    psym = prep / "KES_Components.kicad_sym"
    pfp = prep / "NoModelChip.kicad_mod"
    rewrite_symbol_library(assets_no3d.symbol_file, psym, cfg, assets_no3d.original_symbol_name)
    rewrite_footprint_file(assets_no3d.footprint_file, pfp, cfg, {}, [], strip_missing_models=True)

    rep_blocked = validate_staged_import(
        assets_no3d,
        psym,
        pfp,
        [],
        cfg,
        ImportTarget(scope=ImportScope.PROJECT, project_dir=proj_dir, allow_without_3d=False),
    )
    assert rep_blocked.can_import is False
    assert rep_blocked.missing_3d_requires_confirmation is True

    rep_allowed = validate_staged_import(
        assets_no3d,
        psym,
        pfp,
        [],
        cfg,
        ImportTarget(scope=ImportScope.PROJECT, project_dir=proj_dir, allow_without_3d=True),
    )
    assert rep_allowed.can_import is True
    assert rep_allowed.missing_3d_requires_confirmation is False

    # Archetype 10: Collision blocked until OVERWRITE chosen
    dest_sym = proj_dir / "KES_Libraries" / "Symbols" / "KES_Components.kicad_sym"
    dest_sym.parent.mkdir(parents=True, exist_ok=True)
    dest_sym.write_text(
        '(kicad_symbol_lib (version 20231120) (symbol "NoModelChip" (property "Reference" "U" (at 0 0 0))))',
        encoding="utf-8",
    )
    rep_col = validate_staged_import(
        assets_no3d,
        psym,
        pfp,
        [],
        cfg,
        ImportTarget(scope=ImportScope.PROJECT, project_dir=proj_dir, allow_without_3d=True, collision_action=CollisionAction.ASK),
    )
    assert rep_col.can_import is False
    assert rep_col.has_collisions is True

    # Missing footprint pad warns clearly without mutating pads
    assets_mismatch = _build_component_stage(tmp_path / "s_mis", "C6666", "MisPart", ["1", "2", "3"], [("1", "smd"), ("2", "smd")], with_3d=False)
    cfg_m = NamingConfig(
        lcsc_id="C6666",
        preset=NamingPreset.CUSTOM,
        library_nickname="OtherLib",
        footprint_library_nickname="KES_Footprints",
        symbol_name="MisPart",
        footprint_name="MisPart",
        model_base_name="MisPart",
    )
    prep_m = tmp_path / "p_mis"
    psym_m = prep_m / "OtherLib.kicad_sym"
    pfp_m = prep_m / "MisPart.kicad_mod"
    rewrite_symbol_library(assets_mismatch.symbol_file, psym_m, cfg_m, assets_mismatch.original_symbol_name)
    rewrite_footprint_file(assets_mismatch.footprint_file, pfp_m, cfg_m, {}, [], strip_missing_models=True)
    rep_mis = validate_staged_import(
        assets_mismatch,
        psym_m,
        pfp_m,
        [],
        cfg_m,
        ImportTarget(scope=ImportScope.PROJECT, project_dir=proj_dir, allow_without_3d=True),
    )
    assert any(i.code == "PIN_MISSING_PAD" and i.level == ValidationLevel.WARNING for i in rep_mis.issues)
