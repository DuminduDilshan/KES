"""Step 4 (v1.4) unit tests: 13-category issue detection, false-positive prevention, mode shifts & resolution audit."""

from __future__ import annotations

import shutil

import pytest
from sqlalchemy import select

from core.exceptions import KESError
from database.database import Database
from database.models import DependencyResolutionAudit
from modules.project_dependency_manager.analyzers.footprint_analyzer import extract_footprint_dependencies
from modules.project_dependency_manager.analyzers.model_analyzer import extract_model_and_doc_dependencies
from modules.project_dependency_manager.analyzers.pcb_analyzer import analyze_pcb
from modules.project_dependency_manager.analyzers.project_analyzer import discover_project
from modules.project_dependency_manager.analyzers.schematic_analyzer import analyze_schematics
from modules.project_dependency_manager.analyzers.symbol_analyzer import extract_symbol_dependencies
from modules.project_dependency_manager.issue_engine.issue_classifier import classify_issues
from modules.project_dependency_manager.issue_engine.issue_detector import (
    RawDetectionInputs,
    detect_raw_issues,
)
from modules.project_dependency_manager.issue_engine.issue_resolver import (
    approve_dependency_file,
    ignore_issue_with_reason,
)
from modules.project_dependency_manager.models import (
    AnalysisBundle,
    DependencyState,
    ExportMode,
    IssueCategory,
    IssueSeverity,
)
from modules.project_dependency_manager.resolvers.footprint_resolver import resolve_footprints
from modules.project_dependency_manager.resolvers.library_resolver import (
    build_library_index,
    scan_available_libraries,
)
from modules.project_dependency_manager.resolvers.model_resolver import resolve_models_and_docs
from modules.project_dependency_manager.resolvers.path_resolver import build_path_context
from modules.project_dependency_manager.resolvers.symbol_resolver import resolve_symbols
from tests.unit.test_component_manager import SAMPLE_MOD


def test_false_positives_mode_classification_and_resolution_audit(tmp_path, fixtures_dir):
    proj_dir = tmp_path / "p"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)

    # Schematic has:
    # - U1: embedded symbol (external lib absent -> MUST NOT be Critical!), missing footprint Custom:FP_MISSING
    # - R1: DNP component with missing footprint DNP_Lib:R_DNP -> MUST be LOW (not Critical!)
    # - TP1: intentionally blank footprint "" -> MEDIUM (not Critical!)
    (proj_dir / "simple_project.kicad_sch").write_text(
        """(kicad_sch
\t(version 20231120)
\t(generator "eeschema")
\t(uuid "7a3c1f2e-0d1b-4a55-9c3e-2f6b8d9e1a01")
\t(lib_symbols
\t\t(symbol "ExtOnly:U_Emb"
\t\t\t(property "Reference" "U" (at 0 0 0))
\t\t)
\t\t(symbol "Device:R"
\t\t\t(property "Reference" "R" (at 0 0 0))
\t\t)
\t)
\t(symbol
\t\t(lib_id "ExtOnly:U_Emb")
\t\t(at 100 100 0) (unit 1) (in_bom yes) (on_board yes)
\t\t(uuid "11111111-1111-4111-8111-111111111111")
\t\t(property "Reference" "U1" (at 0 0 0))
\t\t(property "Value" "MCU" (at 0 0 0))
\t\t(property "Footprint" "Custom:ESP32-S3-MINI-1" (at 0 0 0))
\t)
\t(symbol
\t\t(lib_id "Device:R")
\t\t(at 110 100 0) (unit 1) (in_bom yes) (on_board yes) (dnp yes)
\t\t(uuid "22222222-1111-4111-8111-111111111111")
\t\t(property "Reference" "R1" (at 0 0 0))
\t\t(property "Value" "10k" (at 0 0 0))
\t\t(property "Footprint" "DNP_Lib:R_DNP" (at 0 0 0))
\t)
\t(symbol
\t\t(lib_id "Device:R")
\t\t(at 120 100 0) (unit 1) (in_bom yes) (on_board yes)
\t\t(uuid "33333333-1111-4111-8111-111111111111")
\t\t(property "Reference" "TP1" (at 0 0 0))
\t\t(property "Value" "TestPoint" (at 0 0 0))
\t\t(property "Footprint" "" (at 0 0 0))
\t)
)
""",
        encoding="utf-8",
    )

    disc = discover_project(proj_dir / "simple_project.kicad_pro")
    sch = analyze_schematics(disc)
    pcb = analyze_pcb(disc)
    deps = (
        extract_symbol_dependencies(disc, sch)
        + extract_footprint_dependencies(disc, sch, pcb)
        + extract_model_and_doc_dependencies(disc, sch, pcb)
    )
    pctx = build_path_context(disc.root_dir, kicad_config_dir=tmp_path / "empty_cfg", include_os_env=False)
    idx = build_library_index(disc, pctx, enable_global_kicad=False)
    resolve_symbols(deps, idx)
    resolve_footprints(deps, idx)
    broken = resolve_models_and_docs(deps, idx, pctx)
    avail = scan_available_libraries(idx, deps)

    raw = detect_raw_issues(
        RawDetectionInputs(disc, sch, pcb, deps, avail, idx, broken, ExportMode.COMPLETE_PORTABLE)
    )
    classified = classify_issues(raw, ExportMode.COMPLETE_PORTABLE, has_board=True)

    # Embedded symbol ExtOnly:U_Emb is LOW (non-blocking), NOT Critical!
    emb_issues = [i for i in classified if i.dependency_key == "symbol:ExtOnly:U_Emb"]
    assert len(emb_issues) == 1 and emb_issues[0].severity == IssueSeverity.LOW
    assert emb_issues[0].blocks_export is False

    # DNP missing footprint is LOW (non-blocking)
    dnp_issues = [i for i in classified if i.dependency_key == "footprint:DNP_Lib:R_DNP"]
    assert len(dnp_issues) == 1 and dnp_issues[0].severity == IssueSeverity.LOW

    # Unassigned footprint on TP1 is MEDIUM (non-blocking)
    unass = [i for i in classified if i.category == IssueCategory.SYM_FP_ASSOC]
    assert len(unass) == 1 and unass[0].blocks_export is False

    # Missing active footprint Custom:ESP32-S3-MINI-1 IS Critical & blocking in Mode 1...
    crit_fp = next(i for i in classified if i.dependency_key == "footprint:Custom:ESP32-S3-MINI-1")
    assert crit_fp.severity == IssueSeverity.CRITICAL and crit_fp.blocks_export is True

    # ...and approving a valid .kicad_mod resolves the dependency, clears blocking, and writes DB audit!
    db = Database()
    db.migrate()
    bundle = AnalysisBundle(disc, deps, avail, classified, ExportMode.COMPLETE_PORTABLE)
    cand_mod = tmp_path / "ESP32-S3-MINI-1.kicad_mod"
    cand_mod.write_text(SAMPLE_MOD, encoding="utf-8")

    approve_dependency_file(bundle, crit_fp.issue_id, cand_mod, reason="Located vendor footprint", db=db)
    assert crit_fp.severity == IssueSeverity.RESOLVED and not crit_fp.blocks_export
    fp_dep = next(d for d in deps if d.key == "footprint:Custom:ESP32-S3-MINI-1")
    assert fp_dep.state == DependencyState.RESOLVED and fp_dep.user_approved_replacement is True

    # Ignore-with-reason requires a non-empty reason
    with pytest.raises(KESError):
        ignore_issue_with_reason(bundle, unass[0].issue_id, "", db=db)
    ignore_issue_with_reason(bundle, unass[0].issue_id, "Virtual test-point net node", db=db)
    assert unass[0].status == "ignored"

    with db.session() as s:
        audits = list(s.execute(select(DependencyResolutionAudit)).scalars().all())
    assert len(audits) == 2
    db.close()
