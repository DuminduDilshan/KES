"""Editable `.pretty/*.kicad_mod` collector & embedded PCB footprint reconstructor (§3.2 & §8)."""

from __future__ import annotations

import copy
import re
import shutil
from collections import defaultdict
from pathlib import Path

from core.exceptions import KESError
from integrations.kicad_library_parser import parse_footprint_file
from integrations.sexpr import Quoted, head, serialize_sexpr, text_of
from modules.project_dependency_manager.analyzers.pcb_analyzer import PCBAnalysis
from modules.project_dependency_manager.models import (
    AvailableLibrary,
    DependencyItem,
    DependencyKind,
    DependencyState,
)
from modules.project_dependency_manager.resolvers.path_resolver import sha256_of

# Board-instance-only tags inside `(footprint ...)` that do not belong in a library `.kicad_mod` file.
_BOARD_ONLY_FP_TAGS = {"at", "uuid", "tstamp", "path", "sheetname", "sheetfile", "locked"}


def _safe_name(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw.strip()).strip(".")
    return cleaned or "Project_Footprints"


def _reconstruct_kicad_mod_from_board_ast(fp_ast: list, footprint_name: str) -> str:
    """Convert an embedded PCB `(footprint "Lib:Name" ...)` AST into a standalone `.kicad_mod`."""
    out: list = [
        "footprint",
        Quoted(footprint_name),
        ["version", "20240108"],
        ["generator", Quoted("kes_portable_exporter")],
        ["generator_version", Quoted("2.0")],
    ]
    for child in fp_ast[2:]:
        if not isinstance(child, list):
            continue
        tag = head(child)
        if tag in _BOARD_ONLY_FP_TAGS or tag in ("version", "generator", "generator_version"):
            continue
        cloned = copy.deepcopy(child)
        if tag == "pad":
            # Strip board-specific `(net ...)` and `(uuid ...)` from pads
            cloned = [
                sub
                for sub in cloned
                if not (isinstance(sub, list) and head(sub) in ("net", "uuid", "tstamp"))
            ]
        elif tag in ("fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly", "fp_text", "property"):
            cloned = [
                sub for sub in cloned if not (isinstance(sub, list) and head(sub) in ("uuid", "tstamp"))
            ]
        out.append(cloned)
    return serialize_sexpr(out) + "\n"


def collect_footprints(
    export_root: Path,
    dependencies: list[DependencyItem],
    pcb: PCBAnalysis,
    available_libraries: list[AvailableLibrary] | None = None,
    bundle_standard_libs: bool = True,
    keep_full_custom_libraries: bool = True,
    selected_available_nicknames: set[str] | None = None,
) -> dict[str, Path]:
    """Collect or reconstruct `.pretty` footprint libraries under ``Libraries/Footprints/``.

    Returns ``{library_nickname: exported_pretty_dir}``.
    """
    selected_avail = selected_available_nicknames or set()
    fp_root = export_root / "Libraries" / "Footprints"
    pcb_fp_by_id = {f.footprint_id: f for f in pcb.footprints}

    by_nick: dict[str, list[DependencyItem]] = defaultdict(list)
    for dep in dependencies:
        if dep.kind != DependencyKind.FOOTPRINT or not dep.export_selected:
            continue
        if dep.source_type == "kicad_std" and not bundle_standard_libs and dep.library_nickname not in selected_avail:
            continue
        if dep.state not in (DependencyState.RESOLVED, DependencyState.EMBEDDED):
            continue
        nick = dep.library_nickname or "Project_Footprints"
        by_nick[nick].append(dep)

    avail_by_nick = {
        a.nickname: a for a in (available_libraries or []) if a.kind == "fp" and a.path.is_dir()
    }
    for nick in selected_avail:
        if nick in avail_by_nick and nick not in by_nick:
            by_nick[nick] = []

    collected_dirs: dict[str, Path] = {}

    for nick, deps in sorted(by_nick.items()):
        pretty_dir = fp_root / f"{_safe_name(nick)}.pretty"
        pretty_dir.mkdir(parents=True, exist_ok=True)

        is_std = bool(deps) and all(d.source_type == "kicad_std" for d in deps if d.resolved_path)
        source_dirs = sorted(
            {d.resolved_path.parent for d in deps if d.resolved_path and d.resolved_path.is_file()}
        )

        # Copy full custom `.pretty` directory when appropriate (full editable library!)
        if (
            len(source_dirs) == 1
            and source_dirs[0].suffix.lower() == ".pretty"
            and ((keep_full_custom_libraries and not is_std) or nick in selected_avail)
        ):
            for mod in sorted(source_dirs[0].glob("*.kicad_mod")):
                shutil.copy2(mod, pretty_dir / mod.name)
        elif not deps and nick in avail_by_nick:
            for mod in sorted(avail_by_nick[nick].path.glob("*.kicad_mod")):
                shutil.copy2(mod, pretty_dir / mod.name)

        for d in deps:
            dest_mod = pretty_dir / f"{_safe_name(d.item_name)}.kicad_mod"
            if d.resolved_path and d.resolved_path.is_file():
                if not dest_mod.is_file():
                    shutil.copy2(d.resolved_path, dest_mod)
            elif d.is_embedded and d.identifier in pcb_fp_by_id:
                raw_mod = _reconstruct_kicad_mod_from_board_ast(
                    pcb_fp_by_id[d.identifier].ast_node, d.item_name
                )
                dest_mod.write_text(raw_mod, encoding="utf-8")
            else:
                continue

            # Validate written `.kicad_mod` parses cleanly
            parsed = parse_footprint_file(dest_mod)
            if not parsed.name:
                raise KESError(f"Invalid collected footprint: {dest_mod}")

            d.export_rel_path = dest_mod.relative_to(export_root).as_posix()
            d.sha256 = sha256_of(dest_mod)
            d.size_bytes = dest_mod.stat().st_size
            d.state = DependencyState.COLLECTED

        if any(pretty_dir.glob("*.kicad_mod")):
            collected_dirs[nick] = pretty_dir

    return collected_dirs
