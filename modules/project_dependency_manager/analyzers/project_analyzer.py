"""Project discovery & file-inventory builder (§2 of Project Dependency Manager spec).

Accepts `.kicad_pro`, standalone `.kicad_sch` / `.kicad_pcb`, project folders,
or `.zip` archives. Never modifies the supplied files.
"""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

from core import paths
from core.exceptions import KESError, ParseError
from core.services.library_importer import safe_extract_zip
from integrations.kicad_project import is_excluded_dir_part
from integrations.sexpr import find_children, head, parse_sexpr, scalar_attr, text_of
from modules.project_dependency_manager.models import (
    DiscoveredProject,
    FileInventoryItem,
    FileRole,
)

EXT_TYPES: dict[str, str] = {
    ".kicad_pro": "project",
    ".kicad_prl": "project_local",
    ".kicad_sch": "schematic",
    ".kicad_pcb": "pcb",
    ".kicad_sym": "sym_lib",
    ".kicad_mod": "fp_lib",
    ".kicad_dru": "dru",
    ".kicad_wks": "wks",
    ".kicad_jobset": "jobset",
    ".wbk": "sim",
    ".cir": "sim",
    ".sp": "sim",
    ".lib": "sim",
    ".step": "model_3d",
    ".stp": "model_3d",
    ".wrl": "model_3d",
    ".pdf": "doc",
    ".md": "doc",
    ".txt": "doc",
}


class AmbiguousProjectError(KESError):
    """Raised when multiple `.kicad_pro` files exist and none was selected."""

    def __init__(self, candidates: list[Path], staging_dir: Path | None = None):
        super().__init__(
            "Multiple KiCad projects found: " + ", ".join(p.name for p in candidates)
        )
        self.candidates = candidates
        self.staging_dir = staging_dir


def _walk_hierarchical_sheets(root_sch: Path) -> tuple[list[Path], list[str], set[str]]:
    """Return ``(ordered_existing_sheets, missing_notes, generator_versions)``."""
    visited: set[Path] = set()
    ordered: list[Path] = []
    missing: list[str] = []
    versions: set[str] = set()

    def _visit(sch: Path) -> None:
        resolved = sch.resolve()
        if resolved in visited:
            return
        visited.add(resolved)
        if not sch.is_file():
            missing.append(f"Referenced hierarchical sheet missing: {sch.name}")
            return
        ordered.append(sch)
        try:
            tree = parse_sexpr(sch.read_text(encoding="utf-8"))
        except (OSError, ParseError):
            return
        gv = scalar_attr(tree, "generator_version")
        if gv:
            versions.add(gv)
        for sh in find_children(tree, "sheet"):
            for prop in find_children(sh, "property"):
                if len(prop) >= 3 and not isinstance(prop[1], list) and text_of(prop[1]) == "Sheetfile":
                    sub_rel = text_of(prop[2]).strip()
                    if sub_rel:
                        _visit((sch.parent / sub_rel))

    _visit(root_sch)
    return ordered, missing, versions


def _inspect_parse_health(path: Path, ftype: str) -> tuple[str, list[str], str]:
    problems: list[str] = []
    gen_ver = ""
    try:
        if ftype in ("project", "project_local", "jobset"):
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                problems.append("Top-level JSON is not an object")
                return "error", problems, gen_ver
            return "ok", problems, ""
        if ftype in ("schematic", "pcb", "sym_lib", "fp_lib", "table", "wks"):
            tree = parse_sexpr(path.read_text(encoding="utf-8"))
            expected = {
                "schematic": ("kicad_sch",),
                "pcb": ("kicad_pcb",),
                "sym_lib": ("kicad_symbol_lib",),
                "fp_lib": ("footprint", "module"),
                "table": ("sym_lib_table", "fp_lib_table"),
                "wks": ("kicad_wks",),
            }[ftype]
            if head(tree) not in expected:
                problems.append(f"Unexpected S-expression header '{head(tree)}'")
                return "error", problems, gen_ver
            if ftype in ("schematic", "pcb"):
                gen_ver = scalar_attr(tree, "generator_version")
            return "ok", problems, gen_ver
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ParseError) as exc:
        return "error", [str(exc)], gen_ver
    return "skipped", problems, gen_ver


def discover_project(
    input_path: str | Path,
    selected_project_file: str | Path | None = None,
) -> DiscoveredProject:
    """Discover a KiCad project (or standalone schematic/board) without modifying it."""
    src = Path(input_path)
    if not src.exists():
        raise KESError(f"Input path does not exist: {src}")

    staging: Path | None = None
    owns_staging = False
    missing_context: list[str] = []

    if src.is_file() and src.suffix.lower() == ".zip":
        staging = paths.staging_dir() / f"pdm_zip_{uuid.uuid4().hex[:8]}"
        safe_extract_zip(src, staging)
        owns_staging = True
        search_root = staging
    elif src.is_dir():
        search_root = src.resolve()
    else:
        search_root = src.resolve().parent

    try:
        all_pros = sorted(
            p
            for p in search_root.rglob("*.kicad_pro")
            if not any(is_excluded_dir_part(part) for part in p.relative_to(search_root).parts[:-1])
        )

        pro_file: Path | None = None
        root_sch: Path | None = None
        board_file: Path | None = None

        if selected_project_file is not None:
            cand = Path(selected_project_file)
            if not cand.is_absolute():
                cand = search_root / cand
            if not cand.is_file():
                raise KESError(f"Selected project file not found: {cand}")
            pro_file = cand.resolve()
        elif src.is_file() and src.suffix.lower() == ".kicad_pro":
            pro_file = src.resolve()
        elif src.is_file() and src.suffix.lower() in (".kicad_sch", ".kicad_pcb"):
            stem_pro = src.with_suffix(".kicad_pro")
            if stem_pro.is_file():
                pro_file = stem_pro.resolve()
            elif len(all_pros) == 1:
                pro_file = all_pros[0].resolve()
            else:
                if len(all_pros) > 1:
                    missing_context.append(
                        f"Multiple .kicad_pro files exist in {search_root.name}; analysing standalone {src.name}."
                    )
                else:
                    missing_context.append(f"No .kicad_pro configuration found alongside {src.name}.")
                if src.suffix.lower() == ".kicad_sch":
                    root_sch = src.resolve()
                    sib_pcb = src.with_suffix(".kicad_pcb")
                    if sib_pcb.is_file():
                        board_file = sib_pcb.resolve()
                    else:
                        missing_context.append(f"No matching PCB ({sib_pcb.name}) found for standalone schematic.")
                else:
                    board_file = src.resolve()
                    sib_sch = src.with_suffix(".kicad_sch")
                    if sib_sch.is_file():
                        root_sch = sib_sch.resolve()
                    else:
                        missing_context.append(f"No matching schematic ({sib_sch.name}) found for standalone PCB.")
        else:
            # Directory or ZIP input
            if len(all_pros) > 1:
                raise AmbiguousProjectError(all_pros, staging_dir=staging)
            if len(all_pros) == 1:
                pro_file = all_pros[0].resolve()
            else:
                schs = sorted(
                    p
                    for p in search_root.rglob("*.kicad_sch")
                    if not any(is_excluded_dir_part(part) for part in p.relative_to(search_root).parts[:-1])
                )
                pcbs = sorted(
                    p
                    for p in search_root.rglob("*.kicad_pcb")
                    if not any(is_excluded_dir_part(part) for part in p.relative_to(search_root).parts[:-1])
                )
                if not schs and not pcbs:
                    raise KESError(f"No KiCad project, schematic or PCB files found in {src}")
                missing_context.append("No .kicad_pro file found; discovered standalone design files.")
                if schs:
                    root_sch = schs[0].resolve()
                if pcbs:
                    board_file = pcbs[0].resolve()

        if pro_file is not None:
            proj_dir = pro_file.parent
            proj_name = pro_file.stem
            cand_sch = proj_dir / f"{proj_name}.kicad_sch"
            cand_pcb = proj_dir / f"{proj_name}.kicad_pcb"
            root_sch = cand_sch if cand_sch.is_file() else None
            board_file = cand_pcb if cand_pcb.is_file() else None
            if root_sch is None:
                missing_context.append(f"Root schematic missing: {cand_sch.name}")
            if board_file is None:
                missing_context.append(f"PCB layout missing: {cand_pcb.name}")
        else:
            anchor = root_sch or board_file
            assert anchor is not None
            proj_dir = anchor.parent
            proj_name = anchor.stem

        sheets: list[Path] = []
        versions: set[str] = set()
        if root_sch is not None:
            sheets, missing_sheets, sch_vers = _walk_hierarchical_sheets(root_sch)
            missing_context.extend(missing_sheets)
            versions.update(sch_vers)

        sym_tbl = proj_dir / "sym-lib-table"
        fp_tbl = proj_dir / "fp-lib-table"
        sheet_set = {s.resolve() for s in sheets}
        core_required = {
            p.resolve()
            for p in (pro_file, board_file, sym_tbl if sym_tbl.is_file() else None, fp_tbl if fp_tbl.is_file() else None)
            if p is not None and p.is_file()
        } | sheet_set

        if pro_file is not None and pro_file.is_file():
            try:
                pro_data = json.loads(pro_file.read_text(encoding="utf-8"))
                if isinstance(pro_data, dict):
                    for sec in ("schematic", "pcbnew"):
                        wks_ref = (pro_data.get(sec) or {}).get("page_layout_descr_file")
                        if isinstance(wks_ref, str) and wks_ref.strip():
                            wks_p = Path(wks_ref.strip())
                            if not wks_p.is_absolute():
                                cand_wks = (proj_dir / wks_p).resolve()
                                if cand_wks.is_file():
                                    core_required.add(cand_wks)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass

        inventory: list[FileInventoryItem] = []
        parse_errors: list[str] = []

        for f in sorted(proj_dir.rglob("*")):
            if not f.is_file():
                continue
            rel_parts = f.relative_to(proj_dir).parts
            if any(is_excluded_dir_part(part) for part in rel_parts[:-1]):
                continue
            rel_posix = f.relative_to(proj_dir).as_posix()
            if f.name in ("sym-lib-table", "fp-lib-table"):
                ftype = "table"
            else:
                ftype = EXT_TYPES.get(f.suffix.lower(), "other")

            f_res = f.resolve()
            if f_res in core_required:
                role = FileRole.REQUIRED
                belongs = True
            elif ftype in ("dru", "wks", "jobset", "sim") and (
                f.stem.startswith(proj_name) or f.parent == proj_dir
            ):
                role = FileRole.OPTIONAL
                belongs = True
            elif ftype in ("sym_lib", "fp_lib", "model_3d", "doc"):
                role = FileRole.OPTIONAL
                belongs = True
            elif ftype in ("project", "schematic", "pcb") and f_res not in core_required:
                # Belongs to a sibling project or unreferenced sheet
                role = FileRole.UNRELATED
                belongs = False
            elif ftype == "project_local" and f.stem == proj_name:
                role = FileRole.OPTIONAL
                belongs = True
            else:
                role = FileRole.UNRELATED
                belongs = False

            pstatus, probs, gver = _inspect_parse_health(f, ftype)
            if gver:
                versions.add(gver)
            if pstatus == "error" and belongs:
                parse_errors.extend(f"{rel_posix}: {pr}" for pr in probs)

            inventory.append(
                FileInventoryItem(
                    name=f.name,
                    path=f_res,
                    relative_path=rel_posix,
                    file_type=ftype,
                    size_bytes=f.stat().st_size,
                    role=role,
                    belongs_to_project=belongs,
                    parse_status=pstatus,
                    integrity_problems=probs,
                    generator_version=gver,
                    include_in_export=(role == FileRole.REQUIRED)
                    or (belongs and ftype in ("dru", "wks", "jobset", "sim")),
                )
            )

        return DiscoveredProject(
            input_path=src.resolve(),
            project_name=proj_name,
            root_dir=proj_dir.resolve(),
            project_file=pro_file,
            root_schematic=root_sch,
            board_file=board_file,
            schematic_sheets=sheets,
            symbol_table=sym_tbl if sym_tbl.is_file() else None,
            footprint_table=fp_tbl if fp_tbl.is_file() else None,
            inventory=inventory,
            candidate_projects=all_pros,
            missing_context=missing_context,
            parse_errors=parse_errors,
            detected_file_versions=versions,
            staging_dir=staging,
            owns_staging=owns_staging,
        )
    except AmbiguousProjectError:
        if owns_staging and staging:
            shutil.rmtree(staging, ignore_errors=True)
        raise
    except Exception:
        if owns_staging and staging:
            shutil.rmtree(staging, ignore_errors=True)
        raise
