"""JSON manifest writer & SQLite DB persistence for Universal ZIP imports."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from core.exceptions import KESError
from database.database import Database
from database.models import (
    Component,
    Datasheet,
    FootprintLibrary,
    ImportHistory,
    Model3D,
    SymbolLibrary,
    ZipImportRecord,
)
from integrations.kicad_library_parser import ParsedFootprint, ParsedSymbol
from modules.universal_zip_importer.models import (
    CompatibilityReport,
    ComponentSelection,
    ConversionAction,
    ValidationLevel,
    ZipImportSummary,
    ZipNamingConfig,
    ZipValidationReport,
)
from modules.universal_zip_importer.naming_manager import ZipDestinationLayout

KES_ZIP_IMPORTER_VERSION = "2.2.0"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def load_zip_manifest(manifest_path: Path) -> dict:
    """Load JSON manifest from ``manifest_path``."""
    if not manifest_path.is_file():
        return {}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise KESError(f"Invalid ZIP manifest {manifest_path}: {exc}") from exc


def write_zip_manifest(
    manifest_path: Path,
    source_zip: Path,
    archive_sha256: str,
    selection: ComponentSelection,
    config: ZipNamingConfig,
    layout: ZipDestinationLayout,
    compatibility: CompatibilityReport,
    conversions: list[ConversionAction],
    validation: ZipValidationReport,
    final_models: list[Path],
    final_datasheet: Path | None,
) -> dict:
    """Write spec §6 component JSON manifest cleanly and atomically."""
    file_hashes: dict[str, str] = {}
    if layout.symbol_lib_path and layout.symbol_lib_path.is_file():
        file_hashes["symbol"] = _sha256_file(layout.symbol_lib_path)
    if layout.footprint_file_path and layout.footprint_file_path.is_file():
        file_hashes["footprint"] = _sha256_file(layout.footprint_file_path)
    for mp in final_models:
        if mp.is_file():
            file_hashes[f"model:{mp.name}"] = _sha256_file(mp)
    if final_datasheet and final_datasheet.is_file():
        file_hashes["datasheet"] = _sha256_file(final_datasheet)

    conv_info = [
        {
            "source_file": c.source_file.name,
            "converter": c.converter_name,
            "version": c.converter_version,
            "ok": c.ok,
        }
        for c in conversions
        if c.ok
    ]

    pin_pad_status = "not_applicable"
    if validation.pin_pad is not None:
        pin_pad_status = (
            "warnings"
            if (validation.pin_pad.missing_pads_for_pins or validation.pin_pad.extra_numbered_pads)
            else "passed"
        )

    payload = {
        "schema_version": 1,
        "kes_version": KES_ZIP_IMPORTER_VERSION,
        "imported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": {
            "type": "ZIP",
            "filename": source_zip.name,
            "sha256": archive_sha256,
        },
        "compatibility_classification": compatibility.classification.value,
        "original_names": {
            "symbol": selection.symbol.name if selection.symbol else "",
            "symbol_file": selection.symbol.library_path.name if selection.symbol else "",
            "footprint": selection.footprint.name if selection.footprint else "",
            "footprint_file": selection.footprint.file_path.name if selection.footprint else "",
            "models": [m.name for m in selection.models_3d],
            "datasheet": selection.datasheet.name if selection.datasheet else "",
        },
        "custom_names": {
            "symbol_library": config.symbol_library if selection.symbol else "",
            "symbol": config.symbol_name if selection.symbol else "",
            "footprint_library": config.footprint_library if selection.footprint else "",
            "footprint": config.footprint_name if selection.footprint else "",
            "model": config.model_base_name if final_models else "",
            "datasheet": final_datasheet.name if final_datasheet else "",
            "template": config.template_name,
        },
        "properties": {
            "reference_prefix": config.reference_prefix,
            "default_value": config.default_value,
            "description": config.description,
            "manufacturer": config.manufacturer,
            "mpn": config.mpn,
            "datasheet_url": config.datasheet_url,
        },
        "files": {
            "symbol": layout.symbol_lib_path.name if layout.symbol_lib_path else "",
            "footprint": layout.footprint_file_path.name if layout.footprint_file_path else "",
            "models": [m.name for m in final_models],
            "datasheet": final_datasheet.name if final_datasheet else "",
        },
        "file_hashes": file_hashes,
        "conversion": conv_info,
        "destination": {
            "scope": layout.scope.value,
            "library_root": str(layout.library_root),
        },
        "validation": {
            "symbol_valid": validation.symbol_valid,
            "footprint_valid": validation.footprint_valid,
            "model_valid": validation.model_valid,
            "pin_pad_check": pin_pad_status,
        },
        "warnings": [
            i.message for i in validation.issues if i.level in (ValidationLevel.WARNING, ValidationLevel.INFO)
        ],
    }

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = manifest_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(manifest_path)
    return payload


def record_zip_import_in_db(
    db: Database,
    summary: ZipImportSummary,
    config: ZipNamingConfig,
    compatibility: CompatibilityReport,
    conversions: list[ConversionAction],
    parsed_sym: ParsedSymbol | None,
    parsed_fp: ParsedFootprint | None,
    sym_count: int,
    fp_count: int,
) -> None:
    """Persist ZIP import history + searchable KES Component/Library/Datasheet records."""
    scope_str = summary.scope.value
    primary_model = summary.model_paths[0] if summary.model_paths else None
    conv_used = ", ".join(f"{c.converter_name} {c.converter_version}".strip() for c in conversions if c.ok)

    with db.session() as s:
        hist = ImportHistory(
            source_path=str(summary.source_zip),
            destination_path=str(summary.library_root.resolve()),
            scope=scope_str,
            status="ok",
            summary=summary.symbol_identifier or summary.footprint_identifier or summary.source_zip.name,
        )
        s.add(hist)
        s.flush()

        sym_row: SymbolLibrary | None = None
        if summary.symbol_lib_path is not None:
            sym_path_str = str(summary.symbol_lib_path.resolve())
            sym_row = s.execute(select(SymbolLibrary).where(SymbolLibrary.file_path == sym_path_str)).scalar_one_or_none()
            if sym_row is None:
                sym_row = SymbolLibrary(
                    nickname=config.symbol_library,
                    file_path=sym_path_str,
                    scope=scope_str,
                    symbol_count=sym_count,
                )
                s.add(sym_row)
                s.flush()
            else:
                sym_row.symbol_count = sym_count

        fp_row: FootprintLibrary | None = None
        if summary.footprint_lib_dir is not None:
            fp_dir_str = str(summary.footprint_lib_dir.resolve())
            fp_row = s.execute(select(FootprintLibrary).where(FootprintLibrary.dir_path == fp_dir_str)).scalar_one_or_none()
            if fp_row is None:
                fp_row = FootprintLibrary(
                    nickname=config.footprint_library,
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

        ds_row: Datasheet | None = None
        if summary.datasheet_path is not None:
            ds_path_str = str(summary.datasheet_path.resolve())
            ds_row = s.execute(select(Datasheet).where(Datasheet.file_path == ds_path_str)).scalar_one_or_none()
            if ds_row is None:
                ds_row = Datasheet(
                    title=summary.datasheet_path.stem,
                    file_path=ds_path_str,
                    url=config.datasheet_url or None,
                )
                s.add(ds_row)
                s.flush()

        part_num = (
            config.mpn
            or (config.symbol_name if parsed_sym else "")
            or (config.footprint_name if parsed_fp else "")
            or (primary_model.stem if primary_model else summary.source_zip.stem)
        )
        comp = Component(
            manufacturer=config.manufacturer,
            part_number=part_num,
            description=config.description,
            package=config.footprint_name if parsed_fp else "",
            symbol_library_id=sym_row.id if sym_row else None,
            symbol_library=config.symbol_library if parsed_sym else "",
            symbol_name=config.symbol_name if parsed_sym else "",
            pin_count=len(parsed_sym.pins) if parsed_sym else 0,
            footprint_library_id=fp_row.id if fp_row else None,
            footprint_library=config.footprint_library if parsed_fp else "",
            footprint_name=config.footprint_name if parsed_fp else "",
            footprint_file=str(summary.footprint_path.resolve()) if summary.footprint_path else None,
            pad_count=len(parsed_fp.pad_numbers) if parsed_fp else 0,
            model_3d_id=mdl_row.id if mdl_row else None,
            model_path=str(primary_model.resolve()) if primary_model else None,
            datasheet_id=ds_row.id if ds_row else None,
            datasheet_path=str(summary.datasheet_path.resolve()) if summary.datasheet_path else None,
            datasheet_url=config.datasheet_url or None,
            source=f"ZIP:{summary.source_zip.name}",
            verified_status="imported",
            import_id=hist.id,
        )
        s.add(comp)

        s.add(
            ZipImportRecord(
                source_zip=str(summary.source_zip),
                archive_sha256=summary.archive_sha256,
                scope=scope_str,
                compatibility_class=compatibility.classification.value,
                symbol_library=config.symbol_library if parsed_sym else "",
                symbol_name=config.symbol_name if parsed_sym else "",
                footprint_library=config.footprint_library if parsed_fp else "",
                footprint_name=config.footprint_name if parsed_fp else "",
                model_names_json=json.dumps([p.name for p in summary.model_paths]),
                library_root=str(summary.library_root.resolve()),
                manifest_path=str(summary.manifest_path.resolve()) if summary.manifest_path else "",
                converter_used=conv_used,
                warnings_count=len(summary.warnings),
            )
        )
