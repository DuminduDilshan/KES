"""End-to-end processing pipeline for the KES Project Dependency Manager & Portable Exporter (§10 & §11)."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from sqlalchemy import select

from core import paths
from core.exceptions import KESError
from database.database import Database
from database.models import PortableExportRecord, Project, ValidationReport
from integrations.kicad_cli import KiCadCLI
from modules.project_dependency_manager.analyzers.footprint_analyzer import (
    extract_footprint_dependencies,
)
from modules.project_dependency_manager.analyzers.model_analyzer import (
    extract_model_and_doc_dependencies,
)
from modules.project_dependency_manager.analyzers.pcb_analyzer import PCBAnalysis, analyze_pcb
from modules.project_dependency_manager.analyzers.project_analyzer import discover_project
from modules.project_dependency_manager.analyzers.schematic_analyzer import (
    SchematicAnalysis,
    analyze_schematics,
)
from modules.project_dependency_manager.analyzers.symbol_analyzer import (
    extract_symbol_dependencies,
)
from modules.project_dependency_manager.exporters.library_exporter import (
    stage_library_package_export,
)
from modules.project_dependency_manager.exporters.project_exporter import (
    build_export_preview,
    stage_project_export,
)
from modules.project_dependency_manager.exporters.zip_exporter import (
    create_deterministic_zip,
    write_portable_readme,
)
from modules.project_dependency_manager.issue_engine.issue_classifier import classify_issues
from modules.project_dependency_manager.issue_engine.issue_detector import (
    RawDetectionInputs,
    detect_raw_issues,
)
from modules.project_dependency_manager.models import (
    AnalysisBundle,
    DependencyState,
    ExportConfig,
    ExportMode,
    ExportOutcome,
    ExportPreview,
    PortabilityStatus,
)
from modules.project_dependency_manager.reports.csv_report import write_issues_csv
from modules.project_dependency_manager.reports.html_report import write_html_report
from modules.project_dependency_manager.reports.json_report import write_json_reports
from modules.project_dependency_manager.resolvers.footprint_resolver import resolve_footprints
from modules.project_dependency_manager.resolvers.library_resolver import (
    build_library_index,
    scan_available_libraries,
)
from modules.project_dependency_manager.resolvers.model_resolver import (
    ensure_footprint_3d_dependencies,
    resolve_models_and_docs,
)
from modules.project_dependency_manager.resolvers.path_resolver import build_path_context
from modules.project_dependency_manager.resolvers.symbol_resolver import resolve_symbols
from modules.project_dependency_manager.validators.exported_project_validator import (
    validate_exported_package,
)


class PortablePipelineSession:
    """Holds the read-only analysis state for a discovered project."""

    def __init__(
        self,
        bundle: AnalysisBundle,
        schematic: SchematicAnalysis,
        pcb: PCBAnalysis,
        path_context=None,
    ):
        self.bundle = bundle
        self.schematic = schematic
        self.pcb = pcb
        self.path_context = path_context

    def preview(self, config: ExportConfig) -> ExportPreview:
        self.bundle.export_mode = config.mode
        return build_export_preview(self.bundle, config)

    def cleanup(self) -> None:
        self.bundle.discovered.cleanup_staging()


def analyze_project_dependencies(
    input_path: str | Path,
    export_mode: ExportMode = ExportMode.COMPLETE_PORTABLE,
    selected_project_file: str | Path | None = None,
    db: Database | None = None,
    cli: KiCadCLI | None = None,
    custom_library_dirs: list[Path] | None = None,
    extra_search_dirs: list[Path] | None = None,
    extra_env_vars: dict[str, str] | None = None,
    kicad_config_dir: Path | None = None,
    enable_global_kicad: bool = True,
) -> PortablePipelineSession:
    """Stages 1–7 of §10: Discover, Parse, Extract, Resolve, Scan Mode B, and Classify Issues."""
    disc = discover_project(input_path, selected_project_file=selected_project_file)
    sch = analyze_schematics(disc)
    pcb = analyze_pcb(disc)

    deps = (
        extract_symbol_dependencies(disc, sch)
        + extract_footprint_dependencies(disc, sch, pcb)
        + extract_model_and_doc_dependencies(disc, sch, pcb)
    )

    cli_path = cli.path if cli is not None else None
    kicad_ver = cli.version() if cli is not None else ""
    pctx = build_path_context(
        disc.root_dir,
        kicad_cli_path=cli_path,
        kicad_config_dir=kicad_config_dir,
        extra_env_vars=extra_env_vars,
    )
    index = build_library_index(
        disc,
        pctx,
        db=db,
        custom_library_dirs=custom_library_dirs,
        extra_search_dirs=extra_search_dirs,
        kicad_config_dir=kicad_config_dir,
        enable_global_kicad=enable_global_kicad,
    )

    resolve_symbols(deps, index)
    resolve_footprints(deps, index)
    ensure_footprint_3d_dependencies(deps)
    broken_vars = resolve_models_and_docs(deps, index, pctx, export_mode=export_mode)
    available = scan_available_libraries(index, deps)

    raw_issues = detect_raw_issues(
        RawDetectionInputs(
            discovered=disc,
            schematic=sch,
            pcb=pcb,
            dependencies=deps,
            available_libraries=available,
            index=index,
            broken_env_vars=broken_vars,
            export_mode=export_mode,
        )
    )
    issues = classify_issues(raw_issues, export_mode, has_board=disc.board_file is not None)

    bundle = AnalysisBundle(
        discovered=disc,
        dependencies=deps,
        available_libraries=available,
        issues=issues,
        export_mode=export_mode,
        kicad_version=kicad_ver,
        extra_search_dirs=list(extra_search_dirs or []),
    )
    return PortablePipelineSession(bundle, sch, pcb, path_context=pctx)


def execute_export(
    session: PortablePipelineSession,
    config: ExportConfig,
    cli: KiCadCLI | None = None,
    db: Database | None = None,
    overwrite: bool = False,
) -> ExportOutcome:
    """Stages 10–14 of §10: Collect in temp workspace, Rewrite, Validate, Report & Package."""
    if config.destination_dir is None:
        raise KESError("destination_dir is required in ExportConfig")

    bundle = session.bundle
    bundle.export_mode = config.mode
    dest_dir = Path(config.destination_dir).resolve()
    src_root = bundle.discovered.root_dir.resolve()
    if dest_dir == src_root or src_root in dest_dir.parents or dest_dir in src_root.parents:
        raise KESError("Export destination cannot be inside or contain the original source project directory")
    if dest_dir.exists() and any(dest_dir.iterdir()) and not overwrite:
        raise KESError(f"Export destination directory already exists and is non-empty: {dest_dir}")

    # Reset any prior collection fields when re-exporting on the same session
    for dep in bundle.dependencies:
        if dep.state == DependencyState.COLLECTED:
            dep.state = (
                DependencyState.RESOLVED
                if (dep.resolved_path is not None and dep.resolved_path.is_file())
                else DependencyState.EMBEDDED
            )
            dep.export_rel_path = ""
            dep.sha256 = ""
            dep.size_bytes = 0

    work_dir = paths.staging_dir() / f"pdm_export_{uuid.uuid4().hex[:8]}" / dest_dir.name
    try:
        if config.mode == ExportMode.DEPENDENCY_LIBRARY_PACKAGE:
            rewrites = stage_library_package_export(bundle, session.schematic, session.pcb, config, work_dir)
        else:
            rewrites = stage_project_export(
                bundle,
                session.schematic,
                session.pcb,
                config,
                work_dir,
                path_context=session.path_context,
            )

        status, checks = validate_exported_package(work_dir, bundle, config, cli=cli)

        reports_dir = work_dir / "Reports"
        manifest_path_tmp, json_rep_tmp, manifest_data = write_json_reports(
            reports_dir,
            bundle,
            config,
            status,
            checks,
            rewrites,
            write_detail_report=config.generate_json_report,
        )
        html_tmp = (
            write_html_report(reports_dir, bundle, config, status, checks)
            if config.generate_html_report
            else None
        )
        csv_tmp = write_issues_csv(reports_dir, bundle) if config.generate_csv_issues else None
        write_portable_readme(work_dir, bundle, config, status, checks)

        # Move verified package to final destination
        dest_dir.parent.mkdir(parents=True, exist_ok=True)
        if dest_dir.exists():
            if overwrite:
                shutil.rmtree(dest_dir)
            else:
                dest_dir.rmdir()
        shutil.move(str(work_dir), str(dest_dir))
    finally:
        shutil.rmtree(work_dir.parent, ignore_errors=True)

    manifest_final = dest_dir / "Reports" / manifest_path_tmp.name
    json_final = (dest_dir / "Reports" / json_rep_tmp.name) if json_rep_tmp else None
    html_final = (dest_dir / "Reports" / html_tmp.name) if html_tmp else None
    csv_final = (dest_dir / "Reports" / csv_tmp.name) if csv_tmp else None
    readme_final = dest_dir / "README.md"

    zip_final: Path | None = None
    if config.create_zip:
        zip_final = create_deterministic_zip(dest_dir, dest_dir.with_suffix(".zip"))

    if db is not None:
        with db.session() as s:
            s.add(
                PortableExportRecord(
                    project_name=bundle.discovered.project_name,
                    export_mode=config.mode.value,
                    portability_status=status.value,
                    export_dir=str(dest_dir),
                    zip_path=str(zip_final) if zip_final else None,
                    manifest_path=str(manifest_final),
                )
            )
            proj = None
            if bundle.discovered.project_file is not None:
                proj = s.execute(
                    select(Project).where(Project.project_file == str(bundle.discovered.project_file))
                ).scalar_one_or_none()
            if proj is None:
                proj = s.execute(
                    select(Project).where(Project.name == bundle.discovered.project_name)
                ).scalars().first()
            if proj is not None:
                if status == PortabilityStatus.EXPORT_BLOCKED:
                    rep_status = "failed"
                elif status in (PortabilityStatus.PORTABLE_WITH_WARNINGS, PortabilityStatus.PARTIAL_EXPORT):
                    rep_status = "warnings"
                else:
                    rep_status = "ok"
                s.add(
                    ValidationReport(
                        project_id=proj.id,
                        report_type="portable_export",
                        status=rep_status,
                        summary=f"{config.mode.value} — {status.value} ({dest_dir.name})",
                        report_path=str(html_final or manifest_final),
                    )
                )

    return ExportOutcome(
        export_dir=dest_dir,
        zip_path=zip_final,
        manifest_path=manifest_final,
        html_report_path=html_final,
        json_report_path=json_final,
        csv_issues_path=csv_final,
        readme_path=readme_final,
        status=status,
        checks=checks,
        manifest_data=manifest_data,
    )
