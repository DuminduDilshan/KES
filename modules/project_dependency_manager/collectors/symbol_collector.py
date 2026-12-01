"""Editable `.kicad_sym` collector & embedded symbol library reconstructor (§3.1 & §8)."""

from __future__ import annotations

import copy
import re
import shutil
from collections import defaultdict
from pathlib import Path

from core.exceptions import KESError
from integrations.kicad_library_parser import parse_symbol_library
from integrations.sexpr import Quoted, find_children, head, parse_sexpr, scalar_attr, serialize_sexpr, text_of
from modules.project_dependency_manager.analyzers.schematic_analyzer import SchematicAnalysis
from modules.project_dependency_manager.models import (
    AvailableLibrary,
    DependencyItem,
    DependencyKind,
    DependencyState,
)
from modules.project_dependency_manager.resolvers.path_resolver import sha256_of


def _safe_lib_name(nick: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", nick.strip()).strip(".")
    return cleaned or "Project_Symbols"


def _normalize_embedded_symbol_node(ast_node: list, library_nickname: str) -> list:
    """Convert `(symbol "Lib:Name" ...)` from `lib_symbols` into `(symbol "Name" ...)` for `.kicad_sym`."""
    cloned = copy.deepcopy(ast_node)
    if len(cloned) >= 2 and not isinstance(cloned[1], list):
        raw_name = text_of(cloned[1])
        prefix = f"{library_nickname}:"
        if library_nickname and raw_name.startswith(prefix):
            cloned[1] = Quoted(raw_name[len(prefix) :])
        elif ":" in raw_name:
            cloned[1] = Quoted(raw_name.split(":", 1)[1])
    # Also ensure any `(extends "Lib:Parent")` inside is stripped to `"Parent"`
    for child in cloned[1:]:
        if isinstance(child, list) and head(child) == "extends" and len(child) >= 2 and not isinstance(child[1], list):
            ext_val = text_of(child[1])
            if ":" in ext_val:
                child[1] = Quoted(ext_val.split(":", 1)[1])
    return cloned


def _subset_symbol_library(src_lib: Path, wanted_names: set[str]) -> list[list]:
    """Extract ``wanted_names`` plus all `(extends ...)` ancestors in parent-first order."""
    tree = parse_sexpr(src_lib.read_text(encoding="utf-8"))
    by_name: dict[str, list] = {}
    order: list[str] = []
    for snode in find_children(tree, "symbol"):
        if len(snode) >= 2 and not isinstance(snode[1], list):
            nm = text_of(snode[1])
            by_name[nm] = snode
            order.append(nm)

    needed: set[str] = set()
    queue = list(wanted_names)
    while queue:
        cur = queue.pop()
        if cur in needed or cur not in by_name:
            continue
        needed.add(cur)
        parent = scalar_attr(by_name[cur], "extends")
        if parent and parent not in needed:
            queue.append(parent)

    return [copy.deepcopy(by_name[nm]) for nm in order if nm in needed]


def collect_symbols(
    export_root: Path,
    dependencies: list[DependencyItem],
    schematic: SchematicAnalysis,
    available_libraries: list[AvailableLibrary] | None = None,
    bundle_standard_libs: bool = True,
    keep_full_custom_libraries: bool = True,
    selected_available_nicknames: set[str] | None = None,
) -> dict[str, Path]:
    """Collect or reconstruct editable `.kicad_sym` files under ``Libraries/Symbols/``.

    Returns ``{library_nickname: exported_sym_path}``.
    """
    selected_avail = selected_available_nicknames or set()
    sym_dir = export_root / "Libraries" / "Symbols"
    by_nick: dict[str, list[DependencyItem]] = defaultdict(list)

    for dep in dependencies:
        if dep.kind != DependencyKind.SYMBOL or not dep.export_selected:
            continue
        if dep.source_type == "kicad_std" and not bundle_standard_libs and dep.library_nickname not in selected_avail:
            continue
        if dep.state not in (DependencyState.RESOLVED, DependencyState.EMBEDDED):
            continue
        nick = dep.library_nickname or "Project_Symbols"
        by_nick[nick].append(dep)

    # Also include Mode B user-selected available symbol libraries that had 0 used symbols
    avail_by_nick = {
        a.nickname: a for a in (available_libraries or []) if a.kind == "sym" and a.path.is_file()
    }
    for nick in selected_avail:
        if nick in avail_by_nick and nick not in by_nick:
            by_nick[nick] = []

    collected_libs: dict[str, Path] = {}

    for nick, deps in sorted(by_nick.items()):
        out_path = sym_dir / f"{_safe_lib_name(nick)}.kicad_sym"
        out_path.parent.mkdir(parents=True, exist_ok=True)

        resolved_sources = sorted({d.resolved_path for d in deps if d.resolved_path and d.resolved_path.is_file()})
        is_std = bool(deps) and all(d.source_type == "kicad_std" for d in deps if d.resolved_path)

        # Case A: Single custom library file & user wants full editable custom library intact (or selected in Mode B)
        if (
            len(resolved_sources) == 1
            and (keep_full_custom_libraries and not is_std or nick in selected_avail)
            and all(d.resolved_path is not None for d in deps)
        ):
            shutil.copy2(resolved_sources[0], out_path)
        elif not deps and nick in avail_by_nick:
            shutil.copy2(avail_by_nick[nick].path, out_path)
        else:
            # Case B: Subset standard library (preserving extends parents) and/or reconstruct from embedded defs
            symbol_nodes: list[list] = []
            added_names: set[str] = set()

            for src_file in resolved_sources:
                wanted = {d.item_name for d in deps if d.resolved_path == src_file}
                for node in _subset_symbol_library(src_file, wanted):
                    nm = text_of(node[1])
                    if nm not in added_names:
                        added_names.add(nm)
                        symbol_nodes.append(node)

            # Reconstruct any embedded-only symbols (parents first!)
            for d in deps:
                if d.item_name in added_names or not d.is_embedded:
                    continue
                chain_ids = [*reversed(d.embedded_extends), d.identifier]
                for fid in chain_ids:
                    emb = schematic.embedded_defs.get(fid)
                    if emb is None:
                        continue
                    norm = _normalize_embedded_symbol_node(emb.ast_node, nick)
                    nm = text_of(norm[1])
                    if nm not in added_names:
                        added_names.add(nm)
                        symbol_nodes.append(norm)

            if not symbol_nodes:
                continue

            lib_ast: list = [
                "kicad_symbol_lib",
                ["version", "20231120"],
                ["generator", Quoted("kes_portable_exporter")],
                ["generator_version", Quoted("2.0")],
                *symbol_nodes,
            ]
            out_path.write_text(serialize_sexpr(lib_ast) + "\n", encoding="utf-8")

        # Validate generated/copied library parses as a valid `.kicad_sym`
        parsed = parse_symbol_library(out_path)
        if deps and not parsed:
            raise KESError(f"Collected symbol library '{out_path.name}' contains 0 valid symbols")

        rel = out_path.relative_to(export_root).as_posix()
        digest = sha256_of(out_path)
        fsize = out_path.stat().st_size
        for d in deps:
            d.export_rel_path = rel
            d.sha256 = digest
            d.size_bytes = fsize
            d.state = DependencyState.COLLECTED
        collected_libs[nick] = out_path

    return collected_libs
