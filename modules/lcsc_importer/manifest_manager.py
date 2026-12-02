"""JSON manifest & SQLite database persistence for LCSC imported components."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from core.exceptions import KESError
from database.database import Database
from database.models import (
    Component,
    ComponentSupplier,
    FootprintLibrary,
    ImportHistory,
    LCSCImportRecord,
    Model3D,
    Supplier,
    SymbolLibrary,
)
from integrations.kicad_library_parser import ParsedFootprint, ParsedSymbol
from modules.lcsc_importer.model_path_manager import DestinationLayout
from modules.lcsc_importer.models import (
    ImportSummary,
    NamingConfig,
    StagedAssets,
    ValidationLevel,
    ValidationReport,
)


def load_manifest(manifest_path: Path) -> list[dict]:
    """Load component manifest list from ``KES_Components.json``."""
    if not manifest_path.is_file():
        return []
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise KESError(f"Failed reading component manifest {manifest_path}: {exc}") from exc
    if isinstance(raw, dict) and isinstance(raw.get("components"), list):
        return list(raw["components"])
    return []


def build_manifest_entry(
    assets: StagedAssets,
    config: NamingConfig,
    layout: DestinationLayout,
    model_paths: list[Path],
    validation: ValidationReport,
) -> dict:
    warnings = [i.message for i in validation.issues if i.level in (ValidationLevel.WARNING, ValidationLevel.INFO)]
    return {
        "lcsc_id": config.lcsc_id,
        "source": "LCSC/EasyEDA",
        "converter": {
            "name": "easyeda2kicad",
            "version": assets.backend_version or "unknown",
        },
        "names": {
            "library_nickname": config.library_nickname,
            "footprint_library_nickname": config.footprint_library_nickname,
            "original_symbol_name": assets.original_symbol_name,
            "symbol_name": config.symbol_name,
            "original_footprint_name": assets.original_footprint_name,
            "footprint_name": config.footprint_name,
            "original_model_names": list(assets.original_model_names),
            "model_base_name": config.model_base_name if model_paths else "",
            "final_model_files": [m.name for m in model_paths],
        },
        "properties": {
            "reference_prefix": config.reference_prefix,
            "value": config.default_value,
            "description": config.description,
            "manufacturer": config.manufacturer,
            "manufacturer_part_number": config.mpn,
            "datasheet": config.datasheet_url,
        },
        "paths": {
            "symbol_library": layout.symbol_lib_path.name,
            "footprint_library": layout.footprint_lib_dir.name,
            "model_directory": layout.model_dir.name,
        },
        "validation": {
            "symbol_parse": "ok",
            "footprint_parse": "ok",
            "model_files_exist": "ok" if model_paths else "omitted_by_user",
            "symbol_footprint_link": "ok",
            "warnings": warnings,
        },
        "imported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def save_manifest_entry(
    manifest_path: Path,
    assets: StagedAssets,
    config: NamingConfig,
    layout: DestinationLayout,
    model_paths: list[Path],
    validation: ValidationReport,
) -> None:
    """Upsert component record in ``KES_Components.json``."""
    entries = load_manifest(manifest_path) if manifest_path.is_file() else []
    new_entry = build_manifest_entry(assets, config, layout, model_paths, validation)

    replaced = False
    for idx, cur in enumerate(entries):
        names = cur.get("names") or {}
        if (
            cur.get("lcsc_id") == config.lcsc_id
            and names.get("library_nickname") == config.library_nickname
            and str(names.get("symbol_name", "")).lower() == config.symbol_name.lower()
        ):
            entries[idx] = new_entry
            replaced = True
            break
    if not replaced:
        entries.append(new_entry)

    payload = {"schema_version": 1, "components": entries}
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = manifest_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(manifest_path)


def record_in_database(
    db: Database,
    summary: ImportSummary,
    config: NamingConfig,
    parsed_sym: ParsedSymbol | None,
    parsed_fp: ParsedFootprint | None,
    sym_count: int,
    fp_count: int,
) -> None:
    """Persist LCSC import + searchable KES Component/Supplier records in SQLite."""
    scope_str = summary.scope.value
    sym_path_str = str(summary.symbol_lib_path.resolve())
    fp_dir_str = str(summary.footprint_lib_dir.resolve())
    primary_model = summary.model_paths[0] if summary.model_paths else None

    with db.session() as s:
        hist = ImportHistory(
            source_path=f"LCSC:{config.lcsc_id}",
            destination_path=str(summary.library_root.resolve()),
            scope=scope_str,
            status="ok",
            summary=f"{config.symbol_name} ({summary.footprint_identifier})",
        )
        s.add(hist)
        s.flush()

        sym_row = s.execute(select(SymbolLibrary).where(SymbolLibrary.file_path == sym_path_str)).scalar_one_or_none()
        if sym_row is None:
            sym_row = SymbolLibrary(
                nickname=config.library_nickname,
                file_path=sym_path_str,
                scope=scope_str,
                symbol_count=sym_count,
            )
            s.add(sym_row)
            s.flush()
        else:
            sym_row.symbol_count = sym_count

        fp_row = s.execute(select(FootprintLibrary).where(FootprintLibrary.dir_path == fp_dir_str)).scalar_one_or_none()
        if fp_row is None:
            fp_row = FootprintLibrary(
                nickname=config.footprint_library_nickname,
                dir_path=fp_dir_str,
                scope=scope_str,
                footprint_count=fp_count,
            )
            s.add(fp_row)
            s.flush()
        else:
            fp_row.footprint_count = fp_count

        mdl_row: Model3D | None = None
        if primary_model is not None:
            mdl_path_str = str(primary_model.resolve())
            mdl_row = s.execute(select(Model3D).where(Model3D.file_path == mdl_path_str)).scalar_one_or_none()
            if mdl_row is None:
                fmt = "wrl" if primary_model.suffix.lower() == ".wrl" else "step"
                mdl_row = Model3D(name=primary_model.stem, file_path=mdl_path_str, format=fmt)
                s.add(mdl_row)
                s.flush()

        comp = Component(
            manufacturer=config.manufacturer,
            part_number=config.mpn or config.lcsc_id,
            description=config.description,
            package=config.footprint_name,
            symbol_library_id=sym_row.id,
            symbol_library=config.library_nickname,
            symbol_name=config.symbol_name,
            pin_count=len(parsed_sym.pins) if parsed_sym else 0,
            footprint_library_id=fp_row.id,
            footprint_library=config.footprint_library_nickname,
            footprint_name=config.footprint_name,
            footprint_file=str(summary.footprint_path.resolve()),
            pad_count=len(parsed_fp.pad_numbers) if parsed_fp else 0,
            model_3d_id=mdl_row.id if mdl_row else None,
            model_path=str(primary_model.resolve()) if primary_model else None,
            datasheet_url=config.datasheet_url or None,
            source=f"LCSC:{config.lcsc_id}",
            verified_status="imported",
            import_id=hist.id,
        )
        s.add(comp)
        s.flush()

        sup = s.execute(select(Supplier).where(Supplier.name == "LCSC")).scalar_one_or_none()
        if sup is None:
            sup = Supplier(name="LCSC", website="https://www.lcsc.com")
            s.add(sup)
            s.flush()
        s.add(ComponentSupplier(component_id=comp.id, supplier_id=sup.id, supplier_part_number=config.lcsc_id))

        s.add(
            LCSCImportRecord(
                lcsc_id=config.lcsc_id,
                scope=scope_str,
                library_nickname=config.library_nickname,
                symbol_name=config.symbol_name,
                footprint_library=config.footprint_library_nickname,
                footprint_name=config.footprint_name,
                model_base_name=config.model_base_name if summary.model_paths else "",
                library_root=str(summary.library_root.resolve()),
                manifest_path=str(summary.manifest_path.resolve()) if summary.manifest_path else "",
                manufacturer=config.manufacturer,
                mpn=config.mpn,
                warnings_count=len(summary.warnings),
            )
        )
