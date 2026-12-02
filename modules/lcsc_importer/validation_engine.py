"""Pre-installation validation engine for LCSC imports (KES v2.1)."""

from __future__ import annotations

import re
import uuid
from collections import Counter
from pathlib import Path

from core.exceptions import KESError, ParseError
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_library_parser import (
    ParsedFootprint,
    ParsedSymbol,
    parse_footprint_file,
    parse_symbol_library,
)
from integrations.sexpr import find_children, parse_sexpr, text_of
from modules.lcsc_importer.model_path_manager import (
    GLOBAL_3D_ENV_VAR,
    resolve_destination_layout,
)
from modules.lcsc_importer.models import (
    CollisionAction,
    ImportScope,
    ImportTarget,
    NamingConfig,
    PinPadComparison,
    StagedAssets,
    ValidationIssue,
    ValidationLevel,
    ValidationReport,
)
from modules.lcsc_importer.naming_manager import detect_collisions, validate_naming

MANDATORY_MANUAL_CHECKS = [
    "Pin numbering and electrical pin types against manufacturer datasheet",
    "Pad dimensions, pitch, and land pattern geometry",
    "Package outline silkscreen, polarity marker, and Pin 1 indicator",
    "Courtyard clearance and component keep-out bounds",
    "Solder mask expansion and solder paste stencil openings",
    "3D model orientation, offset, rotation, and seating height on PCB",
]

THERMAL_EXPOSED_NAMES = {"EP", "PAD", "TAB", "EXP", "TH", "THERMAL", "HEAT", "HEATSINK", "SHIELD"}
THERMAL_PREFIXES = ("EP", "MH", "MP", "TAB", "SHIELD")
_ABS_OS_PATH_RE = re.compile(r"^[A-Za-z]:[/\\]|^/")


def _is_thermal_or_exposed(pad_num: str) -> bool:
    up = pad_num.strip().upper()
    if up in THERMAL_EXPOSED_NAMES:
        return True
    return any(up.startswith(pfx) for pfx in THERMAL_PREFIXES)


def compare_pins_and_pads(symbol: ParsedSymbol, footprint: ParsedFootprint) -> PinPadComparison:
    """Compare symbol pin numbers against footprint pad numbers without altering pads."""
    raw_pads: list[tuple[str, str]] = []
    try:
        tree = parse_sexpr(footprint.file_path.read_text(encoding="utf-8"))
        for pad_node in find_children(tree, "pad"):
            pnum = text_of(pad_node[1]) if len(pad_node) >= 2 and not isinstance(pad_node[1], list) else ""
            ptype = text_of(pad_node[2]) if len(pad_node) >= 3 and not isinstance(pad_node[2], list) else ""
            raw_pads.append((pnum, ptype))
    except (OSError, ParseError):
        raw_pads = [(p, "smd") for p in footprint.pad_numbers]

    sym_pins = [p.number.strip() for p in symbol.pins]
    non_empty_sym = [p for p in sym_pins if p]
    sym_set = set(non_empty_sym)

    mechanical: list[str] = []
    exposed: list[str] = []
    numbered_pads: list[str] = []
    for pnum, ptype in raw_pads:
        clean = pnum.strip()
        if not clean or ptype == "np_thru_hole":
            mechanical.append(clean or "(unnumbered NPTH)")
            continue
        numbered_pads.append(clean)
        if clean not in sym_set and _is_thermal_or_exposed(clean):
            exposed.append(clean)

    fp_set = set(numbered_pads)
    missing_pads = sorted({p for p in non_empty_sym if p not in fp_set})
    extra_numbered = sorted({p for p in numbered_pads if p not in sym_set and not _is_thermal_or_exposed(p)})

    pin_counts = Counter(non_empty_sym)
    pad_counts = Counter(numbered_pads)
    dup_pins = sorted(k for k, v in pin_counts.items() if v > 1)
    dup_pads = sorted(k for k, v in pad_counts.items() if v > 1)

    return PinPadComparison(
        symbol_pins=non_empty_sym,
        footprint_pads=numbered_pads,
        missing_pads_for_pins=missing_pads,
        extra_numbered_pads=extra_numbered,
        exposed_or_thermal_pads=sorted(set(exposed)),
        mechanical_or_unnumbered_pads=mechanical,
        duplicate_pins=dup_pins,
        duplicate_pads=dup_pads,
    )


def validate_staged_import(
    assets: StagedAssets,
    prepared_sym: Path | None,
    prepared_fp: Path | None,
    prepared_models: list[Path],
    config: NamingConfig,
    target: ImportTarget,
    cli: KiCadCLI | None = None,
) -> ValidationReport:
    """Run all Stage 5 validation checks before permitting final installation."""
    issues: list[ValidationIssue] = []

    try:
        layout = resolve_destination_layout(config, target)
        planned_paths = {
            "library_root": str(layout.library_root),
            "symbol_lib": str(layout.symbol_lib_path),
            "footprint_dir": str(layout.footprint_lib_dir),
            "footprint_file": str(layout.footprint_file_path),
            "model_dir": str(layout.model_dir),
            "manifest": str(layout.manifest_path),
            "sym_table": str(layout.sym_table_path),
            "fp_table": str(layout.fp_table_path),
        }
    except KESError as exc:
        issues.append(ValidationIssue("DEST_INVALID", ValidationLevel.ERROR, "destination", str(exc)))
        return ValidationReport(
            can_import=False,
            issues=issues,
            manual_checks=list(MANDATORY_MANUAL_CHECKS),
        )

    has_models = len(prepared_models) > 0
    issues.extend(validate_naming(config, has_models=has_models))

    # Collision check
    model_exts = sorted({m.suffix.lower() for m in prepared_models})
    collisions = detect_collisions(
        config,
        target_sym_lib=layout.symbol_lib_path,
        target_fp_dir=layout.footprint_lib_dir,
        target_model_dir=layout.model_dir,
        model_exts=model_exts,
        sym_table=layout.sym_table_path if target.register_tables else None,
        fp_table=layout.fp_table_path if target.register_tables else None,
        expected_sym_uri=layout.sym_table_uri,
        expected_fp_uri=layout.fp_table_uri,
    )
    has_collisions = len(collisions) > 0
    if has_collisions:
        for col in collisions:
            if target.collision_action == CollisionAction.OVERWRITE and col.code != "COLLISION_TABLE_NICK":
                issues.append(
                    ValidationIssue(
                        col.code,
                        ValidationLevel.WARNING,
                        col.field,
                        f"{col.message} (Will overwrite existing item per user confirmation)",
                        col.detail,
                    )
                )
            else:
                issues.append(col)

    # Parse checks
    parsed_sym: ParsedSymbol | None = None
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
                        f"Renamed symbol '{config.symbol_name}' not found inside prepared {prepared_sym.name}.",
                    )
                )
        except ParseError as exc:
            issues.append(
                ValidationIssue("SYM_PARSE_FAIL", ValidationLevel.ERROR, "symbol_name", f"Symbol library failed parsing: {exc}")
            )

    parsed_fp: ParsedFootprint | None = None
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
                        f"Footprint filename ({parsed_fp.file_path.stem}) or header ({parsed_fp.header_name}) does not match '{config.footprint_name}'.",
                    )
                )
        except ParseError as exc:
            issues.append(
                ValidationIssue("FP_PARSE_FAIL", ValidationLevel.ERROR, "footprint_name", f"Footprint failed parsing: {exc}")
            )

    # Cross-reference check: symbol Footprint == <FpLib>:<FpName>
    expected_fp_ref = f"{config.footprint_library_nickname}:{config.footprint_name}"
    if parsed_sym is not None and parsed_sym.footprint != expected_fp_ref:
        issues.append(
            ValidationIssue(
                "SYM_FP_LINK_MISMATCH",
                ValidationLevel.ERROR,
                "footprint_name",
                f"Symbol Footprint property '{parsed_sym.footprint}' does not match '{expected_fp_ref}'.",
            )
        )

    # Pin vs Pad comparison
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
                    "Inspect pin/pad numbering carefully before placing on PCB.",
                )
            )
        if pin_pad.extra_numbered_pads:
            issues.append(
                ValidationIssue(
                    "PAD_EXTRA_NUMBERED",
                    ValidationLevel.WARNING,
                    "footprint_name",
                    f"Extra footprint pad(s) without symbol pin: {', '.join(pin_pad.extra_numbered_pads)}",
                    "Verify whether these are NC, shield, or multi-pad pins.",
                )
            )
        if pin_pad.exposed_or_thermal_pads:
            issues.append(
                ValidationIssue(
                    "PAD_EXPOSED_THERMAL",
                    ValidationLevel.INFO,
                    "footprint_name",
                    f"Exposed / thermal pad(s) detected: {', '.join(pin_pad.exposed_or_thermal_pads)}",
                )
            )
        if pin_pad.mechanical_or_unnumbered_pads:
            issues.append(
                ValidationIssue(
                    "PAD_MECHANICAL",
                    ValidationLevel.INFO,
                    "footprint_name",
                    f"Mechanical / NPTH pad(s) detected: {len(pin_pad.mechanical_or_unnumbered_pads)}",
                )
            )
        if pin_pad.duplicate_pins:
            issues.append(
                ValidationIssue(
                    "DUP_SYMBOL_PINS",
                    ValidationLevel.INFO,
                    "symbol_name",
                    f"Repeated pin number(s) in symbol: {', '.join(pin_pad.duplicate_pins)}",
                )
            )

    # 3D model path validation & missing-3D policy
    missing_3d_confirm = False
    staged_by_name = {m.name: m for m in prepared_models}
    if not assets.model_files and not has_models:
        missing_3d_confirm = not target.allow_without_3d
        issues.append(
            ValidationIssue(
                "MODEL_3D_MISSING",
                ValidationLevel.WARNING if target.allow_without_3d else ValidationLevel.ERROR,
                "model_base_name",
                "No 3D model (.step/.wrl) was provided by EasyEDA for this part.",
                "Enable 'Proceed without 3D model' to import symbol & footprint only." if not target.allow_without_3d else "Importing without 3D model per user confirmation.",
            )
        )

    if parsed_fp is not None:
        expected_prefix = "${KIPRJMOD}/" if target.scope == ImportScope.PROJECT else f"${{{GLOBAL_3D_ENV_VAR}}}/"
        for mref in parsed_fp.models:
            if _ABS_OS_PATH_RE.match(mref):
                issues.append(
                    ValidationIssue(
                        "MODEL_ABS_PATH",
                        ValidationLevel.ERROR,
                        "model_base_name",
                        f"Footprint retains absolute 3D model path: {mref}",
                    )
                )
                continue
            if not mref.startswith(expected_prefix):
                issues.append(
                    ValidationIssue(
                        "MODEL_VAR_MISMATCH",
                        ValidationLevel.ERROR,
                        "model_base_name",
                        f"3D model path '{mref}' does not start with '{expected_prefix}'.",
                    )
                )
                continue
            fname = Path(mref.replace("\\", "/")).name
            staged_file = staged_by_name.get(fname)
            if staged_file is None or not staged_file.is_file() or staged_file.stat().st_size == 0:
                issues.append(
                    ValidationIssue(
                        "MODEL_FILE_MISSING",
                        ValidationLevel.ERROR,
                        "model_base_name",
                        f"Referenced 3D model file '{fname}' is missing or empty.",
                    )
                )

    # Optional real KiCad CLI syntax validation when available
    if cli is not None and prepared_sym is not None and prepared_fp is not None:
        tmp_cli_out = prepared_sym.parent / f"cli_val_{uuid.uuid4().hex[:6]}"
        sym_out = tmp_cli_out / "sym"
        fp_out = tmp_cli_out / "fp"
        sym_out.mkdir(parents=True, exist_ok=True)
        fp_out.mkdir(parents=True, exist_ok=True)
        s_res = cli.run(["sym", "export", "svg", "--output", sym_out, prepared_sym])
        if not s_res.ok or not any(sym_out.glob("*.svg")):
            issues.append(
                ValidationIssue(
                    "KICAD_CLI_SYM_FAIL",
                    ValidationLevel.ERROR,
                    "symbol_name",
                    f"KiCad CLI failed validating {prepared_sym.name}: {s_res.stderr.strip() or '0 SVGs'}",
                )
            )
        f_res = cli.run(["fp", "export", "svg", "--output", fp_out, prepared_fp.parent])
        if not f_res.ok or not any(fp_out.glob("*.svg")):
            issues.append(
                ValidationIssue(
                    "KICAD_CLI_FP_FAIL",
                    ValidationLevel.ERROR,
                    "footprint_name",
                    f"KiCad CLI failed validating {prepared_fp.name}: {f_res.stderr.strip() or '0 SVGs'}",
                )
            )

    can_import = not any(i.level == ValidationLevel.ERROR for i in issues)
    return ValidationReport(
        can_import=can_import,
        issues=issues,
        pin_pad=pin_pad,
        manual_checks=list(MANDATORY_MANUAL_CHECKS),
        has_collisions=has_collisions,
        missing_3d_requires_confirmation=missing_3d_confirm,
        planned_paths=planned_paths,
    )
