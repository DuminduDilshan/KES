"""PCB Layout Assistant service (spec §12): read-only inspection, grouping & DRC."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from sqlalchemy import select

from core import paths
from core.exceptions import KESError
from database.database import Database
from database.models import Project, ValidationReport
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_pcb import BoardInspection, DRCSummary, inspect_board, parse_drc_json
from integrations.kicad_project import KiCadProject

REVIEW_CHECKLIST = [
    "Board outline (Edge.Cuts) is closed and matches mechanical drawing.",
    "Mounting holes and keep-out zones have required clearance from copper.",
    "Decoupling capacitors are placed immediately adjacent to IC power pins.",
    "High-current power paths meet IPC trace-width / copper-pour thermal limits.",
    "Connectors face accessible board edges with mating clearance verified.",
    "Crystal / high-speed differential traces have continuous reference plane underneath.",
    "Analog and switching power return currents do not share sensitive ground paths.",
    "DRC reports 0 errors and 0 unrouted nets.",
]


class PCBService:
    def __init__(self, db: Database):
        self.db = db

    def inspect_project_board(self, project: KiCadProject) -> tuple[BoardInspection, dict[str, list[str]], list[str]]:
        if not project.board_file.is_file():
            raise KESError(f"PCB file not found: {project.board_file}")
        info = inspect_board(project.board_file)
        groups: dict[str, list[str]] = defaultdict(list)
        notes: list[str] = []

        if info.outline_element_count == 0:
            notes.append("No Edge.Cuts board outline elements found.")
        for fp in info.footprints:
            m = re.match(r"^([A-Za-z]+)", fp.reference)
            prefix = m.group(1) if m else "Other"
            groups[prefix].append(fp.reference or fp.footprint_id)
            if not fp.models and not fp.is_mounting_hole:
                notes.append(f"Footprint {fp.reference or fp.footprint_id} has no 3D model reference.")

        return info, dict(sorted(groups.items())), notes

    def run_drc(self, project: KiCadProject, cli: KiCadCLI) -> tuple[DRCSummary, Path]:
        if not project.board_file.is_file():
            raise KESError(f"PCB file not found: {project.board_file}")
        rep_dir = paths.app_data_dir() / "reports"
        rep_dir.mkdir(parents=True, exist_ok=True)
        rep = rep_dir / f"drc_{project.name}.json"
        res = cli.run(
            [
                "pcb",
                "drc",
                "--format",
                "json",
                "--severity-all",
                "--schematic-parity",
                "--output",
                rep,
                project.board_file,
            ]
        )
        if not rep.is_file():
            raise KESError(f"DRC failed to generate report: {res.stderr.strip()}")
        summary = parse_drc_json(rep)
        with self.db.session() as s:
            proj_row = s.execute(
                select(Project).where(Project.project_file == str(project.project_file))
            ).scalar_one_or_none()
            if proj_row:
                bad = summary.error_count + summary.unconnected_count
                status = "errors" if bad else ("warnings" if summary.warning_count else "ok")
                s.add(
                    ValidationReport(
                        project_id=proj_row.id,
                        report_type="drc",
                        status=status,
                        summary=(
                            f"DRC: {summary.error_count} error(s), {summary.warning_count} warning(s), "
                            f"{summary.unconnected_count} unconnected"
                        ),
                        report_path=str(rep),
                    )
                )
        return summary, rep
