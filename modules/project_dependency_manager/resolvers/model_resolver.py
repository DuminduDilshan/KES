"""3D model & auxiliary document resolver (§3.3, §3.4 & §4)."""

from __future__ import annotations

import re
from pathlib import Path

from modules.project_dependency_manager.models import (
    DependencyItem,
    DependencyKind,
    DependencyState,
    ExportMode,
)
from modules.project_dependency_manager.resolvers.library_resolver import LibraryIndex
from modules.project_dependency_manager.resolvers.path_resolver import (
    PathResolutionContext,
    sha256_of,
)


def ensure_footprint_3d_dependencies(dependencies: list[DependencyItem]) -> None:
    """Add 3D model DependencyItems discovered inside resolved external `.kicad_mod` files."""
    existing = {d.identifier for d in dependencies if d.kind == DependencyKind.MODEL_3D}
    to_add: list[DependencyItem] = []
    for dep in dependencies:
        if dep.kind != DependencyKind.FOOTPRINT:
            continue
        for mref in dep.model_refs:
            if mref not in existing:
                existing.add(mref)
                to_add.append(
                    DependencyItem(
                        key=f"model_3d:{mref}",
                        kind=DependencyKind.MODEL_3D,
                        identifier=mref,
                        item_name=Path(mref.replace("\\", "/")).name,
                        used=True,
                        referencing_refs=list(dep.referencing_refs),
                        referencing_files=list(dep.referencing_files),
                        state=DependencyState.MISSING,
                    )
                )
    dependencies.extend(to_add)


def resolve_models_and_docs(
    dependencies: list[DependencyItem],
    index: LibraryIndex,
    path_ctx: PathResolutionContext,
    export_mode: ExportMode = ExportMode.COMPLETE_PORTABLE,
) -> dict[str, list[str]]:
    """Resolve 3D models, datasheets and support files.

    Returns ``{dep.key: unresolved_env_vars}`` for any broken `${VAR}` references.
    """
    broken_vars: dict[str, list[str]] = {}

    for dep in dependencies:
        if dep.kind not in (DependencyKind.MODEL_3D, DependencyKind.DATASHEET, DependencyKind.SUPPORT_FILE):
            continue

        if export_mode == ExportMode.PROJECT_FILES_ONLY and dep.kind == DependencyKind.MODEL_3D:
            dep.required_for_mode = False

        expanded, unres, used_legacy = path_ctx.expand(dep.identifier)
        if unres:
            broken_vars[dep.key] = unres

        # Direct exact path / env-var resolution
        if expanded is not None and expanded.is_file():
            dep.resolved_path = expanded
            dep.external_resolved = True
            dep.size_bytes = expanded.stat().st_size
            dep.sha256 = sha256_of(expanded)
            is_local = False
            try:
                expanded.relative_to(path_ctx.project_dir)
                is_local = True
            except ValueError:
                pass
            dep.resolution_method = "tier_1_project_dir" if is_local else "tier_6_env_or_direct"
            dep.source_type = "project" if is_local else ("legacy_env" if used_legacy else "env")
            dep.verification_status = "verified"
            dep.state = DependencyState.RESOLVED
            continue

        # Search indexed directories for candidate files with the same filename/stem.
        # Per §3.3: a similarly named model is NOT automatically an equivalent replacement —
        # candidate models from other directories remain UNVERIFIED until confirmed!
        pool = index.model_files if dep.kind == DependencyKind.MODEL_3D else index.doc_files
        exact_name_hits: list[Path] = []
        similar_stem_hits: list[Path] = []
        want_name = dep.item_name.lower()
        want_stem = Path(dep.item_name).stem.lower()

        for _tier, _method, _stype, p in sorted(pool, key=lambda t: t[0]):
            if p.name.lower() == want_name and p not in exact_name_hits:
                exact_name_hits.append(p)
            elif p.stem.lower() == want_stem and p not in similar_stem_hits:
                similar_stem_hits.append(p)

        # Also check sibling models in the expanded parent directory (e.g. .3dshapes)
        if dep.kind == DependencyKind.MODEL_3D and expanded is not None and expanded.parent.is_dir():
            want_tokens = {t for t in re.split(r"[_-]+", want_stem) if t}
            for cand in sorted(expanded.parent.iterdir()):
                if not cand.is_file() or cand.suffix.lower() not in (".step", ".stp", ".wrl"):
                    continue
                cand_res = cand.resolve()
                if cand_res in exact_name_hits or cand_res in similar_stem_hits:
                    continue
                if cand.stem.lower() == want_stem:
                    similar_stem_hits.append(cand_res)
                elif want_tokens:
                    cand_tokens = {t for t in re.split(r"[_-]+", cand.stem.lower()) if t}
                    if cand_tokens:
                        ratio = len(want_tokens & cand_tokens) / max(len(want_tokens), len(cand_tokens))
                        if ratio >= 0.75:
                            similar_stem_hits.append(cand_res)

        cands = exact_name_hits + [p for p in similar_stem_hits if p not in exact_name_hits]
        dep.candidate_paths = cands
        dep.external_resolved = False
        if not dep.required_for_mode and not cands:
            dep.state = DependencyState.NOT_REQUIRED
        elif cands:
            dep.state = DependencyState.UNVERIFIED
            dep.verification_status = "unverified"
        else:
            dep.state = DependencyState.MISSING

    return broken_vars
