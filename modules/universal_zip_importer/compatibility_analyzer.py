"""Compatibility classification analyzer across native, partial, convertible & unsupported ZIPs."""

from __future__ import annotations

from pathlib import Path

from modules.universal_zip_importer.conversion_manager import ConversionManager
from modules.universal_zip_importer.models import (
    CompatibilityClass,
    CompatibilityReport,
    DetectedFile,
    FormatKind,
)


def analyze_compatibility(
    detected_files: list[DetectedFile],
    conversion_manager: ConversionManager,
    converted_sources: set[Path] | None = None,
) -> CompatibilityReport:
    """Classify an extracted ZIP into Fully Compatible, Partially Compatible, Convertible, or Unsupported."""
    active = [d for d in detected_files if not d.duplicate_of]
    has_sym = any(d.format_kind == FormatKind.KICAD_SYM for d in active)
    has_fp = any(d.format_kind == FormatKind.KICAD_MOD for d in active)
    has_3d = any(d.format_kind in (FormatKind.MODEL_STEP, FormatKind.MODEL_WRL) for d in active)
    has_ds = any(d.format_kind == FormatKind.DATASHEET_PDF for d in active)

    done = converted_sources or set()
    raw_conversions = conversion_manager.find_conversions(active)
    conversions = [c for c in raw_conversions if c.source_file not in done]
    warnings: list[str] = []
    unsupported_reasons: list[str] = []

    for d in active:
        if d.extension_mismatch:
            warnings.append(f"Misleading file extension on '{d.relative_path}' (detected {d.format_kind.value}: {d.detail}).")
        if d.format_kind == FormatKind.EAGLE_LBR:
            unsupported_reasons.append(f"Eagle XML library '{d.relative_path}' requires an Eagle-to-KiCad converter (none configured).")
        elif d.format_kind == FormatKind.ALTIUM_LIB:
            unsupported_reasons.append(f"Proprietary binary CAD library '{d.relative_path}' (.SchLib/.PcbLib) has no native converter.")
        elif d.format_kind == FormatKind.MODEL_STL:
            warnings.append(f"STL mesh '{d.relative_path}' is geometry-only; KiCad components use STEP or VRML.")
        elif d.format_kind == FormatKind.CORRUPT:
            warnings.append(f"Corrupt or unreadable file '{d.relative_path}': {d.detail}.")
        elif d.format_kind == FormatKind.LEGACY_KICAD_LIB and d.path not in done and not any(c.source_file == d.path for c in conversions):
            unsupported_reasons.append(f"Legacy KiCad .lib '{d.relative_path}' requires KiCad CLI for upgrade.")
        elif d.format_kind == FormatKind.LEGACY_KICAD_MOD and d.path not in done and not any(c.source_file == d.path for c in conversions):
            unsupported_reasons.append(f"Legacy KiCad .mod '{d.relative_path}' requires KiCad CLI for upgrade.")

    missing: list[str] = []
    if not has_sym:
        missing.append("Schematic symbol (.kicad_sym)")
    if not has_fp:
        missing.append("PCB footprint (.kicad_mod)")
    if not has_3d:
        missing.append("3D model (.step/.wrl)")

    if has_sym and has_fp:
        note = "Native KiCad symbol and footprint ready." + (" Includes 3D model." if has_3d else " Optional 3D model missing.")
        return CompatibilityReport(
            classification=CompatibilityClass.FULLY_COMPATIBLE,
            summary=note,
            has_symbol=True,
            has_footprint=True,
            has_model_3d=has_3d,
            has_datasheet=has_ds,
            missing_resources=missing,
            available_conversions=conversions,
            unsupported_reasons=unsupported_reasons,
            warnings=warnings,
        )

    if has_sym or has_fp or has_3d:
        present = [
            lbl
            for lbl, flag in (("Symbol", has_sym), ("Footprint", has_fp), ("3D Model", has_3d))
            if flag
        ]
        if conversions:
            return CompatibilityReport(
                classification=CompatibilityClass.CONVERTIBLE,
                summary=(
                    f"Partial native KiCad resources ({', '.join(present)}), plus {len(conversions)} "
                    f"convertible legacy library file(s)."
                ),
                has_symbol=has_sym,
                has_footprint=has_fp,
                has_model_3d=has_3d,
                has_datasheet=has_ds,
                missing_resources=missing,
                available_conversions=conversions,
                unsupported_reasons=unsupported_reasons,
                warnings=warnings,
            )
        return CompatibilityReport(
            classification=CompatibilityClass.PARTIALLY_COMPATIBLE,
            summary=f"Partially compatible: found {', '.join(present)}; missing {', '.join(missing)}.",
            has_symbol=has_sym,
            has_footprint=has_fp,
            has_model_3d=has_3d,
            has_datasheet=has_ds,
            missing_resources=missing,
            available_conversions=[],
            unsupported_reasons=unsupported_reasons,
            warnings=warnings,
        )

    if conversions:
        return CompatibilityReport(
            classification=CompatibilityClass.CONVERTIBLE,
            summary=f"Convertible archive: {len(conversions)} file(s) can be upgraded with tested KES converter(s).",
            has_symbol=False,
            has_footprint=False,
            has_model_3d=False,
            has_datasheet=has_ds,
            missing_resources=missing,
            available_conversions=conversions,
            unsupported_reasons=unsupported_reasons,
            warnings=warnings,
        )

    if not unsupported_reasons:
        unsupported_reasons.append("Archive contains no KiCad symbols, footprints, or STEP/WRL 3D models.")
    return CompatibilityReport(
        classification=CompatibilityClass.UNSUPPORTED,
        summary="Unsupported archive: no usable KiCad component resources or available converters found.",
        has_symbol=False,
        has_footprint=False,
        has_model_3d=False,
        has_datasheet=has_ds,
        missing_resources=missing,
        available_conversions=[],
        unsupported_reasons=unsupported_reasons,
        warnings=warnings,
    )
