"""Manufacturing Center service (spec §16): gated pre-flight ERC/DRC + full fab package."""

from __future__ import annotations

import csv
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from core.exceptions import KESError
from core.services.bom_service import BOMReport, BOMService
from core.services.mechanical_service import MechanicalService
from core.services.pcb_service import PCBService
from core.services.schematic_service import SchematicService
from database.database import Database
from database.models import Project, ValidationReport
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_pcb import DRCSummary, inspect_board
from integrations.kicad_project import KiCadProject, backup_project
from integrations.kicad_schematic import ERCSummary


ROTATION_OFFSET_RULES: list[tuple[str, float]] = [
    ("sot-23", 180.0),
    ("sot23", 180.0),
    ("qfn", 270.0),
    ("soic", 90.0),
    ("tssop", 270.0),
]
_LCSC_PART_RE = re.compile(r"\b(C\d{4,})\b", re.IGNORECASE)


def _jlcpcb_rotation_offset(package_name: str) -> float:
    low = (package_name or "").lower()
    for token, offset in ROTATION_OFFSET_RULES:
        if token in low:
            return offset
    return 0.0


def export_turnkey_assembly_files(
    bom_report: BOMReport,
    pos_csv_path: Path,
    out_dir: Path,
    vendor: str = "jlcpcb",
) -> tuple[Path, Path]:
    """Generate turnkey SMT assembly BOM & CPL CSVs (e.g. JLCPCB / PCBWay format)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = vendor.strip().upper() or "JLCPCB"
    bom_path = out_dir / f"BOM_{tag}.csv"
    cpl_path = out_dir / f"CPL_{tag}.csv"

    with bom_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
        for line in bom_report.lines:
            lcsc = ""
            for cand in (line.supplier_part_number, line.part_number):
                m = _LCSC_PART_RE.search(cand or "")
                if m:
                    lcsc = m.group(1).upper()
                    break
            w.writerow([line.value, line.refs_str, line.footprint, lcsc])

    rows_cpl: list[list[str]] = []
    if pos_csv_path.is_file():
        with pos_csv_path.open("r", newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                ref = (row.get("Ref") or "").strip()
                if not ref:
                    continue
                pkg = (row.get("Package") or "").strip()
                x = (row.get("PosX") or "0").strip()
                y = (row.get("PosY") or "0").strip()
                side_raw = (row.get("Side") or "top").strip().lower()
                layer = "Bottom" if side_raw.startswith("bot") else "Top"
                try:
                    rot_val = (float(row.get("Rot") or "0") + _jlcpcb_rotation_offset(pkg)) % 360.0
                    rot_str = str(int(rot_val) if rot_val.is_integer() else round(rot_val, 2))
                except ValueError:
                    rot_str = (row.get("Rot") or "0").strip()
                x_str = x if x.endswith("mm") else f"{x}mm"
                y_str = y if y.endswith("mm") else f"{y}mm"
                rows_cpl.append([ref, x_str, y_str, layer, rot_str])

    with cpl_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        w.writerows(rows_cpl)

    return bom_path, cpl_path


@dataclass
class ManufacturingSettings:
    include_step: bool = True
    include_project_archive: bool = True
    include_jlcpcb_assembly: bool = True
    extra_layers: tuple[str, ...] = ("F.SilkS", "B.SilkS", "F.Mask", "B.Mask", "F.Paste", "B.Paste", "Edge.Cuts")
    override_violations_reason: str = ""  # empty -> block on ERC/DRC errors


@dataclass
class ManufacturingPackage:
    output_dir: Path
    package_zip: Path
    project_archive_zip: Path | None
    kicad_version: str
    erc: ERCSummary
    drc: DRCSummary
    generated_files: list[Path] = field(default_factory=list)


class ManufacturingService:
    def __init__(self, db: Database):
        self.db = db
        self.sch_svc = SchematicService(db)
        self.pcb_svc = PCBService(db)
        self.bom_svc = BOMService(db)
        self.mech_svc = MechanicalService()

    def generate_package(
        self,
        project: KiCadProject,
        cli: KiCadCLI,
        out_dir: Path,
        settings: ManufacturingSettings | None = None,
    ) -> ManufacturingPackage:
        settings = settings or ManufacturingSettings()
        if not project.root_schematic.is_file():
            raise KESError(f"Schematic missing: {project.root_schematic}")
        if not project.board_file.is_file():
            raise KESError(f"PCB missing: {project.board_file}")

        board = inspect_board(project.board_file)
        if board.outline_element_count == 0:
            raise KESError("Cannot export manufacturing files: PCB has no Edge.Cuts board outline.")

        # 1. Pre-flight ERC & DRC — NEVER suppress violations automatically (spec §16.4)
        erc, _, erc_path = self.sch_svc.run_erc(project, cli)
        drc, drc_path = self.pcb_svc.run_drc(project, cli)
        blocking = erc.error_count + drc.error_count + drc.unconnected_count
        if blocking > 0 and not settings.override_violations_reason.strip():
            raise KESError(
                f"Pre-flight blocked: {erc.error_count} ERC error(s), {drc.error_count} DRC error(s), "
                f"{drc.unconnected_count} unrouted net(s). Resolve in KiCad or record an explicit engineering waiver."
            )

        kicad_ver = cli.version()
        out_dir.mkdir(parents=True, exist_ok=True)
        gerber_dir = out_dir / "gerbers"
        drill_dir = out_dir / "drill"
        bom_dir = out_dir / "assembly"
        mech_dir = out_dir / "mechanical"
        rep_dir = out_dir / "reports"
        for d in (gerber_dir, drill_dir, bom_dir, mech_dir, rep_dir):
            d.mkdir(parents=True, exist_ok=True)

        # 2. Gerbers (confirmed board copper layers + standard mask/silk/paste/Edge.Cuts)
        plot_layers = [*board.copper_layers]
        for lyr in settings.extra_layers:
            if lyr in board.all_layers and lyr not in plot_layers:
                plot_layers.append(lyr)
        g_res = cli.run(
            ["pcb", "export", "gerbers", "--output", gerber_dir, "--layers", ",".join(plot_layers), project.board_file],
            check=True,
        )
        _ = g_res

        # 3. Excellon PTH/NPTH drill files + drill report
        drill_report = rep_dir / "drill_report.rpt"
        cli.run(
            [
                "pcb",
                "export",
                "drill",
                "--output",
                drill_dir,
                "--excellon-units",
                "mm",
                "--excellon-separate-th",
                "--generate-report",
                "--report-path",
                drill_report,
                project.board_file,
            ],
            check=True,
        )

        # 4. Component position (centroid) CSV + BOM CSV & XLSX
        pos_csv = bom_dir / f"{project.name}_positions_mm.csv"
        cli.run(
            [
                "pcb",
                "export",
                "pos",
                "--format",
                "csv",
                "--units",
                "mm",
                "--side",
                "both",
                "--exclude-dnp",
                "--output",
                pos_csv,
                project.board_file,
            ],
            check=True,
        )
        bom_report = self.bom_svc.generate_bom(project)
        bom_csv = self.bom_svc.export_csv(bom_report, bom_dir / f"{project.name}_BOM.csv")
        bom_xlsx = self.bom_svc.export_xlsx(bom_report, bom_dir / f"{project.name}_BOM.xlsx")
        turnkey_files: list[Path] = []
        if settings.include_jlcpcb_assembly:
            t_bom, t_cpl = export_turnkey_assembly_files(bom_report, pos_csv, bom_dir, vendor="jlcpcb")
            turnkey_files.extend([t_bom, t_cpl])

        # 5. STEP mechanical model
        step_file: Path | None = None
        if settings.include_step:
            step_file = self.mech_svc.export_step(project, mech_dir / f"{project.name}.step", cli)

        # 6. Copy ERC/DRC reports & write fabrication notes with KiCad version + disclaimer
        (rep_dir / erc_path.name).write_bytes(erc_path.read_bytes())
        (rep_dir / drc_path.name).write_bytes(drc_path.read_bytes())
        fab_notes = out_dir / "fabrication_notes.md"
        waiver_line = (
            f"- **Engineering Waiver:** {settings.override_violations_reason}\n"
            if settings.override_violations_reason.strip()
            else "- **Engineering Waiver:** None (clean pre-flight)\n"
        )
        fab_notes.write_text(
            f"# Fabrication & Release Record — {project.name}\n\n"
            f"- **Generated (local):** {datetime.now().isoformat(timespec='seconds')}\n"
            f"- **KiCad CLI Version:** {kicad_ver}\n"
            f"- **Board Dimensions:** {board.width_mm} x {board.height_mm} mm\n"
            f"- **Board Thickness:** {board.thickness_mm} mm\n"
            f"- **Copper Layers ({len(board.copper_layers)}):** {', '.join(board.copper_layers)}\n"
            f"- **Plotted Layers:** {', '.join(plot_layers)}\n"
            f"- **ERC Status:** {erc.error_count} error(s), {erc.warning_count} warning(s)\n"
            f"- **DRC Status:** {drc.error_count} error(s), {drc.warning_count} warning(s), {drc.unconnected_count} unrouted\n"
            f"{waiver_line}\n"
            "> Final fabrication and assembly approval belongs solely to the responsible engineer and manufacturer.\n",
            encoding="utf-8",
        )

        # 7. Verify all expected outputs exist and are non-empty (spec §16.4)
        gerber_files = [p for p in sorted(gerber_dir.iterdir()) if p.is_file()]
        drill_files = [p for p in sorted(drill_dir.iterdir()) if p.is_file()]
        if not gerber_files:
            raise KESError("Gerber plot directory is empty")
        if not drill_files:
            raise KESError("Drill output directory is empty")

        must_exist = [*gerber_files, *drill_files, pos_csv, bom_csv, bom_xlsx, fab_notes]
        if step_file is not None:
            must_exist.append(step_file)
        for f in must_exist:
            if not f.is_file() or f.stat().st_size == 0:
                raise KESError(f"Required manufacturing output is missing or empty: {f}")

        # 8. Optional project archive + final release ZIP
        archive_zip: Path | None = None
        if settings.include_project_archive:
            archive_zip = backup_project(project, label="release_archive", dest_dir=out_dir)

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        pkg_zip = out_dir / f"{project.name}_manufacturing_{stamp}.zip"
        all_files = [p for p in sorted(out_dir.rglob("*")) if p.is_file() and p != pkg_zip]
        with zipfile.ZipFile(pkg_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for f in all_files:
                zf.write(f, f.relative_to(out_dir).as_posix())

        with self.db.session() as s:
            proj_row = s.execute(
                select(Project).where(Project.project_file == str(project.project_file))
            ).scalar_one_or_none()
            if proj_row:
                s.add(
                    ValidationReport(
                        project_id=proj_row.id,
                        report_type="export",
                        status="ok" if blocking == 0 else "warnings",
                        summary=f"Manufacturing package ({len(all_files)} files, KiCad {kicad_ver})",
                        report_path=str(pkg_zip),
                    )
                )

        return ManufacturingPackage(
            output_dir=out_dir,
            package_zip=pkg_zip,
            project_archive_zip=archive_zip,
            kicad_version=kicad_ver,
            erc=erc,
            drc=drc,
            generated_files=all_files,
        )
