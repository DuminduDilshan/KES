"""Footprint dependency extractor (§3.2): merges schematic Footprint fields & embedded PCB footprints."""

from __future__ import annotations

from collections import defaultdict

from modules.project_dependency_manager.analyzers.pcb_analyzer import PCBAnalysis, PCBFootprintUse
from modules.project_dependency_manager.analyzers.schematic_analyzer import SchematicAnalysis
from modules.project_dependency_manager.models import (
    DependencyItem,
    DependencyKind,
    DependencyState,
    DiscoveredProject,
)


def extract_footprint_dependencies(
    discovered: DiscoveredProject, sch: SchematicAnalysis, pcb: PCBAnalysis
) -> list[DependencyItem]:
    sch_by_fp: dict[str, list] = defaultdict(list)
    for u in sch.uses:
        if u.footprint and not u.reference.startswith("#") and u.on_board:
            sch_by_fp[u.footprint].append(u)

    pcb_by_fp: dict[str, list[PCBFootprintUse]] = defaultdict(list)
    for f in pcb.footprints:
        if f.footprint_id:
            pcb_by_fp[f.footprint_id].append(f)

    all_ids = sorted(set(sch_by_fp.keys()) | set(pcb_by_fp.keys()))
    items: list[DependencyItem] = []

    for fpid in all_ids:
        nick, fname = fpid.split(":", 1) if ":" in fpid else ("", fpid)
        s_uses = sch_by_fp.get(fpid, [])
        p_uses = pcb_by_fp.get(fpid, [])

        refs = sorted(
            {u.reference for u in s_uses if u.reference} | {p.reference for p in p_uses if p.reference}
        )
        files = sorted(
            {u.sheet_file.relative_to(discovered.root_dir).as_posix() for u in s_uses}
            | ({p.board_file.relative_to(discovered.root_dir).as_posix() for p in p_uses})
        )
        dnp_flags = [u.dnp for u in s_uses] + [p.dnp for p in p_uses]
        dnp_only = bool(dnp_flags) and all(dnp_flags)

        is_emb = len(p_uses) > 0
        pads = p_uses[0].pad_numbers if p_uses else []
        mrefs = sorted({m.path for p in p_uses for m in p.models if m.path})

        items.append(
            DependencyItem(
                key=f"footprint:{fpid}",
                kind=DependencyKind.FOOTPRINT,
                identifier=fpid,
                library_nickname=nick.strip(),
                item_name=fname.strip(),
                used=True,
                referencing_refs=refs,
                referencing_files=files,
                dnp_only=dnp_only,
                is_embedded=is_emb,
                embedded_source_file=p_uses[0].board_file if p_uses else None,
                pad_count=len(pads),
                pad_numbers=pads,
                model_refs=mrefs,
                state=DependencyState.EMBEDDED if is_emb else DependencyState.MISSING,
            )
        )
    return items
