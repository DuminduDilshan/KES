"""Step 3 (v1.3) unit tests: 7-tier resolution, (type "Table") includes, ambiguity, geometry & Mode B."""

from __future__ import annotations

import shutil

from modules.project_dependency_manager.analyzers.project_analyzer import discover_project
from modules.project_dependency_manager.models import (
    DependencyItem,
    DependencyKind,
    DependencyState,
    ExportMode,
)
from modules.project_dependency_manager.resolvers.footprint_resolver import (
    compare_footprint_candidate,
    resolve_footprints,
)
from modules.project_dependency_manager.resolvers.library_resolver import (
    build_library_index,
    scan_available_libraries,
)
from modules.project_dependency_manager.resolvers.model_resolver import resolve_models_and_docs
from modules.project_dependency_manager.resolvers.path_resolver import build_path_context
from modules.project_dependency_manager.resolvers.symbol_resolver import resolve_symbols
from tests.unit.test_component_manager import SAMPLE_MOD, SAMPLE_SYM


def test_tier_priority_table_includes_ambiguity_and_mode_b(tmp_path, fixtures_dir):
    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)

    # Tier 1 project-local library (2 symbols: ESP32-S3-MINI-1 used, ESP32-S3-MINI-1U unused)
    local_lib = proj_dir / "TestLib.kicad_sym"
    local_lib.write_text(SAMPLE_SYM, encoding="utf-8")

    # Tier 4 custom dir also has a `TestLib.kicad_sym` -> Tier 1 MUST win AND duplicate nickname noted!
    custom_dir = tmp_path / "custom_libs"
    custom_dir.mkdir()
    (custom_dir / "TestLib.kicad_sym").write_text(SAMPLE_SYM, encoding="utf-8")

    # Two different custom dirs both provide `AmbigLib.pretty/ESP32-S3-MINI-1.kicad_mod` at Tier 4 -> AMBIGUOUS!
    c1 = tmp_path / "c1" / "AmbigLib.pretty"
    c2 = tmp_path / "c2" / "AmbigLib.pretty"
    c1.mkdir(parents=True)
    c2.mkdir(parents=True)
    (c1 / "ESP32-S3-MINI-1.kicad_mod").write_text(SAMPLE_MOD, encoding="utf-8")
    (c2 / "ESP32-S3-MINI-1.kicad_mod").write_text(SAMPLE_MOD, encoding="utf-8")

    # Candidate 3D model in custom_libs (original path points to missing C:/OtherUser/ESP32-S3-MINI-1.step)
    (custom_dir / "ESP32-S3-MINI-1.step").write_text("ISO-10303-21;", encoding="utf-8")

    # Global table using KiCad 10 `(type "Table")` nested include
    gcfg = tmp_path / "kicad_cfg"
    gcfg.mkdir()
    nested_tbl = tmp_path / "nested_sym_table"
    nested_lib = tmp_path / "NestedLib.kicad_sym"
    nested_lib.write_text(SAMPLE_SYM, encoding="utf-8")
    nested_tbl.write_text(
        f'(sym_lib_table\n  (version 7)\n  (lib (name "Nested") (type "KiCad") (uri "{nested_lib.as_posix()}") (options "") (descr ""))\n)\n',
        encoding="utf-8",
    )
    (gcfg / "sym-lib-table").write_text(
        f'(sym_lib_table\n  (version 7)\n  (lib (name "Included") (type "Table") (uri "{nested_tbl.as_posix()}") (options "") (descr ""))\n)\n',
        encoding="utf-8",
    )

    disc = discover_project(proj_dir / "simple_project.kicad_pro")
    pctx = build_path_context(disc.root_dir, kicad_config_dir=gcfg, include_os_env=False)
    idx = build_library_index(
        disc,
        pctx,
        custom_library_dirs=[custom_dir, tmp_path / "c1", tmp_path / "c2"],
        kicad_config_dir=gcfg,
    )

    assert any(nick == "TestLib" for _, nick, _ in idx.duplicate_nicknames)
    assert idx.sym_by_nickname("Nested")  # recursive (type "Table") include worked!

    deps = [
        DependencyItem(
            key="symbol:TestLib:ESP32-S3-MINI-1",
            kind=DependencyKind.SYMBOL,
            identifier="TestLib:ESP32-S3-MINI-1",
            library_nickname="TestLib",
            item_name="ESP32-S3-MINI-1",
        ),
        DependencyItem(
            key="footprint:AmbigLib:ESP32-S3-MINI-1",
            kind=DependencyKind.FOOTPRINT,
            identifier="AmbigLib:ESP32-S3-MINI-1",
            library_nickname="AmbigLib",
            item_name="ESP32-S3-MINI-1",
        ),
        DependencyItem(
            key="model_3d:C:/OtherUser/ESP32-S3-MINI-1.step",
            kind=DependencyKind.MODEL_3D,
            identifier="C:/OtherUser/ESP32-S3-MINI-1.step",
            item_name="ESP32-S3-MINI-1.step",
        ),
        DependencyItem(
            key="model_3d:${BROKEN_ENV}/part.step",
            kind=DependencyKind.MODEL_3D,
            identifier="${BROKEN_ENV}/part.step",
            item_name="part.step",
        ),
    ]

    resolve_symbols(deps, idx)
    resolve_footprints(deps, idx)
    broken_vars = resolve_models_and_docs(deps, idx, pctx, ExportMode.COMPLETE_PORTABLE)

    # Tier 1 beat Tier 4
    assert deps[0].state == DependencyState.RESOLVED
    assert deps[0].resolved_path == local_lib.resolve()
    assert deps[0].resolution_method == "tier_1_project_dir"

    # Two Tier-4 footprint libraries with same nickname -> AMBIGUOUS
    assert deps[1].state == DependencyState.AMBIGUOUS
    assert len(deps[1].candidate_paths) == 2

    # Same-filename 3D model in another folder stays UNVERIFIED until user approves
    assert deps[2].state == DependencyState.UNVERIFIED
    assert deps[2].candidate_paths == [(custom_dir / "ESP32-S3-MINI-1.step").resolve()]

    # Broken environment variable captured
    assert broken_vars["model_3d:${BROKEN_ENV}/part.step"] == ["BROKEN_ENV"]

    # Mode B available library scan shows 1 used + 1 unused symbol in TestLib
    avail = {a.nickname: a for a in scan_available_libraries(idx, deps) if a.kind == "sym"}
    assert avail["TestLib"].used_item_names == ["ESP32-S3-MINI-1"]
    assert avail["TestLib"].unused_count == 1


def test_footprint_geometry_comparator(tmp_path):
    cand_ok = tmp_path / "ESP32-S3-MINI-1.kicad_mod"
    cand_ok.write_text(SAMPLE_MOD, encoding="utf-8")
    cand_bad = tmp_path / "WrongPads.kicad_mod"
    cand_bad.write_text(SAMPLE_MOD.replace('(pad "3"', '(pad "99"'), encoding="utf-8")

    dep = DependencyItem(
        key="footprint:X:ESP32-S3-MINI-1",
        kind=DependencyKind.FOOTPRINT,
        identifier="X:ESP32-S3-MINI-1",
        library_nickname="X",
        item_name="ESP32-S3-MINI-1",
        pad_count=3,
        pad_numbers=["1", "2", "3"],
    )
    assert compare_footprint_candidate(dep, cand_ok).geometry_compatible is True
    bad_cmp = compare_footprint_candidate(dep, cand_bad)
    assert bad_cmp.geometry_compatible is False
    assert bad_cmp.missing_pads == ["3"]
    assert bad_cmp.extra_pads == ["99"]
