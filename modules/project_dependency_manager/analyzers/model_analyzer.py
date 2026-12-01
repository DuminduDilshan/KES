"""3D model & auxiliary resource dependency extractor (§3.3 & §3.4)."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from modules.project_dependency_manager.analyzers.pcb_analyzer import PCBAnalysis
from modules.project_dependency_manager.analyzers.schematic_analyzer import SchematicAnalysis
from modules.project_dependency_manager.models import (
    DependencyItem,
    DependencyKind,
    DependencyState,
    DiscoveredProject,
    Transform3D,
)


def extract_model_and_doc_dependencies(
    discovered: DiscoveredProject, sch: SchematicAnalysis, pcb: PCBAnalysis
) -> list[DependencyItem]:
    items: list[DependencyItem] = []

    # 1. 3D models referenced by PCB footprints (preserving transforms)
    model_refs: dict[str, list[tuple[str, Transform3D, Path]]] = defaultdict(list)
    for fp in pcb.footprints:
        for m in fp.models:
            if m.path:
                model_refs[m.path].append((fp.reference or fp.footprint_id, m.transform, fp.board_file))

    for raw_path in sorted(model_refs.keys()):
        occ = model_refs[raw_path]
        refs = sorted({r for r, _, _ in occ if r})
        files = sorted({bf.relative_to(discovered.root_dir).as_posix() for _, _, bf in occ})
        first_transform = occ[0][1]
        base_name = Path(raw_path.replace("\\", "/")).name
        items.append(
            DependencyItem(
                key=f"model_3d:{raw_path}",
                kind=DependencyKind.MODEL_3D,
                identifier=raw_path,
                item_name=base_name,
                used=True,
                referencing_refs=refs,
                referencing_files=files,
                transform=first_transform,
                state=DependencyState.MISSING,
            )
        )

    # 2. Local datasheet files & simulation libraries referenced in schematic symbols
    ds_refs: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    sim_refs: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    for u in sch.uses:
        ds = u.datasheet
        if ds and ds != "~" and not ds.lower().startswith(("http://", "https://")):
            ds_refs[ds].append((u.reference, u.sheet_file))
        if u.sim_library:
            sim_refs[u.sim_library].append((u.reference, u.sheet_file))

    for raw_ds in sorted(ds_refs.keys()):
        occ = ds_refs[raw_ds]
        items.append(
            DependencyItem(
                key=f"datasheet:{raw_ds}",
                kind=DependencyKind.DATASHEET,
                identifier=raw_ds,
                item_name=Path(raw_ds.replace("\\", "/")).name,
                used=True,
                referencing_refs=sorted({r for r, _ in occ if r}),
                referencing_files=sorted({sf.relative_to(discovered.root_dir).as_posix() for _, sf in occ}),
                state=DependencyState.MISSING,
            )
        )

    for raw_sim in sorted(sim_refs.keys()):
        occ = sim_refs[raw_sim]
        items.append(
            DependencyItem(
                key=f"support:{raw_sim}",
                kind=DependencyKind.SUPPORT_FILE,
                identifier=raw_sim,
                item_name=Path(raw_sim.replace("\\", "/")).name,
                used=True,
                referencing_refs=sorted({r for r, _ in occ if r}),
                referencing_files=sorted({sf.relative_to(discovered.root_dir).as_posix() for _, sf in occ}),
                state=DependencyState.MISSING,
            )
        )

    return items
