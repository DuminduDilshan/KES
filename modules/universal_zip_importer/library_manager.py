"""Transactional KiCad library installer & table updater for Universal ZIP imports."""

from __future__ import annotations

import shutil
from pathlib import Path

from core.exceptions import KESError
from database.database import Database
from integrations.kicad_library_parser import (
    ParsedFootprint,
    ParsedSymbol,
    parse_footprint_file,
    parse_symbol_library,
)
from integrations.library_tables import LibraryEntry, register_libraries, restore_table_backup
from modules.lcsc_importer.kicad_env_manager import ensure_kicad_env_var, restore_kicad_common
from modules.lcsc_importer.library_manager import merge_symbol_into_library
from modules.lcsc_importer.model_path_manager import GLOBAL_3D_ENV_VAR
from modules.universal_zip_importer.manifest_manager import _sha256_file, record_zip_import_in_db, write_zip_manifest
from modules.universal_zip_importer.model_manager import zip_model_ref
from modules.universal_zip_importer.models import (
    CollisionAction,
    CompatibilityReport,
    ComponentSelection,
    ConversionAction,
    ImportScope,
    ValidationLevel,
    ZipImportSummary,
    ZipImportTarget,
    ZipNamingConfig,
    ZipValidationReport,
)
from modules.universal_zip_importer.naming_manager import (
    ZipDestinationLayout,
    resolve_zip_destination_layout,
)


def install_zip_component_atomic(
    source_zip: Path,
    archive_sha256: str,
    selection: ComponentSelection,
    prepared_sym: Path | None,
    prepared_fp: Path | None,
    prepared_models: list[Path],
    config: ZipNamingConfig,
    target: ZipImportTarget,
    compatibility: CompatibilityReport,
    conversions: list[ConversionAction],
    validation: ZipValidationReport,
    db: Database | None = None,
) -> ZipImportSummary:
    """Install selected symbol/footprint/3D/datasheet atomically with full rollback."""
    if not validation.can_import:
        errs = "; ".join(i.message for i in validation.issues if i.level == ValidationLevel.ERROR)
        raise KESError(f"Validation failed — cannot import: {errs}")

    overwrite = target.collision_action == CollisionAction.OVERWRITE
    layout: ZipDestinationLayout = resolve_zip_destination_layout(config, target, selection)

    file_backups: list[tuple[Path, bytes | None]] = []
    sym_tbl_backup: tuple[Path, Path | None, bool] | None = None
    fp_tbl_backup: tuple[Path, Path | None, bool] | None = None
    kcfg_backup: tuple[Path, Path | None, bool] | None = None

    def _snapshot(p: Path) -> None:
        if any(existing == p for existing, _ in file_backups):
            return
        file_backups.append((p, p.read_bytes() if p.is_file() else None))

    try:
        layout.library_root.mkdir(parents=True, exist_ok=True)
        if prepared_models:
            layout.model_dir.mkdir(parents=True, exist_ok=True)

        # 1. Global ${KES_3D_MODELS} env registration BEFORE committing global 3D paths
        registered_env: str | None = None
        if target.scope == ImportScope.GLOBAL and prepared_models and target.register_global_env_var:
            changed, bpath, cfg_file, existed = ensure_kicad_env_var(
                GLOBAL_3D_ENV_VAR,
                layout.model_dir,
                kicad_config_dir=layout.kicad_config_dir,
            )
            if changed:
                kcfg_backup = (cfg_file, bpath, existed)
            registered_env = f"{GLOBAL_3D_ENV_VAR}={layout.model_dir}"

        # 2. Symbol install
        sym_count = 0
        parsed_sym_final: ParsedSymbol | None = None
        if selection.symbol is not None and prepared_sym is not None and layout.symbol_lib_path is not None:
            _snapshot(layout.symbol_lib_path)
            sym_count = merge_symbol_into_library(
                layout.symbol_lib_path, prepared_sym, config.symbol_name, overwrite=overwrite
            )
            parsed_sym_final = next(
                (s for s in parse_symbol_library(layout.symbol_lib_path) if s.name == config.symbol_name),
                None,
            )

        # 3. Footprint install
        fp_count = 0
        parsed_fp_final: ParsedFootprint | None = None
        if (
            selection.footprint is not None
            and prepared_fp is not None
            and layout.footprint_lib_dir is not None
            and layout.footprint_file_path is not None
        ):
            layout.footprint_lib_dir.mkdir(parents=True, exist_ok=True)
            _snapshot(layout.footprint_file_path)
            if layout.footprint_file_path.exists() and not overwrite:
                raise KESError(f"Footprint file already exists: {layout.footprint_file_path.name}")
            tmp_fp = layout.footprint_file_path.with_suffix(".kicad_mod.tmp")
            shutil.copy2(prepared_fp, tmp_fp)
            parsed_fp_final = parse_footprint_file(tmp_fp)
            tmp_fp.replace(layout.footprint_file_path)
            fp_count = len(list(layout.footprint_lib_dir.glob("*.kicad_mod")))

        def _copy_or_reuse_identical(src: Path, dest: Path, label: str) -> None:
            _snapshot(dest)
            if dest.exists() and not overwrite:
                if _sha256_file(dest) == _sha256_file(src):
                    return
                raise KESError(f"{label} already exists: {dest.name}")
            shutil.copy2(src, dest)

        # 4. 3D model install
        final_models: list[Path] = []
        model_refs: list[str] = []
        for mdl in prepared_models:
            dest_m = layout.model_dir / mdl.name
            _copy_or_reuse_identical(mdl, dest_m, "3D model")
            final_models.append(dest_m)
            model_refs.append(zip_model_ref(dest_m.name, target.scope))

        # 5. Optional Datasheet PDF copy
        final_ds: Path | None = None
        if selection.datasheet is not None and layout.datasheet_path is not None:
            layout.datasheet_path.parent.mkdir(parents=True, exist_ok=True)
            _copy_or_reuse_identical(selection.datasheet, layout.datasheet_path, "Datasheet")
            final_ds = layout.datasheet_path

        # 6. Register libraries in sym-lib-table / fp-lib-table
        registered_tables: list[str] = []
        if target.register_tables:
            if layout.symbol_lib_path is not None:
                sym_existed = layout.sym_table_path.exists()
                added_sym, b_sym = register_libraries(
                    layout.sym_table_path,
                    "sym",
                    [LibraryEntry(config.symbol_library, "KiCad", layout.sym_table_uri, descr="KES ZIP Imported Symbols")],
                )
                if added_sym or not sym_existed:
                    sym_tbl_backup = (layout.sym_table_path, b_sym, sym_existed)
                if added_sym:
                    registered_tables.append(str(layout.sym_table_path))
            if layout.footprint_lib_dir is not None:
                fp_existed = layout.fp_table_path.exists()
                added_fp, b_fp = register_libraries(
                    layout.fp_table_path,
                    "fp",
                    [LibraryEntry(config.footprint_library, "KiCad", layout.fp_table_uri, descr="KES ZIP Imported Footprints")],
                )
                if added_fp or not fp_existed:
                    fp_tbl_backup = (layout.fp_table_path, b_fp, fp_existed)
                if added_fp:
                    registered_tables.append(str(layout.fp_table_path))

        # 7. Write JSON Manifest
        _snapshot(layout.manifest_path)
        write_zip_manifest(
            layout.manifest_path,
            source_zip=source_zip,
            archive_sha256=archive_sha256,
            selection=selection,
            config=config,
            layout=layout,
            compatibility=compatibility,
            conversions=conversions,
            validation=validation,
            final_models=final_models,
            final_datasheet=final_ds,
        )

        warnings = [i.message for i in validation.issues if i.level == ValidationLevel.WARNING]
        summary = ZipImportSummary(
            source_zip=source_zip,
            archive_sha256=archive_sha256,
            scope=target.scope,
            library_root=layout.library_root,
            symbol_lib_path=layout.symbol_lib_path,
            symbol_identifier=f"{config.symbol_library}:{config.symbol_name}" if layout.symbol_lib_path else "",
            footprint_lib_dir=layout.footprint_lib_dir,
            footprint_path=layout.footprint_file_path,
            footprint_identifier=f"{config.footprint_library}:{config.footprint_name}" if layout.footprint_file_path else "",
            model_paths=final_models,
            model_refs=model_refs,
            datasheet_path=final_ds,
            manifest_path=layout.manifest_path,
            registered_tables=registered_tables,
            registered_env_var=registered_env,
            warnings=warnings,
            manual_checks=list(validation.manual_checks),
        )

        # 8. Record in SQLite
        if db is not None:
            record_zip_import_in_db(
                db,
                summary=summary,
                config=config,
                compatibility=compatibility,
                conversions=conversions,
                parsed_sym=parsed_sym_final,
                parsed_fp=parsed_fp_final,
                sym_count=sym_count,
                fp_count=fp_count,
            )

        return summary

    except Exception as exc:
        for path, orig_bytes in reversed(file_backups):
            if orig_bytes is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(orig_bytes)
        if sym_tbl_backup is not None:
            t_path, b_path, existed = sym_tbl_backup
            restore_table_backup(b_path if existed else None, t_path)
        if fp_tbl_backup is not None:
            t_path, b_path, existed = fp_tbl_backup
            restore_table_backup(b_path if existed else None, t_path)
        if kcfg_backup is not None:
            c_path, b_path, existed = kcfg_backup
            restore_kicad_common(c_path, b_path, existed)
        if isinstance(exc, KESError):
            raise
        raise KESError(f"ZIP component import failed and was rolled back: {exc}") from exc
