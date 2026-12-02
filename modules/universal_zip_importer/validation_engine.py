"""Pre-installation validation engine for Universal ZIP imports (full & partial)."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from core.exceptions import KESError, ParseError
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_library_parser import (
    ParsedFootprint,
    ParsedSymbol,
    parse_footprint_file,
    parse_symbol_library,
)
from modules.lcsc_importer.model_path_manager import GLOBAL_3D_ENV_VAR
from modules.lcsc_importer.ui.model_3d_preview import inspect_3d_model
from modules.lcsc_importer.validation_engine import MANDATORY_MANUAL_CHECKS, compare_pins_and_pads
from modules.universal_zip_importer.models import (
    ArchiveValidationReport,
    CollisionAction,
    ComponentSelection,
    ImportScope,
    PinPadComparison,
    ValidationIssue,
    ValidationLevel,
    ZipImportTarget,
    ZipNamingConfig,
    ZipValidationReport,
)
from modules.universal_zip_importer.naming_manager import (
    detect_zip_collisions,
    resolve_zip_destination_layout,
    validate_zip_naming,
)

_ABS_OS_PATH_RE = re.compile(r"^[A-Za-z]:[/\\]|^/")


def validate_zip_import(
    archive_report: ArchiveValidationReport,
    selection: ComponentSelection,
    prepared_sym: Path | None,
    prepared_fp: Path | None,
    prepared_models: list[Path],
    config: ZipNamingConfig,
    target: ZipImportTarget,
    cli: KiCadCLI | None = None,
) -> ZipValidationReport:
    """Validate archive, naming, collisions, symbol/footprint parse, pin/pad & 3D links."""
    issues: list[ValidationIssue] = []

    if not archive_report.valid:
        for err in archive_report.errors:
            issues.append(ValidationIssue("ARCHIVE_INVALID", ValidationLevel.ERROR, "archive", err))
        return ZipValidationReport(can_import=False, issues=issues, manual_checks=list(MANDATORY_MANUAL_CHECKS))

    if selection.symbol is None and selection.footprint is None and not selection.models_3d:
        issues.append(
            ValidationIssue(
                "EMPTY_SELECTION",
                ValidationLevel.ERROR,
                "selection",
                "Select at least one symbol, footprint, or 3D model to import.",
            )
        )
        return ZipValidationReport(can_import=False, issues=issues, manual_checks=list(MANDATORY_MANUAL_CHECKS))

    is_partial = (selection.symbol is None) or (selection.footprint is None)
    if is_partial and not target.allow_partial_import:
        issues.append(
            ValidationIssue(
                "PARTIAL_NOT_ALLOWED",
                ValidationLevel.ERROR,
                "selection",
                "Partial import is disabled and symbol or footprint is missing.",
            )
        )

    try:
        layout = resolve_zip_destination_layout(config, target, selection)
        planned_paths = {
            "library_root": str(layout.library_root),
            "symbol_lib": str(layout.symbol_lib_path or ""),
            "footprint_file": str(layout.footprint_file_path or ""),
            "model_dir": str(layout.model_dir) if selection.models_3d else "",
            "datasheet": str(layout.datasheet_path or ""),
            "manifest": str(layout.manifest_path),
            "sym_table": str(layout.sym_table_path),
            "fp_table": str(layout.fp_table_path),
        }
    except KESError as exc:
        issues.append(ValidationIssue("DEST_INVALID", ValidationLevel.ERROR, "destination", str(exc)))
        return ZipValidationReport(can_import=False, issues=issues, manual_checks=list(MANDATORY_MANUAL_CHECKS))

    issues.extend(validate_zip_naming(config, selection))

    collisions = detect_zip_collisions(config, layout, selection, register_tables=target.register_tables)
    has_collisions = len(collisions) > 0
    for col in collisions:
        if target.collision_action == CollisionAction.OVERWRITE and col.code != "COLLISION_TABLE_NICK":
            issues.append(
                ValidationIssue(
                    col.code,
                    ValidationLevel.WARNING,
                    col.field,
                    f"{col.message} (Will overwrite existing entry)",
                    col.detail,
                )
            )
        else:
            issues.append(col)

    parsed_sym: ParsedSymbol | None = None
    sym_valid = selection.symbol is None
    if selection.symbol is not None:
        if prepared_sym is None or not prepared_sym.is_file() or prepared_sym.stat().st_size == 0:
            issues.append(
                ValidationIssue("SYM_MISSING", ValidationLevel.ERROR, "symbol_name", "Prepared .kicad_sym file is missing or empty.")
            )
        else:
            try:
                syms = parse_symbol_library(prepared_sym)
                parsed_sym = next((s for s in syms if s.name == config.symbol_name), None)
                if parsed_sym is None:
                    issues.append(
                        ValidationIssue(
                            "SYM_NAME_MISMATCH",
                            ValidationLevel.ERROR,
                            "symbol_name",
                            f"Symbol '{config.symbol_name}' missing inside {prepared_sym.name}.",
                        )
                    )
                else:
                    sym_valid = True
                    if selection.footprint is not None:
                        exp_fp = f"{config.footprint_library}:{config.footprint_name}"
                        if parsed_sym.footprint != exp_fp:
                            issues.append(
                                ValidationIssue(
                                    "SYM_FP_LINK_MISMATCH",
                                    ValidationLevel.ERROR,
                                    "footprint_name",
                                    f"Symbol Footprint '{parsed_sym.footprint}' != '{exp_fp}'.",
                                )
                            )
                            sym_valid = False
            except ParseError as exc:
                issues.append(
                    ValidationIssue("SYM_PARSE_FAIL", ValidationLevel.ERROR, "symbol_name", f"Symbol failed parsing: {exc}")
                )

    parsed_fp: ParsedFootprint | None = None
    fp_valid = selection.footprint is None
    if selection.footprint is not None:
        if prepared_fp is None or not prepared_fp.is_file() or prepared_fp.stat().st_size == 0:
            issues.append(
                ValidationIssue("FP_MISSING", ValidationLevel.ERROR, "footprint_name", "Prepared .kicad_mod file is missing or empty.")
            )
        else:
            try:
                parsed_fp = parse_footprint_file(prepared_fp)
                if parsed_fp.header_name != config.footprint_name or parsed_fp.file_path.stem != config.footprint_name:
                    issues.append(
                        ValidationIssue(
                            "FP_NAME_MISMATCH",
                            ValidationLevel.ERROR,
                            "footprint_name",
                            f"Footprint filename/header mismatch against '{config.footprint_name}'.",
                        )
                    )
                else:
                    fp_valid = True
            except ParseError as exc:
                issues.append(
                    ValidationIssue("FP_PARSE_FAIL", ValidationLevel.ERROR, "footprint_name", f"Footprint failed parsing: {exc}")
                )

    pin_pad: PinPadComparison | None = None
    if parsed_sym is not None and parsed_fp is not None:
        pin_pad = compare_pins_and_pads(parsed_sym, parsed_fp)
        if pin_pad.missing_pads_for_pins:
            issues.append(
                ValidationIssue(
                    "PIN_MISSING_PAD",
                    ValidationLevel.WARNING,
                    "footprint_name",
                    f"Symbol pin(s) without matching footprint pad: {', '.join(pin_pad.missing_pads_for_pins)}",
                )
            )
        if pin_pad.extra_numbered_pads:
            issues.append(
                ValidationIssue(
                    "PAD_EXTRA_NUMBERED",
                    ValidationLevel.WARNING,
                    "footprint_name",
                    f"Extra footprint pad(s) without symbol pin: {', '.join(pin_pad.extra_numbered_pads)}",
                )
            )
        if pin_pad.exposed_or_thermal_pads:
            issues.append(
                ValidationIssue(
                    "PAD_EXPOSED_THERMAL",
                    ValidationLevel.INFO,
                    "footprint_name",
                    f"Thermal / exposed pad(s) detected: {', '.join(pin_pad.exposed_or_thermal_pads)}",
                )
            )
        if pin_pad.mechanical_or_unnumbered_pads:
            issues.append(
                ValidationIssue(
                    "PAD_MECHANICAL",
                    ValidationLevel.INFO,
                    "footprint_name",
                    f"Mechanical / NPTH pad(s): {len(pin_pad.mechanical_or_unnumbered_pads)}",
                )
            )

    model_valid = True
    staged_by_name = {m.name: m for m in prepared_models}
    for mpath in prepared_models:
        minfo = inspect_3d_model(mpath)
        if not minfo.valid:
            model_valid = False
            issues.append(
                ValidationIssue("MODEL_INVALID", ValidationLevel.ERROR, "model_base_name", f"{mpath.name}: {minfo.error}")
            )

    if parsed_fp is not None:
        if not selection.models_3d and parsed_fp.models:
            model_valid = False
            issues.append(
                ValidationIssue(
                    "MODEL_BROKEN_REF",
                    ValidationLevel.ERROR,
                    "model_base_name",
                    f"Footprint retains unbundled model path(s): {', '.join(parsed_fp.models[:3])}",
                    "Select a 3D model or enable broken-reference stripping.",
                )
            )
        elif selection.models_3d:
            expected_prefix = "${KIPRJMOD}/" if target.scope == ImportScope.PROJECT else f"${{{GLOBAL_3D_ENV_VAR}}}/"
            for mref in parsed_fp.models:
                if _ABS_OS_PATH_RE.match(mref) or not mref.startswith(expected_prefix):
                    model_valid = False
                    issues.append(
                        ValidationIssue(
                            "MODEL_PATH_BAD",
                            ValidationLevel.ERROR,
                            "model_base_name",
                            f"Footprint model path '{mref}' is not '{expected_prefix}...'-relative.",
                        )
                    )
                    continue
                fname = Path(mref.replace("\\", "/")).name
                if fname not in staged_by_name:
                    model_valid = False
                    issues.append(
                        ValidationIssue(
                            "MODEL_FILE_MISSING",
                            ValidationLevel.ERROR,
                            "model_base_name",
                            f"Referenced 3D model '{fname}' missing from prepared models.",
                        )
                    )

    if cli is not None:
        tmp_cli = (prepared_sym or prepared_fp).parent / f"zcli_{uuid.uuid4().hex[:6]}" if (prepared_sym or prepared_fp) else None
        if tmp_cli is not None:
            if prepared_sym is not None and sym_valid:
                so = tmp_cli / "sym"
                so.mkdir(parents=True, exist_ok=True)
                s_res = cli.run(["sym", "export", "svg", "--output", so, prepared_sym])
                if not s_res.ok or not any(so.glob("*.svg")):
                    sym_valid = False
                    issues.append(
                        ValidationIssue("KICAD_CLI_SYM", ValidationLevel.ERROR, "symbol_name", f"kicad-cli failed validating symbol: {s_res.stderr.strip()}")
                    )
            if prepared_fp is not None and fp_valid:
                fo = tmp_cli / "fp"
                fo.mkdir(parents=True, exist_ok=True)
                f_res = cli.run(["fp", "export", "svg", "--output", fo, prepared_fp.parent])
                if not f_res.ok or not any(fo.glob("*.svg")):
                    fp_valid = False
                    issues.append(
                        ValidationIssue("KICAD_CLI_FP", ValidationLevel.ERROR, "footprint_name", f"kicad-cli failed validating footprint: {f_res.stderr.strip()}")
                    )

    can_import = not any(i.level == ValidationLevel.ERROR for i in issues)
    return ZipValidationReport(
        can_import=can_import,
        issues=issues,
        pin_pad=pin_pad,
        has_collisions=has_collisions,
        manual_checks=list(MANDATORY_MANUAL_CHECKS),
        planned_paths=planned_paths,
        symbol_valid=sym_valid,
        footprint_valid=fp_valid,
        model_valid=model_valid,
    )
