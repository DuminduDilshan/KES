"""Phase 4 tests: atomic install, global env registration, rollback, manifest/DB v8 & kicad-cli check."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from application.settings import AppSettings
from core.exceptions import KESError, KiCadNotFoundError
from core.services.component_service import ComponentFilter, ComponentService
from database.database import Database
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_library_parser import parse_footprint_file, parse_symbol_library
from integrations.kicad_version import detect_kicad
from integrations.library_tables import read_library_table
from modules.lcsc_importer.importer_controller import LCSCImporterController
from modules.lcsc_importer.manifest_manager import load_manifest
from modules.lcsc_importer.models import (
    CollisionAction,
    ImportScope,
    ImportTarget,
    NamingConfig,
    NamingPreset,
)
from tests.unit.test_lcsc_validation import _build_component_stage


def test_project_local_multi_part_install_db_and_real_kicad_cli(tmp_path: Path):
    proj_dir = tmp_path / "Proj"
    proj_dir.mkdir()
    (proj_dir / "Proj.kicad_pro").write_text('{"meta": {"version": 3}}', encoding="utf-8")

    db = Database(tmp_path / "kes.db")
    db.migrate()
    cli = None
    try:
        cli = KiCadCLI(detect_kicad().cli_path)
    except KiCadNotFoundError:
        cli = None

    ctrl = LCSCImporterController(db, AppSettings(), cli=cli)

    # Part 1: C2040 -> SOIC-8
    a1 = _build_component_stage(
        tmp_path / "st1",
        "C2040",
        "TPS5430",
        [str(i) for i in range(1, 9)],
        [(str(i), "smd") for i in range(1, 9)],
        with_3d=True,
    )
    c1 = NamingConfig(
        lcsc_id="C2040",
        preset=NamingPreset.CUSTOM,
        library_nickname="KES_Components",
        footprint_library_nickname="KES_Footprints",
        symbol_name="TPS5430_Buck",
        footprint_name="TPS5430_SOIC8",
        model_base_name="TPS5430_3D",
        reference_prefix="U",
        default_value="TPS5430",
        manufacturer="TI",
        mpn="TPS5430DDAR",
    )
    t1 = ImportTarget(scope=ImportScope.PROJECT, project_dir=proj_dir)
    rep1, prep1 = ctrl.prepare_and_validate(a1, c1, t1)
    assert rep1.can_import is True
    sum1 = ctrl.install(prep1, a1, c1, t1, rep1)
    assert sum1.symbol_identifier == "KES_Components:TPS5430_Buck"
    assert sum1.footprint_identifier == "KES_Footprints:TPS5430_SOIC8"
    assert sum1.model_refs == ["${KIPRJMOD}/KES_Libraries/3D_Models/TPS5430_3D.step"]

    # Part 2: C14663 -> appended into SAME KES_Components.kicad_sym & KES_Footprints.pretty!
    a2 = _build_component_stage(
        tmp_path / "st2",
        "C14663",
        "100nF",
        ["1", "2"],
        [("1", "smd"), ("2", "smd")],
        with_3d=True,
    )
    c2 = NamingConfig(
        lcsc_id="C14663",
        preset=NamingPreset.LCSC_ID,
        library_nickname="KES_Components",
        footprint_library_nickname="KES_Footprints",
        symbol_name="C_100nF_0603",
        footprint_name="C_0603",
        model_base_name="C_0603_3D",
        reference_prefix="C",
        default_value="100nF",
        manufacturer="YAGEO",
        mpn="CC0603KRX7R9BB104",
    )
    rep2, prep2 = ctrl.prepare_and_validate(a2, c2, t1)
    assert rep2.can_import is True
    sum2 = ctrl.install(prep2, a2, c2, t1, rep2)

    # Both symbols & footprints exist and parse cleanly
    syms = {s.name: s for s in parse_symbol_library(sum2.symbol_lib_path)}
    assert set(syms.keys()) == {"TPS5430_Buck", "C_100nF_0603"}
    assert syms["TPS5430_Buck"].footprint == "KES_Footprints:TPS5430_SOIC8"
    assert syms["C_100nF_0603"].footprint == "KES_Footprints:C_0603"

    pfp1 = parse_footprint_file(proj_dir / "KES_Libraries" / "Footprints" / "KES_Footprints.pretty" / "TPS5430_SOIC8.kicad_mod")
    assert pfp1.models == ["${KIPRJMOD}/KES_Libraries/3D_Models/TPS5430_3D.step"]

    # Library tables registered once without duplicates
    _, s_entries = read_library_table(proj_dir / "sym-lib-table", "sym")
    _, f_entries = read_library_table(proj_dir / "fp-lib-table", "fp")
    assert [e.name for e in s_entries] == ["KES_Components"]
    assert s_entries[0].uri == "${KIPRJMOD}/KES_Libraries/Symbols/KES_Components.kicad_sym"
    assert [e.name for e in f_entries] == ["KES_Footprints"]

    # Manifest & DB records persist and ComponentService searches by LCSC ID
    manifest = load_manifest(sum2.manifest_path)
    assert len(manifest) == 2
    assert {m["lcsc_id"] for m in manifest} == {"C2040", "C14663"}
    hits = ComponentService(db).search(ComponentFilter(query="C2040"))
    assert len(hits) == 1
    assert hits[0].verified_status == "imported"
    assert len(ctrl.list_recent_imports()) == 2

    if cli is not None:
        svg_s = tmp_path / "cli_s"
        svg_f = tmp_path / "cli_f"
        svg_s.mkdir()
        svg_f.mkdir()
        assert cli.export_symbol_svg(sum2.symbol_lib_path, svg_s).ok
        assert any(svg_s.glob("*.svg"))
        assert cli.export_footprint_svg(sum2.footprint_lib_dir, svg_f).ok
        assert any(svg_f.glob("*.svg"))


def test_global_install_overwrite_and_rollback(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "kes.db")
    db.migrate()
    ctrl = LCSCImporterController(db, AppSettings())

    global_root = tmp_path / "KES_Global"
    kcfg = tmp_path / "kicad_cfg"
    kcfg.mkdir()

    a = _build_component_stage(tmp_path / "st", "C2040", "Buck", ["1", "2"], [("1", "smd"), ("2", "smd")])
    cfg = NamingConfig(
        lcsc_id="C2040",
        preset=NamingPreset.CUSTOM,
        library_nickname="KES_Global_Sym",
        footprint_library_nickname="KES_Global_FP",
        symbol_name="Buck_G",
        footprint_name="Buck_FP_G",
        model_base_name="Buck_3D_G",
    )
    target = ImportTarget(scope=ImportScope.GLOBAL, global_root=global_root, kicad_config_dir=kcfg)
    rep, prep = ctrl.prepare_and_validate(a, cfg, target)
    assert rep.can_import is True
    summary = ctrl.install(prep, a, cfg, target, rep)
    assert summary.model_refs == ["${KES_3D_MODELS}/Buck_3D_G.step"]

    kjson = json.loads((kcfg / "kicad_common.json").read_text(encoding="utf-8"))
    assert kjson["environment"]["vars"]["KES_3D_MODELS"] == str((global_root / "3D_Models").resolve())

    # Re-importing without OVERWRITE fails collision check
    rep_dup, _prep_dup = ctrl.prepare_and_validate(a, cfg, target)
    assert rep_dup.can_import is False
    assert rep_dup.has_collisions is True

    # Force a mid-install failure on OVERWRITE -> everything must roll back byte-for-byte!
    before_sym = summary.symbol_lib_path.read_bytes()
    before_manifest = summary.manifest_path.read_bytes()
    before_tbl = (kcfg / "sym-lib-table").read_bytes()

    cfg_ow = NamingConfig(
        lcsc_id="C2040",
        preset=NamingPreset.CUSTOM,
        library_nickname="KES_Global_Sym",
        footprint_library_nickname="KES_Global_FP",
        symbol_name="Buck_G",
        footprint_name="Buck_FP_G",
        model_base_name="Buck_3D_G",
        description="SHOULD_BE_ROLLED_BACK",
    )
    t_ow = ImportTarget(
        scope=ImportScope.GLOBAL,
        global_root=global_root,
        kicad_config_dir=kcfg,
        collision_action=CollisionAction.OVERWRITE,
    )
    rep_ow, prep_ow = ctrl.prepare_and_validate(a, cfg_ow, t_ow)
    assert rep_ow.can_import is True

    import modules.lcsc_importer.library_manager as lm

    monkeypatch.setattr(lm, "register_libraries", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("disk boom")))
    with pytest.raises(KESError, match="rolled back"):
        ctrl.install(prep_ow, a, cfg_ow, t_ow, rep_ow)

    assert summary.symbol_lib_path.read_bytes() == before_sym
    assert summary.manifest_path.read_bytes() == before_manifest
    assert (kcfg / "sym-lib-table").read_bytes() == before_tbl
