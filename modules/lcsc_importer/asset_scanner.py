"""Scan and parse staged files produced by the LCSC conversion backend."""

from __future__ import annotations

from pathlib import Path

from core.exceptions import KESError, ParseError
from integrations.kicad_library_parser import parse_footprint_file, parse_symbol_library
from modules.lcsc_importer.models import StagedAssets

MODEL_SUFFIXES = (".step", ".stp", ".wrl")


def _ci_prop(props: dict[str, str], keys: tuple[str, ...]) -> str:
    lowered = {k.lower(): v for k, v in props.items()}
    for key in keys:
        val = (lowered.get(key) or "").strip()
        if val and val != "~":
            return val
    return ""


def scan_staged_assets(
    lcsc_id: str,
    staging_dir: Path,
    backend_version: str = "",
    raw_logs: str = "",
) -> StagedAssets:
    """Discover and validate-by-parsing staged symbol, footprint, 3D and SVG files."""
    if not staging_dir.is_dir():
        raise KESError(f"Staging directory does not exist: {staging_dir}")

    sym_files = sorted(staging_dir.rglob("*.kicad_sym"))
    fp_files = sorted(staging_dir.rglob("*.kicad_mod"))
    model_files = sorted(
        p for p in staging_dir.rglob("*") if p.is_file() and p.suffix.lower() in MODEL_SUFFIXES
    )
    svg_files = sorted(staging_dir.rglob("*.svg"))

    if not sym_files and not fp_files:
        raise KESError(f"No KiCad symbol or footprint files found in staging for {lcsc_id}.")

    sym_file = sym_files[0] if sym_files else None
    parsed_sym = None
    orig_sym_name = ""
    manufacturer = ""
    mpn = ""
    datasheet_url = ""
    description = ""
    ref_prefix = "U"
    default_value = ""

    if sym_file is not None:
        if sym_file.stat().st_size == 0:
            raise KESError(f"Generated symbol file is empty: {sym_file.name}")
        try:
            symbols = parse_symbol_library(sym_file)
        except ParseError as exc:
            raise KESError(f"Generated symbol file failed parsing: {exc}") from exc
        if not symbols:
            raise KESError(f"Generated symbol file contains no symbols: {sym_file.name}")
        parsed_sym = symbols[0]
        orig_sym_name = parsed_sym.name
        props = parsed_sym.properties
        manufacturer = _ci_prop(props, ("manufacturer", "mfr", "manf", "manufacturer_name"))
        mpn = _ci_prop(props, ("mpn", "manufacturer_part_number", "mfr. #", "manf#", "part number", "partnumber"))
        datasheet_url = _ci_prop(props, ("datasheet", "url"))
        description = _ci_prop(props, ("description", "ki_description", "descr"))
        raw_ref = _ci_prop(props, ("reference",)).rstrip("?")
        ref_prefix = raw_ref or "U"
        default_value = _ci_prop(props, ("value",)) or orig_sym_name

    fp_file = fp_files[0] if fp_files else None
    parsed_fp = None
    orig_fp_name = ""
    if fp_file is not None:
        if fp_file.stat().st_size == 0:
            raise KESError(f"Generated footprint file is empty: {fp_file.name}")
        try:
            parsed_fp = parse_footprint_file(fp_file)
        except ParseError as exc:
            raise KESError(f"Generated footprint file failed parsing: {exc}") from exc
        orig_fp_name = parsed_fp.name or parsed_fp.header_name or fp_file.stem
        if not description and parsed_fp.description:
            description = parsed_fp.description

    valid_models: list[Path] = []
    for mp in model_files:
        if mp.stat().st_size > 0:
            valid_models.append(mp)

    return StagedAssets(
        lcsc_id=lcsc_id,
        staging_dir=staging_dir,
        symbol_file=sym_file,
        footprint_file=fp_file,
        model_files=valid_models,
        svg_files=svg_files,
        parsed_symbol=parsed_sym,
        parsed_footprint=parsed_fp,
        original_symbol_name=orig_sym_name,
        original_footprint_name=orig_fp_name,
        original_model_names=[m.name for m in valid_models],
        manufacturer=manufacturer,
        mpn=mpn or (orig_sym_name if orig_sym_name and orig_sym_name != lcsc_id else ""),
        datasheet_url=datasheet_url,
        description=description,
        reference_prefix=ref_prefix,
        default_value=default_value or orig_sym_name or lcsc_id,
        raw_logs=raw_logs,
        backend_version=backend_version,
    )
