"""Portable library-table & native `.kicad_sym` / `.kicad_mod` validator (§14)."""

from __future__ import annotations

from pathlib import Path

from core.exceptions import KESError
from integrations.kicad_library_parser import parse_footprint_file, parse_symbol_library
from integrations.library_tables import read_library_table
from modules.project_dependency_manager.models import CheckState, ExportMode, ValidationCheck


def validate_exported_libraries(export_root: Path, mode: ExportMode) -> ValidationCheck:
    if mode == ExportMode.PROJECT_FILES_ONLY:
        return ValidationCheck(
            "Portable library tables & library syntax",
            CheckState.NOT_TESTED,
            "No portable libraries generated in Project-Files-Only mode.",
        )

    errors: list[str] = []
    for kind, fname in (("sym", "sym-lib-table"), ("fp", "fp-lib-table")):
        tbl = export_root / fname
        if not tbl.is_file():
            errors.append(f"Missing {fname}")
            continue
        try:
            _, entries = read_library_table(tbl, kind)  # type: ignore[arg-type]
        except KESError as exc:
            errors.append(str(exc))
            continue
        nicks = [e.name for e in entries]
        if len(nicks) != len(set(nicks)):
            errors.append(f"Duplicate library nicknames in {fname}")
        for e in entries:
            if not e.uri.startswith("${KIPRJMOD}/"):
                errors.append(f"{fname} entry '{e.name}' is not ${{KIPRJMOD}}-relative: {e.uri}")
                continue
            target = export_root / e.uri[len("${KIPRJMOD}/") :]
            if kind == "sym" and not target.is_file():
                errors.append(f"Missing symbol library target: {e.uri}")
            elif kind == "fp" and not target.is_dir():
                errors.append(f"Missing footprint library target: {e.uri}")

    sym_dir = export_root / "Libraries" / "Symbols"
    if sym_dir.is_dir():
        for sf in sorted(sym_dir.glob("*.kicad_sym")):
            try:
                parse_symbol_library(sf)
            except KESError as exc:
                errors.append(f"{sf.name}: {exc}")

    fp_dir = export_root / "Libraries" / "Footprints"
    if fp_dir.is_dir():
        for mf in sorted(fp_dir.rglob("*.kicad_mod")):
            try:
                parse_footprint_file(mf)
            except KESError as exc:
                errors.append(f"{mf.name}: {exc}")

    if errors:
        return ValidationCheck("Portable library tables & library syntax", CheckState.FAILED, "; ".join(errors[:6]))
    return ValidationCheck(
        "Portable library tables & library syntax",
        CheckState.PASSED,
        "All library tables and collected .kicad_sym / .kicad_mod files parsed cleanly.",
    )
