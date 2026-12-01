"""3D & Mechanical Integration service (spec §15)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from core.exceptions import KESError
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_pcb import BoardInspection, PlacedFootprintInfo, inspect_board
from integrations.kicad_project import KiCadProject


@dataclass
class MechanicalAudit:
    board: BoardInspection
    missing_3d_refs: list[str] = field(default_factory=list)
    vrml_only_refs: list[str] = field(default_factory=list)
    connectors: list[PlacedFootprintInfo] = field(default_factory=list)
    mounting_holes: list[PlacedFootprintInfo] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class MechanicalService:
    def audit_board(self, project: KiCadProject) -> MechanicalAudit:
        if not project.board_file.is_file():
            raise KESError(f"PCB file not found: {project.board_file}")
        board = inspect_board(project.board_file)
        audit = MechanicalAudit(board=board)

        if board.outline_element_count == 0:
            audit.warnings.append("Board has no Edge.Cuts outline — mechanical envelope undefined.")

        for fp in board.footprints:
            ref_u = fp.reference.upper()
            if fp.is_mounting_hole:
                audit.mounting_holes.append(fp)
                continue
            if ref_u.startswith(("J", "P", "CN", "USB")):
                audit.connectors.append(fp)
            if not fp.models:
                audit.missing_3d_refs.append(fp.reference or fp.footprint_id)
            elif all(m.lower().endswith(".wrl") for m in fp.models):
                audit.vrml_only_refs.append(fp.reference or fp.footprint_id)

        if audit.vrml_only_refs:
            audit.warnings.append(
                "VRML (.wrl) models will not appear as solid geometry in SolidWorks/MCAD STEP unless matching .step files exist: "
                + ", ".join(audit.vrml_only_refs)
            )
        audit.warnings.append(
            "Reminder: 3D preview is not proof of manufacturing fit — verify heights and connector mating against mechanical drawings."
        )
        return audit

    def export_step(self, project: KiCadProject, out_file: Path, cli: KiCadCLI, board_only: bool = False) -> Path:
        if not project.board_file.is_file():
            raise KESError(f"PCB file not found: {project.board_file}")
        out_file.parent.mkdir(parents=True, exist_ok=True)
        args: list[str | Path] = ["pcb", "export", "step", "--force", "--subst-models", "--output", out_file]
        if board_only:
            args.append("--board-only")
        args.append(project.board_file)
        res = cli.run(args)
        if not out_file.is_file() or out_file.stat().st_size == 0:
            raise KESError(f"STEP export failed ({res.returncode}): {res.stderr.strip()}")
        return out_file
