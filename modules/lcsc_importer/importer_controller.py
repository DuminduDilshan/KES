"""High-level orchestration controller for KES LCSC Component Importer (v2.1)."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select

from application.settings import AppSettings
from core.exceptions import KESError
from database.database import Database
from database.models import LCSCImportRecord
from integrations.kicad_cli import KiCadCLI
from modules.lcsc_importer.asset_scanner import scan_staged_assets
from modules.lcsc_importer.footprint_editor import rewrite_footprint_file
from modules.lcsc_importer.lcsc_backend import detect_backend, run_conversion, validate_lcsc_id
from modules.lcsc_importer.library_manager import install_component_atomic
from modules.lcsc_importer.model_path_manager import prepare_renamed_models
from modules.lcsc_importer.models import (
    BackendInfo,
    BackendRunResult,
    ImportSummary,
    ImportTarget,
    NamingConfig,
    StagedAssets,
    ValidationReport,
)
from modules.lcsc_importer.staging_manager import (
    StagingWorkspace,
    cleanup_stale_workspaces,
    create_staging_workspace,
)
from modules.lcsc_importer.symbol_editor import rewrite_symbol_library
from modules.lcsc_importer.validation_engine import validate_staged_import


@dataclass
class PreparedStaging:
    prepared_sym: Path | None
    prepared_fp: Path | None
    prepared_models: list[Path]


class LCSCImporterController:
    """Coordinates retrieval, preview preparation, validation & installation."""

    def __init__(self, db: Database, settings: AppSettings, cli: KiCadCLI | None = None):
        self.db = db
        self.settings = settings
        self.cli = cli
        self._workspace: StagingWorkspace | None = None
        cleanup_stale_workspaces()

    def probe_backend(self) -> BackendInfo:
        return detect_backend(self.settings.easyeda2kicad_path)

    def cleanup_session(self) -> None:
        if self._workspace is not None:
            self._workspace.cleanup()
            self._workspace = None

    def retrieve_component(self, raw_lcsc_id: str, include_svg: bool = True) -> tuple[StagedAssets, BackendRunResult]:
        lcsc_id = validate_lcsc_id(raw_lcsc_id)
        backend = self.probe_backend()
        if not backend.available:
            raise KESError(backend.error)

        self.cleanup_session()
        ws = create_staging_workspace(lcsc_id)
        self._workspace = ws

        run_res = run_conversion(lcsc_id, ws.raw_dir, backend, include_svg=include_svg)
        logs = "\n".join(
            part
            for part in (
                f"$ {' '.join(run_res.command)}",
                f"Duration: {run_res.duration_seconds:.2f}s | Exit code: {run_res.returncode}",
                run_res.stdout.strip(),
                run_res.stderr.strip(),
            )
            if part
        )
        if not run_res.ok:
            raise KESError(run_res.error_message)

        assets = scan_staged_assets(
            lcsc_id,
            ws.raw_dir,
            backend_version=backend.version,
            raw_logs=logs,
        )
        return assets, run_res

    def prepare_and_validate(
        self,
        assets: StagedAssets,
        config: NamingConfig,
        target: ImportTarget,
    ) -> tuple[ValidationReport, PreparedStaging]:
        if self._workspace is not None:
            prep_root = self._workspace.prepared_dir
        else:
            prep_root = assets.staging_dir.parent / "prepared"
        if prep_root.exists():
            shutil.rmtree(prep_root, ignore_errors=True)
        prep_root.mkdir(parents=True, exist_ok=True)

        models, ref_by_ext, all_refs = prepare_renamed_models(
            assets.model_files, prep_root / "3d", config.model_base_name or "model", target.scope
        )
        prep_sym: Path | None = None
        if assets.symbol_file is not None and config.library_nickname.strip() and config.symbol_name.strip():
            safe_lib = "".join(ch for ch in config.library_nickname.strip() if ch not in '/\\:*?"<>|') or "lib"
            prep_sym = prep_root / f"{safe_lib}.kicad_sym"
            try:
                rewrite_symbol_library(assets.symbol_file, prep_sym, config, assets.original_symbol_name)
            except KESError:
                prep_sym = None

        prep_fp: Path | None = None
        if assets.footprint_file is not None and config.footprint_name.strip():
            safe_fp = "".join(ch for ch in config.footprint_name.strip() if ch not in '/\\:*?"<>|') or "fp"
            prep_fp = prep_root / f"{safe_fp}.kicad_mod"
            try:
                rewrite_footprint_file(
                    assets.footprint_file,
                    prep_fp,
                    config,
                    ref_by_ext,
                    all_refs,
                    strip_missing_models=target.allow_without_3d and not models,
                )
            except KESError:
                prep_fp = None

        report = validate_staged_import(
            assets,
            prep_sym,
            prep_fp,
            models,
            config,
            target,
            cli=self.cli,
        )
        return report, PreparedStaging(prepared_sym=prep_sym, prepared_fp=prep_fp, prepared_models=models)

    def install(
        self,
        prepared: PreparedStaging,
        assets: StagedAssets,
        config: NamingConfig,
        target: ImportTarget,
        validation: ValidationReport,
    ) -> ImportSummary:
        if prepared.prepared_sym is None or prepared.prepared_fp is None:
            raise KESError("Prepared symbol or footprint is missing; run Validate first.")
        return install_component_atomic(
            prepared.prepared_sym,
            prepared.prepared_fp,
            prepared.prepared_models,
            config,
            target,
            validation,
            assets,
            db=self.db,
        )

    def list_recent_imports(self, limit: int = 100) -> list[LCSCImportRecord]:
        with self.db.session() as s:
            stmt = select(LCSCImportRecord).order_by(LCSCImportRecord.id.desc()).limit(limit)
            return list(s.execute(stmt).scalars().all())
