"""Mode 4 exporter: Dependency Library Package without project design files (§8)."""

from __future__ import annotations

from pathlib import Path

from core.exceptions import KESError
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
from modules.project_dependency_manager.exporters.project_exporter import build_export_preview
from modules.project_dependency_manager.models import (
    AnalysisBundle,
    DependencyKind,
    DependencyState,
    ExportConfig,
    PlannedPathRewrite,
)


def stage_library_package_export(
    bundle: AnalysisBundle,
    schematic: SchematicAnalysis,
    pcb: PCBAnalysis,
    config: ExportConfig,
    staging_root: Path,
) -> list[PlannedPathRewrite]:
    preview = build_export_preview(bundle, config)
    if preview.blocking_issues and not config.allow_partial_export:
        ids = ", ".join(i.issue_id for i in preview.blocking_issues[:6])
        raise KESError(f"Library package export blocked by unresolved issue(s): {ids}")

    staging_root.mkdir(parents=True, exist_ok=True)
    selected_avail = set(config.selected_available_libraries)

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
    doc_rewrites = collect_documentation(staging_root, bundle.dependencies)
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
