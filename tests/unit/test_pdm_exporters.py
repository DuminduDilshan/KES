"""Step 7 (v1.7) unit tests: export preview, all 4 export modes & deterministic ZIP output."""

from __future__ import annotations

import shutil

import pytest

from core.exceptions import KESError
from modules.project_dependency_manager.analyzers.footprint_analyzer import extract_footprint_dependencies
from modules.project_dependency_manager.analyzers.model_analyzer import extract_model_and_doc_dependencies
from modules.project_dependency_manager.analyzers.pcb_analyzer import analyze_pcb
from modules.project_dependency_manager.analyzers.project_analyzer import discover_project
from modules.project_dependency_manager.analyzers.schematic_analyzer import analyze_schematics
from modules.project_dependency_manager.analyzers.symbol_analyzer import extract_symbol_dependencies
from modules.project_dependency_manager.exporters.library_exporter import stage_library_package_export
from modules.project_dependency_manager.exporters.project_exporter import (
    build_export_preview,
    stage_project_export,
)
from modules.project_dependency_manager.exporters.zip_exporter import create_deterministic_zip
from modules.project_dependency_manager.issue_engine.issue_classifier import classify_issues
from modules.project_dependency_manager.issue_engine.issue_detector import (
    RawDetectionInputs,
    detect_raw_issues,
)
from modules.project_dependency_manager.models import (
    AnalysisBundle,
    ExportConfig,
    ExportMode,
    PortabilityStatus,
)
from modules.project_dependency_manager.resolvers.footprint_resolver import resolve_footprints
from modules.project_dependency_manager.resolvers.library_resolver import (
    build_library_index,
    scan_available_libraries,
)
from modules.project_dependency_manager.resolvers.model_resolver import resolve_models_and_docs
from modules.project_dependency_manager.resolvers.path_resolver import build_path_context, sha256_of
from modules.project_dependency_manager.resolvers.symbol_resolver import resolve_symbols
from tests.unit.test_component_manager import SAMPLE_MOD, SAMPLE_SYM


def _make_bundle(tmp_path, fixtures_dir):
    proj_dir = tmp_path / "src_proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)
    ext = tmp_path / "ext"
    (ext / "TestLib.pretty").mkdir(parents=True)
    (ext / "TestLib.kicad_sym").write_text(SAMPLE_SYM, encoding="utf-8")
    (ext / "TestLib.pretty" / "ESP32-S3-MINI-1.kicad_mod").write_text(SAMPLE_MOD, encoding="utf-8")
    step = ext / "ESP32-S3-MINI-1.step"
    step.write_text("ISO-10303-21;", encoding="utf-8")

    # Unused second custom library available in custom_library_dirs (for Mode 2!)
    extra_sym = ext / "BonusLib.kicad_sym"
    extra_sym.write_text(SAMPLE_SYM, encoding="utf-8")

    (proj_dir / "simple_project.kicad_sch").write_text(
        """(kicad_sch
\t(version 20231120)
\t(generator "eeschema")
\t(uuid "7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01")
\t(lib_symbols)
\t(symbol
\t\t(lib_id "TestLib:ESP32-S3-MINI-1")
\t\t(at 101.6 101.6 0) (unit 1) (in_bom yes) (on_board yes)
\t\t(uuid "11111111-1111-4111-8111-111111111111")
\t\t(property "Reference" "U1" (at 0 0 0))
\t\t(property "Value" "ESP32-S3-MINI-1" (at 0 0 0))
\t\t(property "Footprint" "TestLib:ESP32-S3-MINI-1" (at 0 0 0))
\t)
)
""",
        encoding="utf-8",
    )
    pcb = proj_dir / "simple_project.kicad_pcb"
    ptxt = pcb.read_text(encoding="utf-8").rstrip()
    pcb.write_text(
        ptxt[:-1]
        + f'\n\t(footprint "TestLib:ESP32-S3-MINI-1" (layer "F.Cu") (at 120 115) '
        f'(property "Reference" "U1" (at 0 0 0) (layer "F.SilkS")) '
        f'(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu")) '
        f'(model "{step.as_posix()}" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0))))\n)\n',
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
    idx = build_library_index(disc, pctx, custom_library_dirs=[ext], enable_global_kicad=False)
    resolve_symbols(deps, idx)
    resolve_footprints(deps, idx)
    broken = resolve_models_and_docs(deps, idx, pctx)
    avail = scan_available_libraries(idx, deps)
    issues = classify_issues(
        detect_raw_issues(RawDetectionInputs(disc, sch, pcb_a, deps, avail, idx, broken, ExportMode.COMPLETE_PORTABLE)),
        ExportMode.COMPLETE_PORTABLE,
    )
    return AnalysisBundle(disc, deps, avail, issues, ExportMode.COMPLETE_PORTABLE), sch, pcb_a


def test_all_four_export_modes_and_deterministic_zip(tmp_path, fixtures_dir):
    bundle, sch, pcb_a = _make_bundle(tmp_path, fixtures_dir)

    # Mode 1: Complete Portable Project
    cfg1 = ExportConfig(mode=ExportMode.COMPLETE_PORTABLE)
    prev1 = build_export_preview(bundle, cfg1)
    assert prev1.blocking_issues == []
    assert prev1.planned_rewrites
    m1_dir = tmp_path / "m1"
    stage_project_export(bundle, sch, pcb_a, cfg1, m1_dir)
    assert (m1_dir / "simple_project.kicad_pro").is_file()
    assert (m1_dir / "Libraries" / "Symbols" / "TestLib.kicad_sym").is_file()
    assert not (m1_dir / "Libraries" / "Symbols" / "BonusLib.kicad_sym").exists()

    # Deterministic ZIP produces identical SHA-256 across repeated builds
    z1 = create_deterministic_zip(m1_dir, tmp_path / "z1.zip")
    z2 = create_deterministic_zip(m1_dir, tmp_path / "z2.zip")
    assert sha256_of(z1) == sha256_of(z2)

    # Mode 2: Project + Selected Available Libraries (includes unused BonusLib!)
    bundle2, sch2, pcb2 = _make_bundle(tmp_path / "r2", fixtures_dir)
    cfg2 = ExportConfig(mode=ExportMode.PROJECT_PLUS_AVAILABLE, selected_available_libraries=["BonusLib"])
    m2_dir = tmp_path / "m2"
    stage_project_export(bundle2, sch2, pcb2, cfg2, m2_dir)
    assert (m2_dir / "Libraries" / "Symbols" / "BonusLib.kicad_sym").is_file()

    # Mode 3: Project Files Only
    bundle3, sch3, pcb3 = _make_bundle(tmp_path / "r3", fixtures_dir)
    cfg3 = ExportConfig(mode=ExportMode.PROJECT_FILES_ONLY)
    prev3 = build_export_preview(bundle3, cfg3)
    assert prev3.expected_status == PortabilityStatus.PARTIAL_EXPORT
    m3_dir = tmp_path / "m3"
    stage_project_export(bundle3, sch3, pcb3, cfg3, m3_dir)
    assert (m3_dir / "simple_project.kicad_pro").is_file()
    assert not (m3_dir / "Libraries").exists()

    # Mode 4: Dependency Library Package (libraries only, no .kicad_pro/.kicad_sch/.kicad_pcb)
    bundle4, sch4, pcb4 = _make_bundle(tmp_path / "r4", fixtures_dir)
    cfg4 = ExportConfig(mode=ExportMode.DEPENDENCY_LIBRARY_PACKAGE)
    m4_dir = tmp_path / "m4"
    stage_library_package_export(bundle4, sch4, pcb4, cfg4, m4_dir)
    assert not (m4_dir / "simple_project.kicad_pro").exists()
    assert (m4_dir / "Libraries" / "Symbols" / "TestLib.kicad_sym").is_file()
    assert (m4_dir / "sym-lib-table").is_file()


def test_blocking_issue_blocks_unless_partial_explicitly_enabled(tmp_path, fixtures_dir):
    bundle, sch, pcb_a = _make_bundle(tmp_path, fixtures_dir)
    from modules.project_dependency_manager.models import IssueSeverity

    # Force an open Critical blocking issue
    bundle.issues[0].severity = IssueSeverity.CRITICAL
    bundle.issues[0].status = "open"
    with pytest.raises(KESError, match="Export blocked"):
        stage_project_export(bundle, sch, pcb_a, ExportConfig(allow_partial_export=False), tmp_path / "blocked")
    stage_project_export(bundle, sch, pcb_a, ExportConfig(allow_partial_export=True), tmp_path / "partial_ok")
    assert (tmp_path / "partial_ok" / "simple_project.kicad_pro").is_file()
