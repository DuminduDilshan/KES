"""Naming presets, field validation & Windows collision checks for LCSC imports (KES v2.1)."""

from __future__ import annotations

import re
from pathlib import Path

from core.exceptions import KESError, ParseError
from integrations.kicad_library_parser import parse_symbol_library
from integrations.library_tables import read_library_table
from modules.lcsc_importer.models import (
    NamingConfig,
    NamingPreset,
    StagedAssets,
    ValidationIssue,
    ValidationLevel,
)

WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}
INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
REF_PREFIX_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def sanitize_suggestion(raw: str, fallback: str) -> str:
    """Create a clean default name suggestion from source metadata (used ONLY for presets)."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f\s]+', "_", (raw or "").strip()).strip("._")
    if not cleaned or cleaned.upper() in WINDOWS_RESERVED_NAMES:
        return fallback
    return cleaned


def build_naming_from_preset(
    assets: StagedAssets,
    preset: NamingPreset,
    library_nickname: str = "KES_Components",
    footprint_library_nickname: str = "KES_Footprints",
) -> NamingConfig:
    """Build editable naming fields from ``preset`` without mutating subsequent user edits."""
    orig_sym = sanitize_suggestion(assets.original_symbol_name, assets.lcsc_id)
    orig_fp = sanitize_suggestion(assets.original_footprint_name, f"{assets.lcsc_id}_FP")
    orig_model_stem = (
        sanitize_suggestion(Path(assets.original_model_names[0]).stem, f"{orig_fp}_3D")
        if assets.original_model_names
        else f"{orig_fp}_3D"
    )

    if preset == NamingPreset.LCSC_ID:
        sym_name = assets.lcsc_id
        fp_name = assets.lcsc_id
        mdl_name = assets.lcsc_id
    elif preset == NamingPreset.MPN:
        base = sanitize_suggestion(assets.mpn, orig_sym)
        sym_name = base
        fp_name = sanitize_suggestion(f"{base}_{orig_fp}" if orig_fp and orig_fp != base else base, base)
        mdl_name = base
    else:
        sym_name = orig_sym
        fp_name = orig_fp
        mdl_name = orig_model_stem

    return NamingConfig(
        lcsc_id=assets.lcsc_id,
        preset=preset,
        library_nickname=library_nickname,
        footprint_library_nickname=footprint_library_nickname,
        symbol_name=sym_name,
        footprint_name=fp_name,
        model_base_name=mdl_name,
        reference_prefix=assets.reference_prefix or "U",
        default_value=assets.default_value or sym_name,
        description=assets.description,
        manufacturer=assets.manufacturer,
        mpn=assets.mpn,
        datasheet_url=assets.datasheet_url,
    )


def _check_identifier(value: str, field_name: str, label: str, allow_spaces: bool = True) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if value != value.strip():
        issues.append(
            ValidationIssue(
                code="NAME_WHITESPACE",
                level=ValidationLevel.ERROR,
                field=field_name,
                message=f"{label} must not have leading or trailing whitespace.",
            )
        )
        return issues
    if not value:
        issues.append(
            ValidationIssue(
                code="NAME_EMPTY",
                level=ValidationLevel.ERROR,
                field=field_name,
                message=f"{label} is required and cannot be empty.",
            )
        )
        return issues
    if "/" in value or "\\" in value:
        issues.append(
            ValidationIssue(
                code="NAME_PATH_SEP",
                level=ValidationLevel.ERROR,
                field=field_name,
                message=f"{label} cannot contain path separators (/ or \\).",
            )
        )
    if ":" in value:
        issues.append(
            ValidationIssue(
                code="NAME_COLON",
                level=ValidationLevel.ERROR,
                field=field_name,
                message=f"{label} cannot contain ':'.",
            )
        )
    if INVALID_FILENAME_CHARS_RE.search(value):
        issues.append(
            ValidationIssue(
                code="NAME_INVALID_CHARS",
                level=ValidationLevel.ERROR,
                field=field_name,
                message=f"{label} contains characters invalid for filenames (< > : \" / \\ | ? *).",
            )
        )
    if value.endswith("."):
        issues.append(
            ValidationIssue(
                code="NAME_TRAILING_DOT",
                level=ValidationLevel.ERROR,
                field=field_name,
                message=f"{label} cannot end with '.'.",
            )
        )
    stem_upper = value.split(".", 1)[0].upper()
    if stem_upper in WINDOWS_RESERVED_NAMES:
        issues.append(
            ValidationIssue(
                code="NAME_WINDOWS_RESERVED",
                level=ValidationLevel.ERROR,
                field=field_name,
                message=f"{label} cannot use reserved Windows device name '{value}'.",
            )
        )
    if not allow_spaces and any(ch.isspace() for ch in value):
        issues.append(
            ValidationIssue(
                code="NAME_SPACES",
                level=ValidationLevel.ERROR,
                field=field_name,
                message=f"{label} cannot contain whitespace characters.",
            )
        )
    return issues


def validate_naming(config: NamingConfig, has_models: bool = True) -> list[ValidationIssue]:
    """Validate all user-editable naming fields without silently altering them."""
    issues: list[ValidationIssue] = []
    issues.extend(_check_identifier(config.library_nickname, "library_nickname", "Symbol library nickname"))
    issues.extend(
        _check_identifier(
            config.footprint_library_nickname,
            "footprint_library_nickname",
            "Footprint library nickname",
        )
    )
    issues.extend(_check_identifier(config.symbol_name, "symbol_name", "Symbol name"))
    issues.extend(_check_identifier(config.footprint_name, "footprint_name", "Footprint name"))
    if has_models:
        issues.extend(_check_identifier(config.model_base_name, "model_base_name", "3D model base name"))

    ref = config.reference_prefix.strip()
    if not ref or ref != config.reference_prefix or not REF_PREFIX_RE.match(ref):
        issues.append(
            ValidationIssue(
                code="REF_PREFIX_INVALID",
                level=ValidationLevel.ERROR,
                field="reference_prefix",
                message="Reference prefix must start with a letter and contain only letters, digits or '_'.",
            )
        )
    return issues


def detect_collisions(
    config: NamingConfig,
    target_sym_lib: Path,
    target_fp_dir: Path,
    target_model_dir: Path,
    model_exts: list[str],
    sym_table: Path | None = None,
    fp_table: Path | None = None,
    expected_sym_uri: str | None = None,
    expected_fp_uri: str | None = None,
) -> list[ValidationIssue]:
    """Detect case-insensitive symbol/footprint/3D/table collisions on Windows."""
    collisions: list[ValidationIssue] = []

    if target_sym_lib.is_file():
        try:
            existing_syms = parse_symbol_library(target_sym_lib)
            sym_low = config.symbol_name.lower()
            for s in existing_syms:
                if s.name.lower() == sym_low:
                    collisions.append(
                        ValidationIssue(
                            code="COLLISION_SYMBOL",
                            level=ValidationLevel.ERROR,
                            field="symbol_name",
                            message=f"Symbol '{s.name}' already exists in {target_sym_lib.name}.",
                            detail="Rename the symbol or confirm overwrite / skip.",
                        )
                    )
                    break
        except ParseError:
            pass

    if target_fp_dir.is_dir():
        fp_target_low = f"{config.footprint_name.lower()}.kicad_mod"
        for mod in target_fp_dir.glob("*.kicad_mod"):
            if mod.name.lower() == fp_target_low:
                collisions.append(
                    ValidationIssue(
                        code="COLLISION_FOOTPRINT",
                        level=ValidationLevel.ERROR,
                        field="footprint_name",
                        message=f"Footprint '{mod.name}' already exists in {target_fp_dir.name}.",
                        detail="Rename the footprint or confirm overwrite / skip.",
                    )
                )
                break

    if target_model_dir.is_dir() and model_exts:
        existing_lower = {p.name.lower(): p.name for p in target_model_dir.iterdir() if p.is_file()}
        for ext in model_exts:
            cand = f"{config.model_base_name}{ext}".lower()
            if cand in existing_lower:
                collisions.append(
                    ValidationIssue(
                        code="COLLISION_MODEL",
                        level=ValidationLevel.ERROR,
                        field="model_base_name",
                        message=f"3D model '{existing_lower[cand]}' already exists in {target_model_dir.name}.",
                        detail="Rename the 3D model base name or confirm overwrite / skip.",
                    )
                )

    for tbl_path, kind, nick, exp_uri, field in (
        (sym_table, "sym", config.library_nickname, expected_sym_uri, "library_nickname"),
        (fp_table, "fp", config.footprint_library_nickname, expected_fp_uri, "footprint_library_nickname"),
    ):
        if tbl_path is not None and tbl_path.is_file() and exp_uri:
            try:
                _ver, entries = read_library_table(tbl_path, kind)  # type: ignore[arg-type]
                norm_exp = exp_uri.replace("\\", "/")
                for entry in entries:
                    if entry.name.lower() == nick.lower() and entry.uri.replace("\\", "/") != norm_exp:
                        collisions.append(
                            ValidationIssue(
                                code="COLLISION_TABLE_NICK",
                                level=ValidationLevel.ERROR,
                                field=field,
                                message=(
                                    f"Library nickname '{entry.name}' in {tbl_path.name} "
                                    f"already points to '{entry.uri}'."
                                ),
                                detail=f"Expected URI: {norm_exp}",
                            )
                        )
                        break
            except KESError:
                pass

    return collisions
