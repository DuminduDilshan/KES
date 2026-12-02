"""Atomic, rollback-capable library installer & table updater for LCSC imports."""

from __future__ import annotations

import copy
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
from integrations.sexpr import head, parse_sexpr, serialize_sexpr, text_of
from modules.lcsc_importer.kicad_env_manager import ensure_kicad_env_var, restore_kicad_common
from modules.lcsc_importer.manifest_manager import record_in_database, save_manifest_entry
from modules.lcsc_importer.model_path_manager import (
    GLOBAL_3D_ENV_VAR,
    DestinationLayout,
    model_ref_for_filename,
    resolve_destination_layout,
)
from modules.lcsc_importer.models import (
    CollisionAction,
    ImportScope,
    ImportSummary,
    ImportTarget,
    NamingConfig,
    StagedAssets,
    ValidationLevel,
    ValidationReport,
)


def merge_symbol_into_library(
    target_sym_lib: Path,
    staged_sym_file: Path,
    symbol_name: str,
    overwrite: bool = False,
) -> int:
    """Safely merge ``symbol_name`` from ``staged_sym_file`` into ``target_sym_lib``.

    Returns total symbol count in ``target_sym_lib``.
    """
    staged_tree = parse_sexpr(staged_sym_file.read_text(encoding="utf-8"))
    staged_node = next(
        (
            copy.deepcopy(ch)
            for ch in staged_tree[1:]
            if isinstance(ch, list)
            and head(ch) == "symbol"
            and len(ch) >= 2
            and not isinstance(ch[1], list)
            and text_of(ch[1]) == symbol_name
        ),
        None,
    )
    if staged_node is None:
        raise KESError(f"Symbol '{symbol_name}' missing from staged file {staged_sym_file.name}")

    target_sym_lib.parent.mkdir(parents=True, exist_ok=True)
    if not target_sym_lib.exists():
        tmp = target_sym_lib.with_suffix(".kicad_sym.tmp")
        shutil.copy2(staged_sym_file, tmp)
        parsed = parse_symbol_library(tmp)
        tmp.replace(target_sym_lib)
        return len(parsed)

    dest_tree = parse_sexpr(target_sym_lib.read_text(encoding="utf-8"))
    if head(dest_tree) != "kicad_symbol_lib":
        raise KESError(f"Destination file is not a valid .kicad_sym library: {target_sym_lib}")

    match_idx: int | None = None
    low_name = symbol_name.lower()
    for idx in range(1, len(dest_tree)):
        ch = dest_tree[idx]
        if isinstance(ch, list) and head(ch) == "symbol" and len(ch) >= 2 and not isinstance(ch[1], list):
            if text_of(ch[1]).lower() == low_name:
                match_idx = idx
                break

    if match_idx is not None:
        if not overwrite:
            raise KESError(f"Symbol '{symbol_name}' already exists in {target_sym_lib.name}")
        dest_tree[match_idx] = staged_node
    else:
        dest_tree.append(staged_node)

    tmp = target_sym_lib.with_suffix(".kicad_sym.tmp")
    tmp.write_text(serialize_sexpr(dest_tree) + "\n", encoding="utf-8")
    parsed = parse_symbol_library(tmp)
    if not any(s.name == symbol_name for s in parsed):
        tmp.unlink(missing_ok=True)
        raise KESError(f"Merged symbol library verification failed for '{symbol_name}'")
    tmp.replace(target_sym_lib)
    return len(parsed)


def install_component_atomic(
    prepared_sym: Path,
    prepared_fp: Path,
    prepared_models: list[Path],
    config: NamingConfig,
    target: ImportTarget,
    validation: ValidationReport,
    assets: StagedAssets,
    db: Database | None = None,
) -> ImportSummary:
    """Atomically install staged symbol, footprint, 3D models, tables, manifest & DB records."""
    if not validation.can_import:
        errs = "; ".join(i.message for i in validation.issues if i.level == ValidationLevel.ERROR)
        raise KESError(f"Validation failed — cannot import: {errs}")

    overwrite = target.collision_action == CollisionAction.OVERWRITE
    layout: DestinationLayout = resolve_destination_layout(config, target)

    # Track backups & created files for full rollback on any failure
    file_backups: list[tuple[Path, bytes | None]] = []  # (path, original_bytes_or_None)
    sym_tbl_backup: tuple[Path, Path | None, bool] | None = None
    fp_tbl_backup: tuple[Path, Path | None, bool] | None = None
    kcfg_backup: tuple[Path, Path | None, bool] | None = None

    def _snapshot(p: Path) -> None:
        if any(existing_p == p for existing_p, _ in file_backups):
            return
        file_backups.append((p, p.read_bytes() if p.is_file() else None))

    try:
        layout.library_root.mkdir(parents=True, exist_ok=True)
        layout.symbol_lib_path.parent.mkdir(parents=True, exist_ok=True)
        layout.footprint_lib_dir.mkdir(parents=True, exist_ok=True)
        layout.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        if prepared_models:
            layout.model_dir.mkdir(parents=True, exist_ok=True)

        # 1. Register global env var BEFORE writing global footprint 3D refs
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

        # 2. Snapshot & install symbol library
        _snapshot(layout.symbol_lib_path)
        sym_count = merge_symbol_into_library(
            layout.symbol_lib_path, prepared_sym, config.symbol_name, overwrite=overwrite
        )

        # 3. Snapshot & install footprint `.kicad_mod`
        _snapshot(layout.footprint_file_path)
        if layout.footprint_file_path.exists() and not overwrite:
            raise KESError(f"Footprint file already exists: {layout.footprint_file_path.name}")
        tmp_fp = layout.footprint_file_path.with_suffix(".kicad_mod.tmp")
        shutil.copy2(prepared_fp, tmp_fp)
        parsed_fp: ParsedFootprint = parse_footprint_file(tmp_fp)
        tmp_fp.replace(layout.footprint_file_path)
        fp_count = len(list(layout.footprint_lib_dir.glob("*.kicad_mod")))

        # 4. Snapshot & install 3D models
        final_models: list[Path] = []
        model_refs: list[str] = []
        for mdl in prepared_models:
            dest_m = layout.model_dir / mdl.name
            _snapshot(dest_m)
            if dest_m.exists() and not overwrite:
                raise KESError(f"3D model already exists: {dest_m.name}")
            shutil.copy2(mdl, dest_m)
            final_models.append(dest_m)
            model_refs.append(model_ref_for_filename(dest_m.name, target.scope))

        # 5. Update KiCad sym-lib-table / fp-lib-table
        registered_tables: list[str] = []
        if target.register_tables:
            sym_existed = layout.sym_table_path.exists()
            added_sym, b_sym = register_libraries(
                layout.sym_table_path,
                "sym",
                [LibraryEntry(config.library_nickname, "KiCad", layout.sym_table_uri, descr="KES LCSC Imported Symbols")],
            )
            if added_sym or not sym_existed:
                sym_tbl_backup = (layout.sym_table_path, b_sym, sym_existed)
            if added_sym:
                registered_tables.append(str(layout.sym_table_path))

            fp_existed = layout.fp_table_path.exists()
            added_fp, b_fp = register_libraries(
                layout.fp_table_path,
                "fp",
                [LibraryEntry(config.footprint_library_nickname, "KiCad", layout.fp_table_uri, descr="KES LCSC Imported Footprints")],
            )
            if added_fp or not fp_existed:
                fp_tbl_backup = (layout.fp_table_path, b_fp, fp_existed)
            if added_fp:
                registered_tables.append(str(layout.fp_table_path))

        # 6. Write JSON component manifest
        _snapshot(layout.manifest_path)
        save_manifest_entry(layout.manifest_path, assets, config, layout, final_models, validation)

        warnings = [i.message for i in validation.issues if i.level == ValidationLevel.WARNING]
        summary = ImportSummary(
            lcsc_id=config.lcsc_id,
            scope=target.scope,
            library_root=layout.library_root,
            symbol_lib_path=layout.symbol_lib_path,
            symbol_identifier=f"{config.library_nickname}:{config.symbol_name}",
            footprint_lib_dir=layout.footprint_lib_dir,
            footprint_path=layout.footprint_file_path,
            footprint_identifier=f"{config.footprint_library_nickname}:{config.footprint_name}",
            model_paths=final_models,
            model_refs=model_refs,
            manifest_path=layout.manifest_path,
            registered_tables=registered_tables,
            registered_env_var=registered_env,
            warnings=warnings,
            manual_checks=list(validation.manual_checks),
        )

        # 7. Persist DB records inside SQLite
        parsed_sym_final: ParsedSymbol | None = next(
            (s for s in parse_symbol_library(layout.symbol_lib_path) if s.name == config.symbol_name), None
        )
        if db is not None:
            record_in_database(db, summary, config, parsed_sym_final, parsed_fp, sym_count, fp_count)

        return summary

    except Exception as exc:
        # Roll back all files, tables, and kicad_common.json cleanly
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
        raise KESError(f"LCSC import failed and was rolled back: {exc}") from exc
