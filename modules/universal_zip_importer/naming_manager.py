"""Naming templates, field validation, destination layout & collision checks for ZIP imports."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from core import paths
from core.exceptions import KESError
from integrations.library_tables import global_kicad_config_dir
from modules.lcsc_importer.models import NamingConfig as _LCSCNamingCompat
from modules.lcsc_importer.naming_manager import (
    _check_identifier,
    detect_collisions,
    sanitize_suggestion,
)
from modules.universal_zip_importer.models import (
    ComponentSelection,
    ImportScope,
    ParsedComponentCatalog,
    ValidationIssue,
    ValidationLevel,
    ZipImportTarget,
    ZipNamingConfig,
)

ZIP_PROJECT_LIB_DIRNAME = "KES_Libraries"
_REF_PREFIX_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


@dataclass
class ZipDestinationLayout:
    scope: ImportScope
    library_root: Path
    symbol_lib_path: Path | None
    footprint_lib_dir: Path | None
    footprint_file_path: Path | None
    model_dir: Path
    datasheet_path: Path | None
    manifest_path: Path
    sym_table_path: Path
    fp_table_path: Path
    sym_table_uri: str
    fp_table_uri: str
    kicad_config_dir: Path | None = None


def apply_naming_template(template_str: str, tokens: dict[str, str], fallback: str) -> str:
    """Expand a user naming template (``{orig}``, ``{mpn}``, ``{mfr}``, ``{pkg}``, ``{zip}``, ``{prefix}``)."""
    safe_tokens = {k: (v or "").strip() for k, v in tokens.items()}
    try:
        rendered = template_str.format_map(safe_tokens)
    except (KeyError, ValueError):
        return fallback
    return sanitize_suggestion(rendered, fallback)


def build_default_naming(
    selection: ComponentSelection,
    catalog: ParsedComponentCatalog,
    zip_path: Path,
    preset: str = "original",
    custom_template: str = "",
    symbol_library: str = "KES_Components",
    footprint_library: str = "KES_Packages",
) -> ZipNamingConfig:
    """Build initial editable naming fields from ``selection``, ``catalog`` & ``preset``/template."""
    zip_stem = sanitize_suggestion(zip_path.stem, "ZIP_Component")
    orig_sym = sanitize_suggestion(selection.symbol.name if selection.symbol else "", zip_stem)
    orig_fp = sanitize_suggestion(selection.footprint.name if selection.footprint else "", f"{orig_sym}_FP")
    orig_mdl = sanitize_suggestion(
        selection.models_3d[0].stem if selection.models_3d else "", f"{orig_sym}_3D"
    )
    orig_ds = sanitize_suggestion(selection.datasheet.stem if selection.datasheet else "", f"{orig_sym}_Datasheet")

    mfr = (selection.symbol.manufacturer if selection.symbol else "") or catalog.inferred_manufacturer
    mpn = (selection.symbol.part_number if selection.symbol else "") or catalog.inferred_mpn
    desc = (selection.symbol.description if selection.symbol else "") or catalog.inferred_description
    ds_url = selection.symbol.datasheet if selection.symbol else ""
    ref_pfx = (selection.symbol.reference.rstrip("?") if selection.symbol else "") or "U"
    def_val = (selection.symbol.value if selection.symbol else "") or (mpn or orig_sym)

    tokens = {
        "orig": orig_sym,
        "fp": orig_fp,
        "mpn": sanitize_suggestion(mpn, orig_sym),
        "mfr": sanitize_suggestion(mfr, "MFR"),
        "pkg": orig_fp,
        "zip": zip_stem,
        "prefix": ref_pfx,
    }

    if custom_template.strip():
        sym_name = apply_naming_template(custom_template, tokens, orig_sym)
        fp_name = apply_naming_template(custom_template, {**tokens, "orig": orig_fp}, orig_fp)
        mdl_name = f"{sym_name}_3D"
    elif preset == "mpn" and mpn:
        sym_name = sanitize_suggestion(mpn, orig_sym)
        fp_name = orig_fp
        mdl_name = f"{sym_name}_3D"
    elif preset == "zip_stem":
        sym_name = zip_stem
        fp_name = f"{zip_stem}_FP" if not orig_fp else orig_fp
        mdl_name = f"{zip_stem}_3D"
    else:
        sym_name = orig_sym
        fp_name = orig_fp
        mdl_name = orig_mdl

    return ZipNamingConfig(
        symbol_library=symbol_library,
        symbol_name=sym_name,
        footprint_library=footprint_library,
        footprint_name=fp_name,
        model_base_name=mdl_name,
        datasheet_name=orig_ds,
        reference_prefix=ref_pfx,
        default_value=def_val,
        description=desc,
        manufacturer=mfr,
        mpn=mpn,
        datasheet_url=ds_url,
        template_name=custom_template.strip() or preset,
    )


def validate_zip_naming(config: ZipNamingConfig, selection: ComponentSelection) -> list[ValidationIssue]:
    """Validate naming fields required by ``selection`` without silently rewriting them."""
    issues: list[ValidationIssue] = []
    if selection.symbol is not None:
        issues.extend(_check_identifier(config.symbol_library, "symbol_library", "Symbol library"))
        issues.extend(_check_identifier(config.symbol_name, "symbol_name", "Symbol name"))
        ref = config.reference_prefix.strip()
        if not ref or ref != config.reference_prefix or not _REF_PREFIX_RE.match(ref):
            issues.append(
                ValidationIssue(
                    "REF_PREFIX_INVALID",
                    ValidationLevel.ERROR,
                    "reference_prefix",
                    "Reference prefix must start with a letter and contain only letters, digits or '_'.",
                )
            )
    if selection.footprint is not None:
        issues.extend(_check_identifier(config.footprint_library, "footprint_library", "Footprint library"))
        issues.extend(_check_identifier(config.footprint_name, "footprint_name", "Footprint name"))
    if selection.models_3d:
        issues.extend(_check_identifier(config.model_base_name, "model_base_name", "3D model name"))
    if selection.datasheet is not None:
        issues.extend(_check_identifier(config.datasheet_name, "datasheet_name", "Datasheet filename"))
    return issues


def resolve_zip_destination_layout(
    config: ZipNamingConfig,
    target: ZipImportTarget,
    selection: ComponentSelection,
) -> ZipDestinationLayout:
    """Compute canonical destination structure matching spec §3 Step 9."""
    if target.scope == ImportScope.PROJECT:
        if target.project_dir is None:
            raise KESError("A KiCad project directory is required for project-specific import.")
        proj_dir = target.project_dir.resolve()
        lib_root = proj_dir / ZIP_PROJECT_LIB_DIRNAME
        sym_lib = (lib_root / "Symbols" / f"{config.symbol_library}.kicad_sym") if selection.symbol else None
        fp_dir = (lib_root / "Footprints" / f"{config.footprint_library}.pretty") if selection.footprint else None
        fp_file = (fp_dir / f"{config.footprint_name}.kicad_mod") if fp_dir is not None else None
        mdl_dir = lib_root / "3D_Models"
        ds_file = (lib_root / "Datasheets" / f"{config.datasheet_name}.pdf") if selection.datasheet else None
        manifest_key = (
            config.symbol_name
            if selection.symbol
            else (config.footprint_name if selection.footprint else config.model_base_name)
        )
        manifest = lib_root / "Manifests" / f"{sanitize_suggestion(manifest_key, 'component')}.json"
        sym_tbl = proj_dir / "sym-lib-table"
        fp_tbl = proj_dir / "fp-lib-table"
        sym_uri = f"${{KIPRJMOD}}/{ZIP_PROJECT_LIB_DIRNAME}/Symbols/{config.symbol_library}.kicad_sym"
        fp_uri = f"${{KIPRJMOD}}/{ZIP_PROJECT_LIB_DIRNAME}/Footprints/{config.footprint_library}.pretty"
        return ZipDestinationLayout(
            scope=ImportScope.PROJECT,
            library_root=lib_root,
            symbol_lib_path=sym_lib,
            footprint_lib_dir=fp_dir,
            footprint_file_path=fp_file,
            model_dir=mdl_dir,
            datasheet_path=ds_file,
            manifest_path=manifest,
            sym_table_path=sym_tbl,
            fp_table_path=fp_tbl,
            sym_table_uri=sym_uri,
            fp_table_uri=fp_uri,
            kicad_config_dir=None,
        )

    lib_root = (target.global_root or (paths.library_dir() / "KES_Global")).resolve()
    kcfg = (target.kicad_config_dir or global_kicad_config_dir()).resolve()
    sym_lib = (lib_root / "Symbols" / f"{config.symbol_library}.kicad_sym") if selection.symbol else None
    fp_dir = (lib_root / "Footprints" / f"{config.footprint_library}.pretty") if selection.footprint else None
    fp_file = (fp_dir / f"{config.footprint_name}.kicad_mod") if fp_dir is not None else None
    mdl_dir = lib_root / "3D_Models"
    ds_file = (lib_root / "Datasheets" / f"{config.datasheet_name}.pdf") if selection.datasheet else None
    manifest_key = (
        config.symbol_name
        if selection.symbol
        else (config.footprint_name if selection.footprint else config.model_base_name)
    )
    manifest = lib_root / "Manifests" / f"{sanitize_suggestion(manifest_key, 'component')}.json"
    return ZipDestinationLayout(
        scope=ImportScope.GLOBAL,
        library_root=lib_root,
        symbol_lib_path=sym_lib,
        footprint_lib_dir=fp_dir,
        footprint_file_path=fp_file,
        model_dir=mdl_dir,
        datasheet_path=ds_file,
        manifest_path=manifest,
        sym_table_path=kcfg / "sym-lib-table",
        fp_table_path=kcfg / "fp-lib-table",
        sym_table_uri=sym_lib.as_posix() if sym_lib else "",
        fp_table_uri=fp_dir.as_posix() if fp_dir else "",
        kicad_config_dir=kcfg,
    )


def detect_zip_collisions(
    config: ZipNamingConfig,
    layout: ZipDestinationLayout,
    selection: ComponentSelection,
    register_tables: bool,
) -> list[ValidationIssue]:
    """Check case-insensitive collisions for whichever asset types are present in ``selection``."""
    dummy_cfg = _LCSCNamingCompat(
        lcsc_id="ZIP",
        preset=None,  # type: ignore[arg-type]
        library_nickname=config.symbol_library,
        footprint_library_nickname=config.footprint_library,
        symbol_name=config.symbol_name if selection.symbol else "__unused_sym__",
        footprint_name=config.footprint_name if selection.footprint else "__unused_fp__",
        model_base_name=config.model_base_name if selection.models_3d else "__unused_mdl__",
    )
    model_exts = sorted({m.suffix.lower() for m in selection.models_3d})
    raw_cols = detect_collisions(
        dummy_cfg,
        target_sym_lib=layout.symbol_lib_path or (layout.library_root / "__none.kicad_sym"),
        target_fp_dir=layout.footprint_lib_dir or (layout.library_root / "__none.pretty"),
        target_model_dir=layout.model_dir,
        model_exts=model_exts,
        sym_table=layout.sym_table_path if (register_tables and selection.symbol) else None,
        fp_table=layout.fp_table_path if (register_tables and selection.footprint) else None,
        expected_sym_uri=layout.sym_table_uri if selection.symbol else None,
        expected_fp_uri=layout.fp_table_uri if selection.footprint else None,
    )
    # Remap field names from LCSC NamingConfig -> ZipNamingConfig
    field_map = {
        "library_nickname": "symbol_library",
        "footprint_library_nickname": "footprint_library",
    }
    return [
        ValidationIssue(
            code=c.code,
            level=ValidationLevel(c.level.value),
            field=field_map.get(c.field, c.field),
            message=c.message,
            detail=c.detail,
        )
        for c in raw_cols
    ]
