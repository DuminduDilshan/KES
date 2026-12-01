"""Circuit Block Manager service (spec §9).

Supports:
- Saving and importing reusable circuit block packages (spec §9.3 / §9.4).
- Checking library dependencies before insertion.
- Inserting a block into a KiCad project as a native hierarchical sheet:
  1. Backs up the destination project.
  2. Runs ERC before insertion (when KiCad CLI is available).
  3. Copies bundled library dependencies and registers them in project tables.
  4. Copies the block schematic into the project, resolves reference designator
     conflicts, updates symbol instance paths and adds a ``(sheet ...)`` block
     with matching hierarchical pins to the root schematic.
  5. Runs ERC after insertion and records a comparison report.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from core import paths
from core.exceptions import KESError
from core.logging_config import get_logger
from database.database import Database
from database.models import BlockDependency, CircuitBlock, Project, ValidationReport
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_project import KiCadProject, backup_project
from integrations.kicad_schematic import (
    ERCSummary,
    add_hierarchical_sheet_to_root,
    collect_project_references,
    inspect_schematic,
    parse_erc_json,
    prepare_subsheet_for_project,
)
from integrations.library_tables import LibraryEntry, read_library_table, register_libraries, uri_for_project

log = get_logger("circuit_blocks")

MANIFEST_NAME = "block.json"


class BlockManifest(BaseModel):
    slug: str
    name: str
    version: str = "1.0.0"
    category: str = "Power"
    description: str = ""
    intended_application: str = ""
    input_voltage_range: str = ""
    output_limits: str = ""
    external_connections: list[str] = Field(default_factory=list)
    datasheet_refs: list[str] = Field(default_factory=list)
    verified_status: str = "unverified"
    known_limitations: str = ""
    revision_history: str = "1.0.0 Initial block"
    schematic_relpath: str = "circuit.kicad_sch"


@dataclass
class BlockInsertionReport:
    sheet_name: str
    sheet_file: Path
    sheet_uuid: str
    backup_zip: Path
    renamed_references: dict[str, str] = field(default_factory=dict)
    registered_dependencies: list[str] = field(default_factory=list)
    missing_dependencies: list[str] = field(default_factory=list)
    erc_before: ERCSummary | None = None
    erc_after: ERCSummary | None = None


def blocks_store_dir() -> Path:
    d = paths.app_data_dir() / "circuit_blocks"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _slugify(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]+", "_", text.strip()).strip("_")
    return s or "Circuit_Block"


class CircuitBlockService:
    def __init__(self, db: Database):
        self.db = db

    def list_blocks(self, query: str = "", category: str = "") -> list[CircuitBlock]:
        stmt = (
            select(CircuitBlock)
            .options(selectinload(CircuitBlock.dependencies))
            .order_by(CircuitBlock.name)
        )
        if category:
            stmt = stmt.where(CircuitBlock.category == category)
        with self.db.session() as s:
            rows = list(s.execute(stmt).scalars().all())
        if query.strip():
            q = query.strip().lower()
            rows = [
                b
                for b in rows
                if q in b.name.lower()
                or q in b.description.lower()
                or q in b.category.lower()
                or q in b.intended_application.lower()
            ]
        return rows

    def get_block(self, block_id: int) -> CircuitBlock:
        with self.db.session() as s:
            b = s.execute(
                select(CircuitBlock)
                .options(selectinload(CircuitBlock.dependencies))
                .where(CircuitBlock.id == block_id)
            ).scalar_one_or_none()
            if b is None:
                raise KESError(f"Circuit block {block_id} not found")
            return b

    def create_block_package(
        self,
        manifest: BlockManifest,
        source_schematic: Path,
        symbol_libs: list[Path] | None = None,
        footprint_dirs: list[Path] | None = None,
        models_3d: list[Path] | None = None,
        datasheets: list[Path] | None = None,
        design_notes: str = "",
        dest_parent: Path | None = None,
    ) -> CircuitBlock:
        """Create a standard block package directory (spec §9.3) and index it."""
        if not source_schematic.is_file():
            raise KESError(f"Block schematic not found: {source_schematic}")
        # Validate schematic parses cleanly and extract ports if none declared.
        insp = inspect_schematic(source_schematic)
        if not manifest.external_connections and insp.hierarchical_ports:
            manifest.external_connections = [p.name for p in insp.hierarchical_ports]

        slug = _slugify(manifest.slug or manifest.name)
        manifest.slug = slug
        pkg_dir = (dest_parent or blocks_store_dir()) / slug
        if pkg_dir.exists():
            raise KESError(f"Circuit block directory already exists: {pkg_dir}")

        (pkg_dir / "datasheets").mkdir(parents=True)
        (pkg_dir / "library_dependencies").mkdir(parents=True)
        (pkg_dir / "models").mkdir(parents=True)
        (pkg_dir / "verification").mkdir(parents=True)

        shutil.copy2(source_schematic, pkg_dir / manifest.schematic_relpath)
        (pkg_dir / MANIFEST_NAME).write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        (pkg_dir / "documentation.md").write_text(
            f"# {manifest.name} (v{manifest.version})\n\n"
            f"- **Application:** {manifest.intended_application}\n"
            f"- **Input range:** {manifest.input_voltage_range}\n"
            f"- **Output limits:** {manifest.output_limits}\n"
            f"- **External ports:** {', '.join(manifest.external_connections) or '(none)'}\n"
            f"- **Verification:** {manifest.verified_status}\n"
            f"- **Known limitations:** {manifest.known_limitations or 'See datasheet.'}\n",
            encoding="utf-8",
        )
        (pkg_dir / "verification" / "design_notes.md").write_text(
            design_notes or "Verify operating conditions against manufacturer datasheets.",
            encoding="utf-8",
        )

        # Write simple component CSV from inspected schematic symbols
        bom_lines = ["Reference,Value,Footprint,MPN"]
        for sym in insp.symbols:
            if not sym.reference.startswith("#") and sym.in_bom and not sym.dnp:
                bom_lines.append(f"{sym.reference},{sym.value},{sym.footprint},{sym.part_number}")
        (pkg_dir / "bom.csv").write_text("\n".join(bom_lines) + "\n", encoding="utf-8")

        deps: list[tuple[str, str, str]] = []
        for sl in symbol_libs or []:
            rel = f"library_dependencies/{sl.name}"
            shutil.copy2(sl, pkg_dir / rel)
            deps.append(("symbol_lib", sl.stem, rel))
        for fd in footprint_dirs or []:
            rel = f"library_dependencies/{fd.name}"
            shutil.copytree(fd, pkg_dir / rel)
            deps.append(("footprint_lib", fd.stem, rel))
        for m in models_3d or []:
            rel = f"models/{m.name}"
            shutil.copy2(m, pkg_dir / rel)
            deps.append(("model_3d", m.stem, rel))
        for ds in datasheets or []:
            shutil.copy2(ds, pkg_dir / "datasheets" / ds.name)

        return self._register_package_dir(pkg_dir, manifest, deps)

    def import_block_folder(self, folder: Path) -> CircuitBlock:
        manifest_file = folder / MANIFEST_NAME
        if not manifest_file.is_file():
            raise KESError(f"Block package missing {MANIFEST_NAME}: {folder}")
        manifest = BlockManifest.model_validate_json(manifest_file.read_text(encoding="utf-8"))
        sch = folder / manifest.schematic_relpath
        if not sch.is_file():
            raise KESError(f"Block schematic missing: {sch}")
        inspect_schematic(sch)  # ensure valid

        dest = blocks_store_dir() / _slugify(manifest.slug)
        if folder.resolve() != dest.resolve():
            if dest.exists():
                raise KESError(f"Block '{manifest.slug}' already imported at {dest}")
            shutil.copytree(folder, dest)

        deps: list[tuple[str, str, str]] = []
        dep_dir = dest / "library_dependencies"
        if dep_dir.is_dir():
            for p in sorted(dep_dir.iterdir()):
                if p.suffix.lower() == ".kicad_sym":
                    deps.append(("symbol_lib", p.stem, f"library_dependencies/{p.name}"))
                elif p.is_dir() and p.suffix.lower() == ".pretty":
                    deps.append(("footprint_lib", p.stem, f"library_dependencies/{p.name}"))
        return self._register_package_dir(dest, manifest, deps)

    def _register_package_dir(
        self,
        pkg_dir: Path,
        manifest: BlockManifest,
        deps: list[tuple[str, str, str]],
    ) -> CircuitBlock:
        with self.db.session() as s:
            existing = s.execute(
                select(CircuitBlock).where(CircuitBlock.slug == manifest.slug)
            ).scalar_one_or_none()
            if existing is not None:
                raise KESError(f"Circuit block '{manifest.slug}' is already registered")
            row = CircuitBlock(
                slug=manifest.slug,
                name=manifest.name,
                version=manifest.version,
                category=manifest.category,
                description=manifest.description,
                intended_application=manifest.intended_application,
                input_voltage_range=manifest.input_voltage_range,
                output_limits=manifest.output_limits,
                external_connections=", ".join(manifest.external_connections),
                datasheet_refs="\n".join(manifest.datasheet_refs),
                verified_status=manifest.verified_status,
                known_limitations=manifest.known_limitations,
                revision_history=manifest.revision_history,
                package_dir=str(pkg_dir.resolve()),
                schematic_relpath=manifest.schematic_relpath,
            )
            s.add(row)
            s.flush()
            for dtype, ident, rel in deps:
                s.add(
                    BlockDependency(
                        block_id=row.id,
                        dep_type=dtype,
                        identifier=ident,
                        bundled_relpath=rel,
                    )
                )
            s.flush()
            block_id = row.id
        return self.get_block(block_id)

    def check_dependencies(self, block: CircuitBlock, project: KiCadProject) -> list[str]:
        """Return human-readable notes for any unbundled external libraries required."""
        pkg = Path(block.package_dir)
        sch_info = inspect_schematic(pkg / block.schematic_relpath)
        bundled_sym = {d.identifier for d in block.dependencies if d.dep_type == "symbol_lib"}
        _, proj_sym = read_library_table(project.symbol_table, "sym")
        proj_sym_names = {e.name for e in proj_sym}

        missing: list[str] = []
        for lib_id in sorted(sch_info.lib_ids_used):
            if ":" not in lib_id:
                continue
            lib_nick = lib_id.split(":", 1)[0]
            if lib_nick not in bundled_sym and lib_nick not in proj_sym_names:
                missing.append(
                    f"Symbol library '{lib_nick}' (used by {lib_id}) is not bundled; relies on global KiCad libraries."
                )
        return missing

    def insert_into_project(
        self,
        block_id: int,
        project: KiCadProject,
        sheet_name: str | None = None,
        cli: KiCadCLI | None = None,
    ) -> BlockInsertionReport:
        block = self.get_block(block_id)
        if not project.root_schematic.is_file():
            raise KESError(f"Destination root schematic not found: {project.root_schematic}")

        pkg_dir = Path(block.package_dir)
        src_sch = pkg_dir / block.schematic_relpath
        if not src_sch.is_file():
            raise KESError(f"Block schematic missing on disk: {src_sch}")

        # 1. Backup project first
        bzip = backup_project(project, label=f"pre_block_{block.slug}")

        # 2. Optional ERC before insertion
        erc_before: ERCSummary | None = None
        if cli is not None:
            rep = paths.staging_dir() / f"erc_before_{block.slug}.json"
            res = cli.run_erc(project.root_schematic, rep)
            if res.ok and rep.is_file():
                erc_before = parse_erc_json(rep)
            rep.unlink(missing_ok=True)

        missing_notes = self.check_dependencies(block, project)

        # 3. Copy & register bundled dependencies inside the project
        registered: list[str] = []
        proj_lib_root = project.directory / "libraries" / f"block_{block.slug}"
        for dep in block.dependencies:
            if not dep.bundled_relpath:
                continue
            src_dep = pkg_dir / dep.bundled_relpath
            if not src_dep.exists():
                continue
            if dep.dep_type == "symbol_lib":
                out = proj_lib_root / src_dep.name
                out.parent.mkdir(parents=True, exist_ok=True)
                if not out.exists():
                    shutil.copy2(src_dep, out)
                added, _ = register_libraries(
                    project.symbol_table,
                    "sym",
                    [LibraryEntry(dep.identifier, "KiCad", uri_for_project(out, project.directory))],
                )
                registered.extend(e.name for e in added)
            elif dep.dep_type == "footprint_lib":
                out = proj_lib_root / src_dep.name
                if not out.exists():
                    shutil.copytree(src_dep, out)
                added, _ = register_libraries(
                    project.footprint_table,
                    "fp",
                    [LibraryEntry(dep.identifier, "KiCad", uri_for_project(out, project.directory))],
                )
                registered.extend(e.name for e in added)

        # 4. Copy block schematic to unique sub-sheet file & link into root schematic
        base_name = _slugify(sheet_name or block.name)
        idx = 1
        dest_sch = project.directory / f"{base_name}.kicad_sch"
        while dest_sch.exists():
            idx += 1
            dest_sch = project.directory / f"{base_name}_{idx}.kicad_sch"
        effective_sheet_name = sheet_name or (block.name if idx == 1 else f"{block.name} ({idx})")

        existing_refs = collect_project_references(project.schematic_files())
        root_info = inspect_schematic(project.root_schematic)
        block_info = inspect_schematic(src_sch)

        shutil.copy2(src_sch, dest_sch)
        sheet_uuid = add_hierarchical_sheet_to_root(
            project.root_schematic,
            project_name=project.name,
            sheet_name=effective_sheet_name,
            sheet_filename=dest_sch.name,
            ports=block_info.hierarchical_ports,
        )
        # Re-read root UUID in case add_hierarchical_sheet_to_root generated one
        root_uuid = inspect_schematic(project.root_schematic).root_uuid
        renames = prepare_subsheet_for_project(
            dest_sch,
            project_name=project.name,
            root_uuid=root_uuid,
            sheet_uuid=sheet_uuid,
            existing_refs=existing_refs,
        )

        # 5. Optional ERC after insertion + save validation report
        erc_after: ERCSummary | None = None
        if cli is not None:
            rep_dir = paths.app_data_dir() / "reports"
            rep_dir.mkdir(parents=True, exist_ok=True)
            rep = rep_dir / f"erc_after_{project.name}_{dest_sch.stem}.json"
            res = cli.run_erc(project.root_schematic, rep)
            if res.ok and rep.is_file():
                erc_after = parse_erc_json(rep)
                with self.db.session() as s:
                    proj_row = s.execute(
                        select(Project).where(Project.project_file == str(project.project_file))
                    ).scalar_one_or_none()
                    if proj_row:
                        before_txt = (
                            f"{erc_before.error_count}E/{erc_before.warning_count}W"
                            if erc_before
                            else "n/a"
                        )
                        after_txt = f"{erc_after.error_count}E/{erc_after.warning_count}W"
                        s.add(
                            ValidationReport(
                                project_id=proj_row.id,
                                report_type="erc",
                                status="errors" if erc_after.error_count else ("warnings" if erc_after.warning_count else "ok"),
                                summary=f"Block '{block.name}' inserted — ERC {before_txt} -> {after_txt}",
                                report_path=str(rep),
                            )
                        )

        return BlockInsertionReport(
            sheet_name=effective_sheet_name,
            sheet_file=dest_sch,
            sheet_uuid=sheet_uuid,
            backup_zip=bzip,
            renamed_references=renames,
            registered_dependencies=registered,
            missing_dependencies=missing_notes,
            erc_before=erc_before,
            erc_after=erc_after,
        )
