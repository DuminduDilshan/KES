"""Modes 1, 2 & 3 portable project exporter & pre-export preview builder (§8 & §10)."""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

from core.exceptions import KESError
from integrations.kicad_library_parser import parse_footprint_file
from modules.project_dependency_manager.analyzers.pcb_analyzer import PCBAnalysis
from modules.project_dependency_manager.analyzers.schematic_analyzer import SchematicAnalysis
from modules.project_dependency_manager.collectors.documentation_collector import collect_documentation
from modules.project_dependency_manager.collectors.footprint_collector import collect_footprints
from modules.project_dependency_manager.collectors.model_collector import collect_models
from modules.project_dependency_manager.collectors.symbol_collector import collect_symbols
from modules.project_dependency_manager.exporters.portable_path_rewriter import (
    rewrite_portable_paths,
    write_portable_library_tables,
)
from modules.project_dependency_manager.issue_engine.issue_classifier import classify_issues
from modules.project_dependency_manager.models import (
    AnalysisBundle,
    DependencyKind,
    DependencyState,
    ExportConfig,
    ExportMode,
    ExportPreview,
    IssueSeverity,
    PlannedPathRewrite,
    PortabilityStatus,
)


def build_export_preview(bundle: AnalysisBundle, config: ExportConfig) -> ExportPreview:
    disc = bundle.discovered
    classify_issues(bundle.issues, config.mode, has_board=disc.board_file is not None)

    included: list[str] = []
    excluded: list[str] = []
    size_est = 0

    for item in disc.inventory:
        if config.mode == ExportMode.DEPENDENCY_LIBRARY_PACKAGE:
            excluded.append(item.relative_path)
            continue
        if config.mode in (ExportMode.COMPLETE_PORTABLE, ExportMode.PROJECT_PLUS_AVAILABLE) and item.file_type == "table":
            # Replaced by freshly generated portable tables
            included.append(item.relative_path + " (regenerated portable)")
            continue
        if item.include_in_export:
            included.append(item.relative_path)
            size_est += item.size_bytes
        else:
            excluded.append(item.relative_path)

    planned_libs: list[str] = []
    planned_rewrites: list[PlannedPathRewrite] = []
    resolved_cnt = emb_cnt = missing_cnt = unv_cnt = 0

    for dep in bundle.dependencies:
        if (
            config.mode != ExportMode.PROJECT_FILES_ONLY
            and dep.kind == DependencyKind.MODEL_3D
            and not dep.used
            and dep.state == DependencyState.NOT_REQUIRED
        ):
            planned_rewrites.append(
                PlannedPathRewrite(
                    target_file=dep.referencing_files[0] if dep.referencing_files else "",
                    dependency_key=dep.key,
                    original_ref=dep.identifier,
                    new_ref="(removed: marked unused)",
                )
            )
            continue
        if not dep.export_selected:
            continue
        if dep.state in (DependencyState.RESOLVED, DependencyState.COLLECTED):
            resolved_cnt += 1
            if dep.resolved_path and dep.resolved_path.is_file():
                size_est += dep.resolved_path.stat().st_size
        elif dep.state == DependencyState.EMBEDDED:
            emb_cnt += 1
        elif dep.state == DependencyState.MISSING:
            missing_cnt += 1
        elif dep.state in (DependencyState.AMBIGUOUS, DependencyState.UNVERIFIED):
            unv_cnt += 1

        if config.mode == ExportMode.PROJECT_FILES_ONLY:
            continue

        if dep.kind == DependencyKind.SYMBOL and dep.state in (
            DependencyState.RESOLVED,
            DependencyState.EMBEDDED,
            DependencyState.COLLECTED,
        ):
            lib_rel = f"Libraries/Symbols/{dep.library_nickname or 'Project_Symbols'}.kicad_sym"
            if lib_rel not in planned_libs:
                planned_libs.append(lib_rel)
        elif dep.kind == DependencyKind.FOOTPRINT and dep.state in (
            DependencyState.RESOLVED,
            DependencyState.EMBEDDED,
            DependencyState.COLLECTED,
        ):
            fp_rel = f"Libraries/Footprints/{dep.library_nickname or 'Project_Footprints'}.pretty/{dep.item_name}.kicad_mod"
            if fp_rel not in planned_libs:
                planned_libs.append(fp_rel)
        elif dep.kind == DependencyKind.MODEL_3D and dep.state in (DependencyState.RESOLVED, DependencyState.COLLECTED):
            m_rel = f"Libraries/3D_Models/{dep.item_name}"
            if m_rel not in planned_libs:
                planned_libs.append(m_rel)
            new_ref = f"${{KIPRJMOD}}/{m_rel}"
            if dep.identifier != new_ref:
                planned_rewrites.append(
                    PlannedPathRewrite(
                        target_file=dep.referencing_files[0] if dep.referencing_files else "",
                        dependency_key=dep.key,
                        original_ref=dep.identifier,
                        new_ref=new_ref,
                    )
                )
        elif dep.kind == DependencyKind.DATASHEET and dep.state in (DependencyState.RESOLVED, DependencyState.COLLECTED):
            d_rel = f"Datasheets/{dep.item_name}"
            if d_rel not in planned_libs:
                planned_libs.append(d_rel)
            new_ref = f"${{KIPRJMOD}}/{d_rel}"
            if dep.identifier != new_ref:
                planned_rewrites.append(
                    PlannedPathRewrite(
                        target_file=dep.referencing_files[0] if dep.referencing_files else "",
                        dependency_key=dep.key,
                        original_ref=dep.identifier,
                        new_ref=new_ref,
                    )
                )

    blocking = [i for i in bundle.issues if i.blocks_export and i.status == "open"]
    has_warnings = any(
        i.severity in (IssueSeverity.HIGH, IssueSeverity.MEDIUM) and i.status == "open"
        for i in bundle.issues
    )
    ignored_dep_keys = {i.dependency_key for i in bundle.issues if i.status == "ignored" and i.dependency_key}
    unwaived_missing_cnt = sum(
        1
        for d in bundle.dependencies
        if d.export_selected and d.state == DependencyState.MISSING and d.key not in ignored_dep_keys
    )
    has_ignored = any(i.status == "ignored" for i in bundle.issues)

    if blocking and not config.allow_partial_export:
        expected = PortabilityStatus.EXPORT_BLOCKED
    elif blocking or config.mode == ExportMode.PROJECT_FILES_ONLY or unwaived_missing_cnt > 0:
        expected = PortabilityStatus.PARTIAL_EXPORT
    elif unv_cnt > 0 or has_warnings or has_ignored:
        expected = PortabilityStatus.PORTABLE_WITH_WARNINGS
    else:
        expected = PortabilityStatus.PORTABLE

    return ExportPreview(
        mode=config.mode,
        included_files=included,
        excluded_files=excluded,
        planned_library_files=planned_libs,
        planned_rewrites=planned_rewrites,
        estimated_size_bytes=size_est,
        resolved_count=resolved_cnt,
        embedded_reconstructed_count=emb_cnt,
        missing_count=missing_cnt,
        unverified_count=unv_cnt,
        blocking_issues=blocking,
        expected_status=expected,
    )


from modules.project_dependency_manager.resolvers.path_resolver import (
    PathResolutionContext,
    build_path_context,
    sha256_of,
)

def _collect_sibling_footprint_models(
    staging_root: Path,
    fp_dirs: dict[str, Path],
    model_rewrites: dict[str, str],
    pctx: PathResolutionContext,
) -> None:
    """Bundle & map 3D models referenced by unused sibling `.kicad_mod` files kept in full `.pretty` dirs."""
    models_dir = staging_root / "Libraries" / "3D_Models"
    existing_hashes: dict[Path, str] = {}
    if models_dir.is_dir():
        for existing in models_dir.iterdir():
            if existing.is_file():
                existing_hashes[existing] = sha256_of(existing)

    for pretty_dir in fp_dirs.values():
        if not pretty_dir.is_dir():
            continue
        for mod in sorted(pretty_dir.glob("*.kicad_mod")):
            try:
                parsed = parse_footprint_file(mod)
            except Exception:  # noqa: BLE001
                continue
            for raw_ref in parsed.models:
                if raw_ref in model_rewrites:
                    continue
                resolved, unresolved, _used_legacy = pctx.expand(raw_ref)
                if unresolved or resolved is None or not resolved.is_file() or resolved.stat().st_size == 0:
                    continue
                src_hash = sha256_of(resolved)
                models_dir.mkdir(parents=True, exist_ok=True)
                cand = models_dir / resolved.name
                idx = 2
                while cand in existing_hashes and existing_hashes[cand] != src_hash:
                    cand = models_dir / f"{resolved.stem}_{idx}{resolved.suffix}"
                    idx += 1
                if not cand.is_file():
                    shutil.copy2(resolved, cand)
                if sha256_of(cand) != src_hash:
                    continue
                existing_hashes[cand] = src_hash
                rel = cand.relative_to(staging_root).as_posix()
                model_rewrites[raw_ref] = f"${{KIPRJMOD}}/{rel}"


def _synthesize_minimal_kicad_pro(export_root: Path, project_name: str) -> Path:
    pro_path = export_root / f"{project_name}.kicad_pro"
    data = {
        "board": {"design_settings": {}},
        "meta": {"filename": pro_path.name, "version": 3},
        "net_settings": {
            "classes": [{"name": "Default", "clearance": 0.2, "track_width": 0.25}],
            "meta": {"version": 4},
        },
        "schematic": {},
        "sheets": [[str(uuid.uuid4()), "Root"]],
        "text_variables": {},
    }
    pro_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return pro_path


def stage_project_export(
    bundle: AnalysisBundle,
    schematic: SchematicAnalysis,
    pcb: PCBAnalysis,
    config: ExportConfig,
    staging_root: Path,
    path_context: PathResolutionContext | None = None,
) -> list[PlannedPathRewrite]:
    """Populate ``staging_root`` for Modes 1, 2 or 3. Never touches ``bundle.discovered.root_dir``."""
    disc = bundle.discovered
    preview = build_export_preview(bundle, config)
    if preview.blocking_issues and not config.allow_partial_export:
        ids = ", ".join(i.issue_id for i in preview.blocking_issues[:6])
        raise KESError(
            f"Export blocked by {len(preview.blocking_issues)} unresolved issue(s) ({ids}). "
            "Resolve them or enable partial export explicitly."
        )

    staging_root.mkdir(parents=True, exist_ok=True)
    regenerate_tables = config.mode in (
        ExportMode.COMPLETE_PORTABLE,
        ExportMode.PROJECT_PLUS_AVAILABLE,
    )

    # 1. Copy selected project files preserving relative layout (including hierarchical sheets!)
    for item in disc.inventory:
        if not item.include_in_export:
            continue
        if regenerate_tables and item.file_type == "table":
            continue
        if not item.path.is_file():
            raise KESError(f"Selected project file is unreadable: {item.path}")
        dest = staging_root / item.relative_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item.path, dest)

    # Ensure standalone schematic/PCB exports still get a valid `.kicad_pro` so KiCad opens full project
    if disc.project_file is None and regenerate_tables:
        _synthesize_minimal_kicad_pro(staging_root, disc.project_name)

    if config.mode == ExportMode.PROJECT_FILES_ONLY:
        return []

    selected_avail = (
        set(config.selected_available_libraries)
        if config.mode == ExportMode.PROJECT_PLUS_AVAILABLE
        else set()
    )

    # 2. Collect editable symbols, footprints, 3D models & documentation
    sym_libs = collect_symbols(
        staging_root,
        bundle.dependencies,
        schematic,
        available_libraries=bundle.available_libraries,
        bundle_standard_libs=config.bundle_standard_kicad_libs,
        keep_full_custom_libraries=config.keep_full_custom_libraries,
        selected_available_nicknames=selected_avail,
    )
    fp_dirs = collect_footprints(
        staging_root,
        bundle.dependencies,
        pcb,
        available_libraries=bundle.available_libraries,
        bundle_standard_libs=config.bundle_standard_kicad_libs,
        keep_full_custom_libraries=config.keep_full_custom_libraries,
        selected_available_nicknames=selected_avail,
    )
    model_rewrites = collect_models(
        staging_root,
        bundle.dependencies,
        bundle_standard_libs=config.bundle_standard_kicad_libs,
    )
    if config.keep_full_custom_libraries and fp_dirs:
        pctx = path_context or build_path_context(disc.root_dir, include_os_env=True)
        _collect_sibling_footprint_models(staging_root, fp_dirs, model_rewrites, pctx)
    doc_rewrites = collect_documentation(staging_root, bundle.dependencies)

    # 3. Rewrite verified paths, remove unused 3D refs & generate `${KIPRJMOD}` library tables
    unused_models = {
        d.identifier
        for d in bundle.dependencies
        if d.kind == DependencyKind.MODEL_3D and not d.used and d.state == DependencyState.NOT_REQUIRED
    }
    applied = rewrite_portable_paths(
        staging_root, model_rewrites, doc_rewrites, unused_model_refs=unused_models
    )
    write_portable_library_tables(staging_root, sym_libs, fp_dirs)
    return applied
