"""Symbol dependency extractor (§3.1): tracks embedded definitions & parent chains separately."""

from __future__ import annotations

from collections import defaultdict

from modules.project_dependency_manager.analyzers.schematic_analyzer import SchematicAnalysis
from modules.project_dependency_manager.models import (
    DependencyItem,
    DependencyKind,
    DependencyState,
    DiscoveredProject,
)


def _walk_embedded_extends(full_id: str, embedded_defs: dict) -> list[str]:
    chain: list[str] = []
    cur = embedded_defs.get(full_id)
    seen: set[str] = set()
    while cur and cur.extends_name:
        parent_id = f"{cur.library_nickname}:{cur.extends_name}" if cur.library_nickname else cur.extends_name
        if parent_id in seen:
            break
        seen.add(parent_id)
        chain.append(parent_id)
        cur = embedded_defs.get(parent_id)
    return chain


def extract_symbol_dependencies(
    discovered: DiscoveredProject, sch: SchematicAnalysis
) -> list[DependencyItem]:
    grouped = defaultdict(list)
    for u in sch.uses:
        grouped[u.lib_id].append(u)

    items: list[DependencyItem] = []
    for lib_id in sorted(grouped.keys()):
        uses = grouped[lib_id]
        first = uses[0]
        emb = sch.embedded_defs.get(lib_id)
        refs = sorted({u.reference for u in uses if u.reference})
        sheets = sorted({u.sheet_file.relative_to(discovered.root_dir).as_posix() for u in uses})
        dnp_only = all(u.dnp for u in uses)
        fp = next((u.footprint for u in uses if u.footprint), "")
        ds = next((u.datasheet for u in uses if u.datasheet and u.datasheet != "~"), "")
        extends_chain = _walk_embedded_extends(lib_id, sch.embedded_defs) if emb else []

        items.append(
            DependencyItem(
                key=f"symbol:{lib_id}",
                kind=DependencyKind.SYMBOL,
                identifier=lib_id,
                library_nickname=first.library_nickname,
                item_name=first.symbol_name,
                used=True,
                referencing_refs=refs,
                referencing_files=sheets,
                sheet_paths=sheets,
                dnp_only=dnp_only,
                is_embedded=emb is not None,
                embedded_source_file=emb.source_sheet if emb else None,
                embedded_extends=extends_chain,
                assigned_footprint=fp,
                datasheet_ref=ds,
                state=DependencyState.EMBEDDED if emb is not None else DependencyState.MISSING,
            )
        )
    return items
