"""Parse validated KiCad & supporting resources from an extracted ZIP archive."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

from core.exceptions import ParseError
from integrations.kicad_library_parser import (
    ParsedFootprint,
    ParsedSymbol,
    parse_footprint_file,
    parse_symbol_library,
)
from modules.lcsc_importer.ui.model_3d_preview import inspect_3d_model
from modules.universal_zip_importer.models import (
    DetectedFile,
    FormatKind,
    ParsedComponentCatalog,
)


def _extract_metadata_hints(meta_files: list[Path]) -> tuple[str, str, str]:
    mfr = ""
    mpn = ""
    desc = ""
    for p in meta_files:
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if p.suffix.lower() == ".json":
            try:
                data = json.loads(txt)
                if isinstance(data, dict):
                    lower = {str(k).lower(): v for k, v in data.items()}
                    mfr = mfr or str(lower.get("manufacturer") or lower.get("mfr") or "").strip()
                    mpn = mpn or str(lower.get("mpn") or lower.get("part_number") or lower.get("partnumber") or "").strip()
                    desc = desc or str(lower.get("description") or "").strip()
            except json.JSONDecodeError:
                pass
        elif p.suffix.lower() == ".xml":
            try:
                root = ET.fromstring(txt)
                for elem in root.iter():
                    tag = elem.tag.split("}")[-1].lower()
                    val = (elem.text or "").strip()
                    if not val:
                        continue
                    if tag in ("manufacturer", "mfr") and not mfr:
                        mfr = val
                    elif tag in ("mpn", "partnumber", "part_number", "mfg_part_num") and not mpn:
                        mpn = val
                    elif tag in ("description", "descr") and not desc:
                        desc = val
            except ET.ParseError:
                pass
    return mfr, mpn, desc


def parse_detected_components(detected_files: list[DetectedFile]) -> ParsedComponentCatalog:
    """Parse all non-duplicate native symbols, footprints, 3D models & metadata."""
    symbols: list[ParsedSymbol] = []
    footprints: list[ParsedFootprint] = []
    models_3d: list[Path] = []
    datasheets: list[Path] = []
    metadata_files: list[Path] = []
    warnings: list[str] = []

    seen_sym_keys: set[tuple[str, str]] = set()

    for df in detected_files:
        if df.duplicate_of:
            continue
        if df.extension_mismatch:
            warnings.append(
                f"Extension mismatch on '{df.relative_path}': detected {df.format_kind.value} ({df.detail})."
            )

        if df.format_kind == FormatKind.KICAD_SYM:
            try:
                parsed = parse_symbol_library(df.path)
                for s in parsed:
                    key = (df.relative_path, s.name)
                    if key not in seen_sym_keys:
                        seen_sym_keys.add(key)
                        symbols.append(s)
            except ParseError as exc:
                warnings.append(f"Failed parsing symbol library '{df.relative_path}': {exc}")

        elif df.format_kind == FormatKind.KICAD_MOD:
            try:
                footprints.append(parse_footprint_file(df.path))
            except ParseError as exc:
                warnings.append(f"Failed parsing footprint '{df.relative_path}': {exc}")

        elif df.format_kind in (FormatKind.MODEL_STEP, FormatKind.MODEL_WRL):
            info3d = inspect_3d_model(df.path)
            if info3d.valid:
                models_3d.append(df.path)
            else:
                warnings.append(f"Invalid 3D model '{df.relative_path}': {info3d.error}")

        elif df.format_kind == FormatKind.DATASHEET_PDF:
            datasheets.append(df.path)

        elif df.format_kind in (FormatKind.METADATA_JSON, FormatKind.METADATA_XML, FormatKind.METADATA_TXT):
            metadata_files.append(df.path)

        elif df.format_kind == FormatKind.MODEL_STL:
            warnings.append(
                f"'{df.relative_path}' is an STL mesh (geometry only, not native KiCad STEP/VRML 3D model)."
            )

    inferred_mfr, inferred_mpn, inferred_desc = _extract_metadata_hints(metadata_files)
    if symbols:
        s0 = symbols[0]
        inferred_mfr = inferred_mfr or s0.manufacturer
        inferred_mpn = inferred_mpn or s0.part_number
        inferred_desc = inferred_desc or s0.description

    return ParsedComponentCatalog(
        symbols=symbols,
        footprints=footprints,
        models_3d=models_3d,
        datasheets=datasheets,
        metadata_files=metadata_files,
        inferred_manufacturer=inferred_mfr,
        inferred_mpn=inferred_mpn,
        inferred_description=inferred_desc,
        parse_warnings=warnings,
    )
