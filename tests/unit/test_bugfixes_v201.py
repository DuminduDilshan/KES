"""Regression tests for KES v2.0.1 bugfixes across project discovery, PDM/Portable Exporter, and UI/Reports."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from application.application_context import ApplicationContext
from application.settings import SettingsManager
from core.exceptions import KESError
from core.services.schematic_service import SchematicService
from database.database import Database
from database.models import PortableExportRecord
from integrations.kicad_project import collect_project_files, is_excluded_dir_part, load_project
from integrations.sexpr import parse_sexpr
from modules.project_dependency_manager.collectors.footprint_collector import (
    _reconstruct_kicad_mod_from_board_ast,
)
from modules.project_dependency_manager.issue_engine.issue_resolver import (
    ignore_issue_with_reason,
    mark_dependency_unused,
)
from modules.project_dependency_manager.models import (
    CheckState,
    DependencyKind,
    DependencyState,
    ExportConfig,
    ExportMode,
    IssueCategory,
    PortabilityStatus,
)
from modules.project_dependency_manager.pipeline import analyze_project_dependencies, execute_export
from modules.project_dependency_manager.ui.page import PortableExporterPage
from modules.project_dependency_manager.validators.exported_project_validator import run_isolated_kicad_checks
from modules.reports.page import ReportsPage


def _qt_app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _FakeCLI:
    def __init__(self) -> None:
        self.saw_sym_dir_existed: list[bool] = []
        self.saw_fp_dir_existed: list[bool] = []

    def run(self, args: list[object], env: dict[str, str] | None = None) -> SimpleNamespace:
        str_args = [str(a) for a in args]
        if str_args[:3] == ["sym", "export", "svg"]:
            out_dir = Path(str_args[4])
            self.saw_sym_dir_existed.append(out_dir.is_dir())
            (out_dir / "item.svg").write_text("<svg/>", encoding="utf-8")
        elif str_args[:3] == ["fp", "export", "svg"]:
            out_dir = Path(str_args[4])
            self.saw_fp_dir_existed.append(out_dir.is_dir())
            (out_dir / "item.svg").write_text("<svg/>", encoding="utf-8")
        elif str_args[:2] in (["sch", "erc"], ["pcb", "drc"]):
            out_json = Path(str_args[5])
            out_json.write_text("{}", encoding="utf-8")
        return SimpleNamespace(ok=True, stderr="", stdout="", returncode=0)


def _write_minimal_sym_lib(path: Path, sym_name: str = "MyRes") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"""(kicad_symbol_lib
\t(version 20231120)
\t(generator "kicad_symbol_editor")
\t(symbol "{sym_name}"
\t\t(property "Reference" "R" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(property "Value" "{sym_name}" (at 0 -2 0) (effects (font (size 1.27 1.27))))
\t\t(symbol "{sym_name}_0_1"
\t\t\t(rectangle (start -1 1) (end 1 -1) (stroke (width 0.15) (type default)) (fill (type none)))
\t\t)
\t\t(symbol "{sym_name}_1_1"
\t\t\t(pin passive line (at 0 2 270) (length 1) (name "1" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
\t\t\t(pin passive line (at 0 -2 90) (length 1) (name "2" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
\t\t)
\t)
)
""",
        encoding="utf-8",
    )


def _write_minimal_mod(path: Path, header_name: str, model_ref: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    model_block = f'\n\t(model "{model_ref}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))' if model_ref else ""
    path.write_text(
        f"""(footprint "{header_name}"
\t(version 20240108)
\t(generator "pcbnew")
\t(layer "F.Cu")
\t(property "Reference" "REF**" (at 0 -2 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))
\t(property "Value" "{header_name}" (at 0 2 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))
\t(pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu" "F.Paste" "F.Mask"))
\t(pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu" "F.Paste" "F.Mask")){model_block}
)
""",
        encoding="utf-8",
    )


def _write_minimal_pcb(path: Path, fp_link: str, header_name: str, model_ref: str | None = None, on_back: bool = False) -> None:
    layer = "B.Cu" if on_back else "F.Cu"
    silk = "B.SilkS" if on_back else "F.SilkS"
    rot_str = "90" if on_back else "0"
    model_block = f'\n\t\t(model "{model_ref}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))' if model_ref else ""
    path.write_text(
        f"""(kicad_pcb
\t(version 20240108)
\t(generator "pcbnew")
\t(generator_version "8.0")
\t(general (thickness 1.6))
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(31 "B.Cu" signal)
\t\t(37 "B.SilkS" user)
\t\t(38 "F.SilkS" user)
\t)
\t(footprint "{fp_link}"
\t\t(layer "{layer}")
\t\t(at 10 20 {rot_str})
\t\t(property "Reference" "R1" (at 0 -2 {rot_str}) (layer "{silk}") (effects (font (size 1 1) (thickness 0.15))))
\t\t(property "Value" "{header_name}" (at 0 2 {rot_str}) (layer "{layer}") (effects (font (size 1 1) (thickness 0.15))))
\t\t(fp_line (start -1 -1) (end 1 1) (stroke (width 0.15) (type default)) (layer "{silk}"))
\t\t(pad "1" smd rect (at -1 0 {rot_str}) (size 1 1) (layers "{layer}"))
\t\t(pad "2" smd rect (at 1 0 {rot_str}) (size 1 1) (layers "{layer}")){model_block}
\t)
)
""",
        encoding="utf-8",
    )


def _create_base_project(root: Path, name: str = "DemoProj", extra_props: str = "", model_ref: str | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    pro_file = root / f"{name}.kicad_pro"
    pro_file.write_text(
        json.dumps(
            {
                "meta": {"filename": f"{name}.kicad_pro", "version": 3},
                "schematic": {"page_layout_descr_file": "sheet.kicad_wks"},
            }
        ),
        encoding="utf-8",
    )
    (root / "sheet.kicad_wks").write_text("(kicad_wks (version 20220228) (generator pl_editor))", encoding="utf-8")
    _write_minimal_sym_lib(root / "libs" / "CustomSym.kicad_sym", "MyRes")
    _write_minimal_mod(root / "Libraries" / "CustomFP.kicad_mod", "SnapEDA_Long_Header_Name", model_ref=model_ref)
    (root / "sym-lib-table").write_text(
        '(sym_lib_table (version 7)\n  (lib (name "CustomSym")(type "KiCad")(uri "${KIPRJMOD}/libs/CustomSym.kicad_sym")(options "")(descr ""))\n)\n',
        encoding="utf-8",
    )
    (root / "fp-lib-table").write_text(
        '(fp_lib_table (version 7)\n  (lib (name "Libraries")(type "KiCad")(uri "${KIPRJMOD}/Libraries")(options "")(descr ""))\n)\n',
        encoding="utf-8",
    )

    sch_file = root / f"{name}.kicad_sch"
    sch_file.write_text(
        f"""(kicad_sch
\t(version 20231120)
\t(generator "eeschema")
\t(generator_version "8.0")
\t(uuid "00000000-0000-0000-0000-000000000001")
\t(paper "A4")
\t(lib_symbols
\t\t(symbol "CustomSym:MyRes"
\t\t\t(property "Reference" "R" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t\t(property "Value" "MyRes" (at 0 -2 0) (effects (font (size 1.27 1.27))))
\t\t)
\t)
\t(symbol
\t\t(lib_id "CustomSym:MyRes")
\t\t(at 50 50 0)
\t\t(unit 1)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(uuid "00000000-0000-0000-0000-000000000002")
\t\t(property "Reference" "R1" (at 50 48 0) (effects (font (size 1.27 1.27))))
\t\t(property "Value" "10k" (at 50 52 0) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "Libraries:CustomFP" (at 50 54 0) (effects (font (size 1.27 1.27))))
{extra_props}
\t)
)
""",
        encoding="utf-8",
    )
    _write_minimal_pcb(root / f"{name}.kicad_pcb", "Libraries:CustomFP", "CustomFP", model_ref=model_ref)
    return pro_file


def test_history_and_hierarchical_sheet_discovery(tmp_path: Path):
    proj_dir = tmp_path / "Proj"
    pro = _create_base_project(proj_dir, "Proj")
    (proj_dir / "sub.kicad_sch").write_text(
        '(kicad_sch (version 20231120) (generator "eeschema") (uuid "00000000-0000-0000-0000-000000000099"))',
        encoding="utf-8",
    )
    # Link sub.kicad_sch from root schematic
    root_sch = proj_dir / "Proj.kicad_sch"
    root_sch.write_text(
        root_sch.read_text(encoding="utf-8").replace(
            "\n)",
            '\n\t(sheet (at 10 10) (size 10 10)\n\t\t(property "Sheetfile" "sub.kicad_sch" (at 10 10 0))\n\t)\n)',
        ),
        encoding="utf-8",
    )
    # Create unlinked stray sheet & excluded history/restore dirs
    (proj_dir / "orphan_unused.kicad_sch").write_text('(kicad_sch (version 20231120))', encoding="utf-8")
    (proj_dir / ".history").mkdir()
    (proj_dir / ".history" / "Proj_old.kicad_sch").write_text('(kicad_sch (version 20231120))', encoding="utf-8")
    (proj_dir / "_restore_backup_123").mkdir()
    (proj_dir / "_restore_backup_123" / "Proj.kicad_sch").write_text('(kicad_sch (version 20231120))', encoding="utf-8")

    assert is_excluded_dir_part(".history")
    assert is_excluded_dir_part("_restore_backup_123")
    assert not is_excluded_dir_part("Libraries")

    loaded = load_project(pro)
    sheet_names = [s.name for s in loaded.schematic_files()]
    assert sheet_names == ["Proj.kicad_sch", "sub.kicad_sch"]

    collected = collect_project_files(proj_dir)
    assert all(".history" not in p.parts and "_restore_backup_123" not in p.parts for p in collected)


def test_non_pretty_footprint_dir_and_header_mismatch_portable(tmp_path: Path):
    proj_dir = tmp_path / "PlainDirProj"
    pro = _create_base_project(proj_dir, "PlainDirProj")
    out_dir = tmp_path / "PlainDirProj_Portable"

    session = analyze_project_dependencies(pro)
    try:
        fp_deps = [d for d in session.bundle.dependencies if d.kind == DependencyKind.FOOTPRINT]
        assert len(fp_deps) == 1
        assert fp_deps[0].state == DependencyState.RESOLVED
        assert fp_deps[0].resolved_path is not None and fp_deps[0].resolved_path.name == "CustomFP.kicad_mod"

        # Page layout .kicad_wks should be included automatically
        assert any(it.relative_path == "sheet.kicad_wks" and it.include_in_export for it in session.bundle.discovered.inventory)

        outcome = execute_export(
            session,
            ExportConfig(mode=ExportMode.COMPLETE_PORTABLE, destination_dir=out_dir, create_zip=False),
            cli=_FakeCLI(),
        )
        assert outcome.status == PortabilityStatus.PORTABLE
        exported_fp = out_dir / "Libraries" / "Footprints" / "Libraries.pretty" / "CustomFP.kicad_mod"
        assert exported_fp.is_file()
        assert (out_dir / "sheet.kicad_wks").is_file()
    finally:
        session.cleanup()


def test_unused_3d_model_strips_ref_and_ignored_becomes_warning(tmp_path: Path):
    # Case 1: Missing 3D model marked intentionally unused -> stripped from PCB/mod -> Portable!
    proj_dir = tmp_path / "ModelUnused"
    missing_ref = "${KICAD9_3DMODEL_DIR}/Connector_JST.3dshapes/Missing_AM.step"
    pro = _create_base_project(proj_dir, "ModelUnused", model_ref=missing_ref)

    session = analyze_project_dependencies(pro)
    try:
        m3d_issues = [i for i in session.bundle.issues if i.category == IssueCategory.MODELS_3D]
        assert len(m3d_issues) == 1
        mark_dependency_unused(session.bundle, m3d_issues[0].issue_id, reason="Not fitted in mechanical enclosure")

        out_dir = tmp_path / "ModelUnused_Portable"
        outcome = execute_export(
            session,
            ExportConfig(mode=ExportMode.COMPLETE_PORTABLE, destination_dir=out_dir, create_zip=False),
            cli=_FakeCLI(),
        )
        assert outcome.status == PortabilityStatus.PORTABLE
        exported_pcb = (out_dir / "ModelUnused.kicad_pcb").read_text(encoding="utf-8")
        assert "${KICAD9_3DMODEL_DIR}" not in exported_pcb
        exported_mod = (out_dir / "Libraries" / "Footprints" / "Libraries.pretty" / "CustomFP.kicad_mod").read_text(encoding="utf-8")
        assert "${KICAD9_3DMODEL_DIR}" not in exported_mod
    finally:
        session.cleanup()

    # Case 2: Ignored missing 3D model with reason -> Warning, NOT Failed -> Portable with warnings
    proj_dir2 = tmp_path / "ModelIgnored"
    pro2 = _create_base_project(proj_dir2, "ModelIgnored", model_ref=missing_ref)
    session2 = analyze_project_dependencies(pro2)
    try:
        m3d_issues2 = [i for i in session2.bundle.issues if i.category == IssueCategory.MODELS_3D]
        ignore_issue_with_reason(session2.bundle, m3d_issues2[0].issue_id, reason="Reviewed OK without STEP")
        out_dir2 = tmp_path / "ModelIgnored_Portable"
        cfg2 = ExportConfig(
            mode=ExportMode.COMPLETE_PORTABLE,
            destination_dir=out_dir2,
            create_zip=False,
            allow_partial_export=False,
        )
        assert session2.preview(cfg2).expected_status == PortabilityStatus.PORTABLE_WITH_WARNINGS
        outcome2 = execute_export(
            session2,
            cfg2,
            cli=_FakeCLI(),
        )
        assert outcome2.status == PortabilityStatus.PORTABLE_WITH_WARNINGS
        path_check = next(c for c in outcome2.checks if "leaked external" in c.name)
        assert path_check.state == CheckState.WARNING
    finally:
        session2.cleanup()


def test_bare_datasheets_and_version_noise_suppressed(tmp_path: Path):
    proj_dir = tmp_path / "MetaClean"
    extra_props = (
        '\t\t(property "Datasheet" "35YXJ100M6.3X11" (at 0 0 0) (effects (font (size 1.27 1.27))))\n'
        '\t\t(property "Datasheet" "SRP7028A-6R8M" (at 0 0 0) (effects (font (size 1.27 1.27))))\n'
        '\t\t(property "Datasheet" "docs/actual_missing.pdf" (at 0 0 0) (effects (font (size 1.27 1.27))))'
    )
    pro = _create_base_project(proj_dir, "MetaClean", extra_props=extra_props)

    session = analyze_project_dependencies(pro)
    try:
        doc_deps = [d for d in session.bundle.dependencies if d.kind == DependencyKind.DATASHEET]
        assert [d.identifier for d in doc_deps] == ["docs/actual_missing.pdf"]
        assert "3" not in session.bundle.discovered.detected_file_versions
        assert "7" not in session.bundle.discovered.detected_file_versions
        ver_issues = [i for i in session.bundle.issues if i.category == IssueCategory.KICAD_VERSION]
        assert ver_issues == []
    finally:
        session.cleanup()


def test_multi_unit_and_non_board_symbols_and_reconstructed_footprint(tmp_path: Path):
    proj_dir = tmp_path / "MultiUnit"
    proj_dir.mkdir(parents=True)
    pro = proj_dir / "MultiUnit.kicad_pro"
    pro.write_text('{"meta": {"version": 3}}', encoding="utf-8")
    sch = proj_dir / "MultiUnit.kicad_sch"
    sch.write_text(
        """(kicad_sch
\t(version 20231120)
\t(generator "eeschema")
\t(symbol
\t\t(lib_id "Custom:DualOpAmp")
\t\t(at 20 20 0)
\t\t(unit 1)
\t\t(on_board yes)
\t\t(property "Reference" "U1" (at 20 18 0) (effects (font (size 1.27 1.27))))
\t\t(property "Value" "LM358" (at 20 22 0) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "Package_SO:SOIC-8" (at 20 24 0) (effects (font (size 1.27 1.27))))
\t)
\t(symbol
\t\t(lib_id "Custom:DualOpAmp")
\t\t(at 40 20 0)
\t\t(unit 2)
\t\t(on_board yes)
\t\t(property "Reference" "U1" (at 40 18 0) (effects (font (size 1.27 1.27))))
\t\t(property "Value" "LM358" (at 40 22 0) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "Package_SO:SOIC-8" (at 40 24 0) (effects (font (size 1.27 1.27))))
\t)
\t(symbol
\t\t(lib_id "Mechanical:Logo")
\t\t(at 60 20 0)
\t\t(unit 1)
\t\t(on_board no)
\t\t(property "Reference" "G1" (at 60 18 0) (effects (font (size 1.27 1.27))))
\t\t(property "Value" "Logo" (at 60 22 0) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "" (at 60 24 0) (effects (font (size 1.27 1.27))))
\t)
)
""",
        encoding="utf-8",
    )

    db = Database(tmp_path / "kes.db")
    db.migrate()
    svc = SchematicService(db)
    review = svc.review_project(load_project(pro))
    assert review.duplicate_refs == []
    assert review.missing_footprints == []

    # Reconstructed footprint from board B.Cu rotated 90 deg normalizes to F.Cu & 0 deg
    pcb_path = tmp_path / "board.kicad_pcb"
    _write_minimal_pcb(pcb_path, "Custom:BoardFP", "BoardFP", on_back=True)
    pcb_tree = parse_sexpr(pcb_path.read_text(encoding="utf-8"))
    fp_node = next(n for n in pcb_tree[1:] if isinstance(n, list) and n and n[0] == "footprint")
    mod_txt = _reconstruct_kicad_mod_from_board_ast(fp_node, "BoardFP")
    assert '(layer "F.Cu")' in mod_txt
    assert '(layer "F.SilkS")' in mod_txt
    assert '"REF**"' in mod_txt
    assert '(at -1 0 0)' in mod_txt


def test_overwrite_nesting_guards_and_unified_reports(tmp_path: Path):
    _qt_app()
    proj_dir = tmp_path / "OverwriteProj"
    pro = _create_base_project(proj_dir, "OverwriteProj")

    ctx = ApplicationContext(
        settings=SettingsManager(tmp_path / "settings.json"),
        database=Database(tmp_path / "kes.db"),
    )
    ctx.open_project(pro)

    session = analyze_project_dependencies(pro)
    try:
        # Nesting inside source project must be rejected
        with pytest.raises(KESError, match="inside or contain"):
            execute_export(
                session,
                ExportConfig(mode=ExportMode.COMPLETE_PORTABLE, destination_dir=proj_dir / "nested", create_zip=False),
            )

        out_dir = tmp_path / "OverwriteProj_Portable"
        cfg = ExportConfig(mode=ExportMode.COMPLETE_PORTABLE, destination_dir=out_dir, create_zip=False)
        execute_export(session, cfg, cli=_FakeCLI(), db=ctx.db, overwrite=False)
        assert session.preview(cfg).resolved_count >= 2

        # Second export without overwrite=True must raise KESError
        with pytest.raises(KESError, match="already exists"):
            execute_export(session, cfg, cli=_FakeCLI(), db=ctx.db, overwrite=False)

        # With overwrite=True it succeeds cleanly
        outcome = execute_export(session, cfg, cli=_FakeCLI(), db=ctx.db, overwrite=True)
        assert outcome.status == PortabilityStatus.PORTABLE
        assert session.preview(cfg).resolved_count >= 2
    finally:
        session.cleanup()

    # Also insert a legacy PortableExportRecord with no matching ValidationReport
    with ctx.db.session() as s:
        s.add(
            PortableExportRecord(
                project_name="LegacyProj",
                export_mode="complete_portable_project",
                portability_status="Portable",
                export_dir=str(tmp_path / "Legacy_Portable"),
                zip_path=None,
                manifest_path=str(tmp_path / "Legacy_Portable" / "Reports" / "export_manifest.json"),
            )
        )

    page = ReportsPage(ctx)
    types = [page.type_combo.itemText(i) for i in range(page.type_combo.count())]
    assert "portable_export" in types
    page.type_combo.setCurrentText("portable_export")
    page.refresh()
    # Both ValidationReport rows for OverwriteProj and legacy PortableExportRecord appear without duplicating OverwriteProj
    project_col = [page.table.item(r, 1).text() for r in range(page.table.rowCount())]
    assert "LegacyProj" in project_col
    assert project_col.count("OverwriteProj") == 2


def test_isolated_kicad_cli_checks_creates_svg_dirs_before_invocation(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "Test.kicad_pro").write_text('{"meta": {"version": 3}}', encoding="utf-8")
    (pkg / "Test.kicad_sch").write_text('(kicad_sch (version 20231120) (generator "eeschema"))', encoding="utf-8")
    _write_minimal_sym_lib(pkg / "Libraries" / "Symbols" / "Custom.kicad_sym", "MyRes")
    _write_minimal_mod(pkg / "Libraries" / "Footprints" / "Custom.pretty" / "MyFP.kicad_mod", "MyFP")

    fake_cli = _FakeCLI()
    checks = run_isolated_kicad_checks(pkg, "Test", ExportMode.COMPLETE_PORTABLE, cli=fake_cli)
    assert fake_cli.saw_sym_dir_existed == [True]
    assert fake_cli.saw_fp_dir_existed == [True]
    assert checks[0].state == CheckState.PASSED
    assert checks[1].state == CheckState.PASSED
    assert checks[2].state == CheckState.NOT_TESTED


def test_include_all_inventory_and_available_libraries_ui_and_export(tmp_path: Path):
    _qt_app()
    proj_dir = tmp_path / "IncAllProj"
    pro = _create_base_project(proj_dir, "IncAllProj")
    # Add Optional (3D model), Unrelated (fabrication config, fp-info-cache), and extra unused library
    (proj_dir / "3D Modal").mkdir()
    (proj_dir / "3D Modal" / "part.step").write_text("ISO-10303-21;\n", encoding="utf-8")
    (proj_dir / "fabrication-toolkit-options.json").write_text('{"bom": true}', encoding="utf-8")
    (proj_dir / "fp-info-cache").write_text("cache", encoding="utf-8")
    _write_minimal_sym_lib(proj_dir / "libs" / "BonusLib.kicad_sym", "BonusSym")
    (proj_dir / "sym-lib-table").write_text(
        '(sym_lib_table (version 7)\n'
        '  (lib (name "CustomSym")(type "KiCad")(uri "${KIPRJMOD}/libs/CustomSym.kicad_sym")(options "")(descr ""))\n'
        '  (lib (name "BonusLib")(type "KiCad")(uri "${KIPRJMOD}/libs/BonusLib.kicad_sym")(options "")(descr ""))\n'
        ')\n',
        encoding="utf-8",
    )

    ctx = ApplicationContext(
        settings=SettingsManager(tmp_path / "settings.json"),
        database=Database(tmp_path / "kes.db"),
    )
    page = PortableExporterPage(ctx)
    page.run_analysis(pro)
    assert page.session is not None
    inv = page.session.bundle.discovered.inventory
    total = len(inv)
    assert total >= 10
    assert any(not it.include_in_export for it in inv)

    # 1. Include All button in Project Overview
    page.overview_sub.include_all_btn.click()
    assert page.overview_sub.include_all_chk.isChecked() is True
    assert page.overview_sub.inv_count_lbl.text() == f"Included: {total} / {total}"
    assert all(
        page.overview_sub.inv_table.item(r, 0).checkState() == Qt.CheckState.Checked
        for r in range(total)
    )
    assert f"Included project files:      {total}" in page.export_sub.preview_box.toPlainText()

    # 2. Include Project + Optional excludes Unrelated files (fabrication JSON, fp-info-cache)
    page.overview_sub.include_opt_btn.click()
    by_rel = {it.relative_path: it for it in inv}
    assert by_rel["3D Modal/part.step"].include_in_export is True
    assert by_rel["fabrication-toolkit-options.json"].include_in_export is False
    assert by_rel["fp-info-cache"].include_in_export is False

    # 3. Required Only excludes Optional extra 3D file too
    page.overview_sub.include_req_btn.click()
    assert by_rel["3D Modal/part.step"].include_in_export is False
    assert by_rel["IncAllProj.kicad_pro"].include_in_export is True

    # 4. Dependencies & Libraries tab Include All / Clear All
    page.deps_sub.avail_include_all_btn.click()
    assert page.deps_sub.avail_include_all_chk.isChecked() is True
    assert "BonusLib" in page.deps_sub.selected_available_nicknames()
    page.deps_sub.avail_clear_btn.click()
    assert page.deps_sub.avail_include_all_chk.isChecked() is False
    assert page.deps_sub.selected_available_nicknames() == []

    # 5. Re-enable Include All on inventory and execute full export
    page.overview_sub.include_all_btn.click()
    out_dir = tmp_path / "IncAllProj_Portable"
    outcome = execute_export(
        page.session,
        ExportConfig(mode=ExportMode.COMPLETE_PORTABLE, destination_dir=out_dir, create_zip=False),
        cli=_FakeCLI(),
    )
    assert outcome.status == PortabilityStatus.PORTABLE
    assert (out_dir / "fabrication-toolkit-options.json").is_file()
    assert (out_dir / "fp-info-cache").is_file()
    assert (out_dir / "3D Modal" / "part.step").is_file()
    page.session.cleanup()
