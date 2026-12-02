"""Phase 4 tests: transactional ZIP install, partial imports, rollback, manifest, DB v9 & bulk batch."""

from __future__ import annotations

import json
import zipfile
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
from modules.universal_zip_importer.manifest_manager import load_zip_manifest
from modules.universal_zip_importer.models import (
    CollisionAction,
    ComponentSelection,
    ImportScope,
    ZipImportTarget,
)
from modules.universal_zip_importer.naming_manager import build_default_naming
from modules.universal_zip_importer.zip_importer_controller import UniversalZipImporterController


def _make_component_zip(tmp_path: Path, filename: str, sym_name: str, fp_name: str, model_name: str | None = None, with_pdf: bool = False) -> Path:
    zp = tmp_path / filename
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr(
            f"KiCad/{sym_name}.kicad_sym",
            f'(kicad_symbol_lib (version 20231120) (symbol "{sym_name}" '
            f'(property "Reference" "U" (at 0 0 0)) (property "Value" "{sym_name}" (at 0 -2 0)) '
            f'(property "Footprint" "{fp_name}" (at 0 -4 0)) '
            f'(property "Manufacturer" "AcmeSemi" (at 0 0 0)) '
            f'(property "MPN" "{sym_name}" (at 0 0 0)) '
            f'(symbol "{sym_name}_1_1" (pin input line (at -5 0 0) (length 2.54) (name "P1") (number "1")))))\n',
        )
        mdl_blk = (
            f'\n\t(model "3d/{model_name}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))'
            if model_name
            else ""
        )
        zf.writestr(
            f"KiCad/Pkg.pretty/{fp_name}.kicad_mod",
            f'(footprint "{fp_name}" (version 20240108) (layer "F.Cu") '
            f'(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu")){mdl_blk})\n',
        )
        if model_name:
            zf.writestr(f"3D/{model_name}", "ISO-10303-21;\nHEADER;ENDSEC;\n")
        if with_pdf:
            zf.writestr(f"Docs/{sym_name}.pdf", b"%PDF-1.4\n1 0 obj\n")
    return zp


def test_complete_and_partial_zip_installs_manifest_db_and_cli(tmp_path: Path):
    proj_dir = tmp_path / "MyProject"
    proj_dir.mkdir()
    (proj_dir / "MyProject.kicad_pro").write_text('{"meta": {"version": 3}}', encoding="utf-8")

    cli = None
    try:
        cli = KiCadCLI(detect_kicad().cli_path)
    except KiCadNotFoundError:
        cli = None

    db = Database(tmp_path / "kes.db")
    db.migrate()
    ctrl = UniversalZipImporterController(db, AppSettings(), cli=cli)

    # 1. Complete ZIP with symbol + footprint + STEP + PDF
    z1 = _make_component_zip(tmp_path, "STM32_Component.zip", "STM32F103C8T6", "LQFP-48", "STM32.step", with_pdf=True)
    sess = ctrl.analyze_zip(z1)
    try:
        sel = ctrl.default_selection(sess)
        cfg = build_default_naming(sel, sess.catalog, z1, symbol_library="KES_Components", footprint_library="KES_Packages")
        cfg.model_base_name = "STM32F103C8T6_3D"
        target = ZipImportTarget(scope=ImportScope.PROJECT, project_dir=proj_dir)
        rep, prep = ctrl.prepare_and_validate(sess, sel, cfg, target)
        assert rep.can_import is True
        summary = ctrl.install(sess, prep, sel, cfg, target, rep)

        assert summary.symbol_lib_path == proj_dir / "KES_Libraries" / "Symbols" / "KES_Components.kicad_sym"
        assert summary.footprint_path == proj_dir / "KES_Libraries" / "Footprints" / "KES_Packages.pretty" / "LQFP-48.kicad_mod"
        assert summary.model_refs == ["${KIPRJMOD}/KES_Libraries/3D_Models/STM32F103C8T6_3D.step"]
        assert summary.datasheet_path is not None and summary.datasheet_path.is_file()

        manifest = load_zip_manifest(summary.manifest_path)
        assert manifest["source"]["filename"] == "STM32_Component.zip"
        assert manifest["source"]["sha256"] == sess.archive_report.archive_sha256
        assert manifest["custom_names"]["symbol"] == "STM32F103C8T6"
        assert manifest["validation"]["pin_pad_check"] == "passed"
        assert "symbol" in manifest["file_hashes"] and "footprint" in manifest["file_hashes"]

        pfp = parse_footprint_file(summary.footprint_path)
        assert pfp.models == ["${KIPRJMOD}/KES_Libraries/3D_Models/STM32F103C8T6_3D.step"]
        psym = parse_symbol_library(summary.symbol_lib_path)[0]
        assert psym.footprint == "KES_Packages:LQFP-48"

        _, stbl = read_library_table(proj_dir / "sym-lib-table", "sym")
        _, ftbl = read_library_table(proj_dir / "fp-lib-table", "fp")
        assert stbl[0].uri == "${KIPRJMOD}/KES_Libraries/Symbols/KES_Components.kicad_sym"
        assert ftbl[0].uri == "${KIPRJMOD}/KES_Libraries/Footprints/KES_Packages.pretty"

        if cli is not None:
            so = tmp_path / "cli_s"
            fo = tmp_path / "cli_f"
            so.mkdir()
            fo.mkdir()
            assert cli.export_symbol_svg(summary.symbol_lib_path, so).ok
            assert cli.export_footprint_svg(summary.footprint_lib_dir, fo).ok
    finally:
        sess.cleanup()

    # 2. Symbol-only partial install merges cleanly into SAME KES_Components.kicad_sym!
    z2 = tmp_path / "SymOnly.zip"
    with zipfile.ZipFile(z2, "w") as zf:
        zf.writestr("SymOnly.kicad_sym", '(kicad_symbol_lib (version 20231120) (symbol "SymOnlyPart" (property "Reference" "U" (at 0 0 0))))')
    sess2 = ctrl.analyze_zip(z2)
    try:
        sel2 = ComponentSelection(symbol=sess2.catalog.symbols[0])
        cfg2 = build_default_naming(sel2, sess2.catalog, z2, symbol_library="KES_Components")
        t2 = ZipImportTarget(scope=ImportScope.PROJECT, project_dir=proj_dir, allow_partial_import=True)
        r2, p2 = ctrl.prepare_and_validate(sess2, sel2, cfg2, t2)
        assert r2.can_import is True
        s2 = ctrl.install(sess2, p2, sel2, cfg2, t2, r2)
        syms = {s.name for s in parse_symbol_library(s2.symbol_lib_path)}
        assert syms == {"STM32F103C8T6", "SymOnlyPart"}
    finally:
        sess2.cleanup()

    # ComponentService finds imported records
    hits = ComponentService(db).search(ComponentFilter(query="STM32F103C8T6"))
    assert len(hits) == 1
    assert hits[0].verified_status == "imported"
    assert len(ctrl.list_import_history()) == 2


def test_global_install_rollback_and_bulk_zip_batch(tmp_path: Path, monkeypatch):
    db = Database(tmp_path / "kes.db")
    db.migrate()
    ctrl = UniversalZipImporterController(db, AppSettings())

    global_root = tmp_path / "KES_Global"
    kcfg = tmp_path / "kicad_cfg"
    kcfg.mkdir()

    z1 = _make_component_zip(tmp_path, "Part1.zip", "PartOne", "FP_One", "One.step")
    z2 = _make_component_zip(tmp_path, "Part2.zip", "PartTwo", "FP_Two", "Two.step")
    z_bad = tmp_path / "Junk.zip"
    with zipfile.ZipFile(z_bad, "w") as zf:
        zf.writestr("readme.txt", "no cad here")

    target = ZipImportTarget(scope=ImportScope.GLOBAL, global_root=global_root, kicad_config_dir=kcfg)
    batch = ctrl.batch_analyze_and_import([z1, z2, z_bad], target, custom_template="KES_{mpn}")
    assert [b.ok for b in batch] == [True, True, False]
    assert batch[0].summary.symbol_identifier == "KES_Components:KES_PartOne"
    assert batch[1].summary.symbol_identifier == "KES_Components:KES_PartTwo"

    kjson = json.loads((kcfg / "kicad_common.json").read_text(encoding="utf-8"))
    assert kjson["environment"]["vars"]["KES_3D_MODELS"] == str((global_root / "3D_Models").resolve())

    # Rollback test on simulated table update crash
    before_sym = batch[0].summary.symbol_lib_path.read_bytes()
    before_tbl = (kcfg / "sym-lib-table").read_bytes()

    sess_ow = ctrl.analyze_zip(z1)
    try:
        sel = ctrl.default_selection(sess_ow)
        cfg = build_default_naming(sel, sess_ow.catalog, z1, custom_template="KES_{mpn}")
        t_ow = ZipImportTarget(
            scope=ImportScope.GLOBAL,
            global_root=global_root,
            kicad_config_dir=kcfg,
            collision_action=CollisionAction.OVERWRITE,
        )
        rep, prep = ctrl.prepare_and_validate(sess_ow, sel, cfg, t_ow)
        assert rep.can_import is True

        import modules.universal_zip_importer.library_manager as zm

        monkeypatch.setattr(zm, "write_zip_manifest", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("manifest io fail")))
        with pytest.raises(KESError, match="rolled back"):
            ctrl.install(sess_ow, prep, sel, cfg, t_ow, rep)

        assert batch[0].summary.symbol_lib_path.read_bytes() == before_sym
        assert (kcfg / "sym-lib-table").read_bytes() == before_tbl
    finally:
        sess_ow.cleanup()
