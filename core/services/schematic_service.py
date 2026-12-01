"""Schematic Assistant service (spec §10): review, pin inspection, annotation, ERC & undo."""

from __future__ import annotations

import shutil
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select

from core import paths
from core.exceptions import KESError
from core.logging_config import get_logger
from core.services.component_service import ComponentDetail
from database.database import Database
from database.models import Project, ValidationReport
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_library_parser import PinInfo, parse_symbol_library
from integrations.kicad_project import KiCadProject, backup_project
from integrations.kicad_schematic import (
    ERCSummary,
    ERCViolation,
    PlacedSymbolInfo,
    annotate_unannotated_symbols,
    collect_project_references,
    inspect_schematic,
    parse_erc_json,
)

log = get_logger("schematic_service")

ERC_CAUSE_HINTS: dict[str, str] = {
    "pin_not_connected": "A symbol or hierarchical sheet pin has no wire or no-connect (X) marker attached.",
    "pin_not_driven": "An input power/signal pin is on a net with no power_out/output driver (consider PWR_FLAG if externally powered).",
    "power_pin_not_driven": "A power_in pin has no active power_out or PWR_FLAG driving its net.",
    "conflict_problem_between_pins": "Two output or power_out pins drive the same net and may short together.",
    "unconnected_wire_endpoint": "A wire ends in free space without meeting a pin, junction or label.",
    "endpoint_off_grid": "A pin or wire endpoint does not lie on KiCad's 50-mil (1.27 mm) schematic grid.",
    "isolated_pin_label": "A net or hierarchical label connects to only a single pin — check for typos in net names.",
    "duplicate_reference": "Two symbols share the same reference designator; re-annotate before updating PCB.",
    "missing_unit": "Not all units of a multi-unit symbol (e.g. power unit) are placed on the schematic.",
}


@dataclass
class GroupedERC:
    vtype: str
    severity: str
    count: int
    likely_cause: str
    violations: list[ERCViolation] = field(default_factory=list)


@dataclass
class SchematicReview:
    sheets: list[Path]
    placed_symbols: list[tuple[str, PlacedSymbolInfo]]  # (sheet_filename, symbol)
    missing_footprints: list[str]
    unannotated_refs: list[str]
    duplicate_refs: list[str]


class SchematicService:
    def __init__(self, db: Database):
        self.db = db
        self.last_backup: Path | None = None

    def inspect_component_pins(self, detail: ComponentDetail) -> tuple[list[PinInfo], list[str]]:
        warnings: list[str] = []
        comp = detail.component
        if not comp.footprint_name:
            warnings.append(f"Component '{comp.part_number}' has no footprint associated.")
        if not detail.symbol_lib_path or not Path(detail.symbol_lib_path).is_file():
            warnings.append("Symbol library file is missing on disk.")
            return [], warnings
        syms = {s.name: s for s in parse_symbol_library(detail.symbol_lib_path)}
        sym = syms.get(comp.symbol_name)
        if sym is None:
            warnings.append(f"Symbol '{comp.symbol_name}' not found in library.")
            return [], warnings
        return sym.pins, warnings

    def review_project(self, project: KiCadProject) -> SchematicReview:
        sheets = project.schematic_files()
        placed: list[tuple[str, PlacedSymbolInfo]] = []
        missing_fp: list[str] = []
        unannotated: list[str] = []
        seen_ref_units: dict[tuple[str, int], int] = defaultdict(int)

        for sch in sheets:
            info = inspect_schematic(sch)
            for sym in info.symbols:
                if sym.reference.startswith("#"):
                    continue
                placed.append((sch.name, sym))
                if "?" in sym.reference:
                    unannotated.append(f"{sch.name}: {sym.reference} ({sym.value})")
                else:
                    seen_ref_units[(sym.reference, sym.unit)] += 1
                if sym.on_board and not sym.dnp and not sym.footprint.strip():
                    missing_fp.append(f"{sch.name}: {sym.reference} ({sym.value})")

        dups = sorted({ref for (ref, _unit), cnt in seen_ref_units.items() if cnt > 1})
        return SchematicReview(
            sheets=sheets,
            placed_symbols=placed,
            missing_footprints=missing_fp,
            unannotated_refs=unannotated,
            duplicate_refs=dups,
        )

    def annotate_project(self, project: KiCadProject) -> tuple[dict[str, str], Path]:
        """Back up ``project`` and number all ``R?`` / ``U?`` references safely."""
        bzip = backup_project(project, label="pre_annotate")
        self.last_backup = bzip
        used = collect_project_references(project.schematic_files())
        all_assigned: dict[str, str] = {}
        for sch in project.schematic_files():
            assigned = annotate_unannotated_symbols(sch, used)
            used.update(assigned.values())
            all_assigned.update({f"{sch.name}:{k}": v for k, v in assigned.items()})
        return all_assigned, bzip

    def undo_from_backup(self, project: KiCadProject, backup_zip: Path | None = None) -> list[Path]:
        """Restore ``project`` files in-place from ``backup_zip`` (or ``last_backup``)."""
        bzip = backup_zip or self.last_backup
        if bzip is None or not bzip.is_file():
            raise KESError("No backup archive available to restore")
        staging = paths.staging_dir() / f"restore_{project.name}"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)
        root = staging.resolve()
        try:
            with zipfile.ZipFile(bzip) as zf:
                for info in zf.infolist():
                    out = (staging / info.filename).resolve()
                    if root not in out.parents:
                        raise KESError(f"Unsafe path in backup: {info.filename}")
                    zf.extract(info, staging)
            # Remove current project files (e.g. newly added sub-sheets) then copy backup back
            for cur in project.related_files():
                cur.unlink(missing_ok=True)
            restored: list[Path] = []
            for f in sorted(staging.rglob("*")):
                if f.is_file():
                    rel = f.relative_to(staging)
                    dest = project.directory / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, dest)
                    restored.append(dest)
            return restored
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def run_erc(self, project: KiCadProject, cli: KiCadCLI) -> tuple[ERCSummary, list[GroupedERC], Path]:
        if not project.root_schematic.is_file():
            raise KESError(f"Root schematic missing: {project.root_schematic}")
        rep_dir = paths.app_data_dir() / "reports"
        rep_dir.mkdir(parents=True, exist_ok=True)
        rep = rep_dir / f"erc_{project.name}.json"
        res = cli.run_erc(project.root_schematic, rep)
        if not rep.is_file():
            raise KESError(f"ERC did not produce a report: {res.stderr.strip()}")
        summary = parse_erc_json(rep)
        grouped = group_erc_violations(summary)

        with self.db.session() as s:
            proj_row = s.execute(
                select(Project).where(Project.project_file == str(project.project_file))
            ).scalar_one_or_none()
            if proj_row:
                status = "errors" if summary.error_count else ("warnings" if summary.warning_count else "ok")
                s.add(
                    ValidationReport(
                        project_id=proj_row.id,
                        report_type="erc",
                        status=status,
                        summary=f"ERC: {summary.error_count} error(s), {summary.warning_count} warning(s)",
                        report_path=str(rep),
                    )
                )
        return summary, grouped, rep


def group_erc_violations(summary: ERCSummary) -> list[GroupedERC]:
    buckets: dict[tuple[str, str], list[ERCViolation]] = defaultdict(list)
    for v in summary.violations:
        buckets[(v.type, v.severity)].append(v)
    out: list[GroupedERC] = []
    for (vtype, sev), items in sorted(buckets.items(), key=lambda kv: (kv[0][1] != "error", kv[0][0])):
        cause = ERC_CAUSE_HINTS.get(vtype, "Inspect the highlighted net or symbol pin in KiCad Schematic Editor.")
        out.append(GroupedERC(vtype=vtype, severity=sev, count=len(items), likely_cause=cause, violations=items))
    return out
