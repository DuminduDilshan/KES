"""Datasheet & auxiliary support file collector (§3.4 & §8)."""

from __future__ import annotations

import shutil
from pathlib import Path

from core.exceptions import KESError
from modules.project_dependency_manager.models import (
    DependencyItem,
    DependencyKind,
    DependencyState,
)
from modules.project_dependency_manager.resolvers.path_resolver import sha256_of


def collect_documentation(
    export_root: Path,
    dependencies: list[DependencyItem],
) -> dict[str, str]:
    """Copy resolved local datasheets & simulation/support files with SHA-256 verification.

    Returns ``{original_identifier: "${KIPRJMOD}/Datasheets/<file>" | "${KIPRJMOD}/Documentation/<file>"}``.
    """
    rewrites: dict[str, str] = {}
    used_hashes: dict[Path, str] = {}

    for dep in dependencies:
        if dep.kind not in (DependencyKind.DATASHEET, DependencyKind.SUPPORT_FILE) or not dep.export_selected:
            continue
        if dep.state != DependencyState.RESOLVED or dep.resolved_path is None or not dep.resolved_path.is_file():
            continue

        src = dep.resolved_path
        src_hash = dep.sha256 or sha256_of(src)
        sub_folder = "Datasheets" if dep.kind == DependencyKind.DATASHEET else "Documentation"
        dest_dir = export_root / sub_folder
        dest_dir.mkdir(parents=True, exist_ok=True)

        cand = dest_dir / src.name
        idx = 2
        while cand in used_hashes and used_hashes[cand] != src_hash:
            cand = dest_dir / f"{src.stem}_{idx}{src.suffix}"
            idx += 1

        if not cand.is_file():
            shutil.copy2(src, cand)

        copied_hash = sha256_of(cand)
        if copied_hash != src_hash:
            raise KESError(f"Document checksum mismatch after copy: {cand.name}")

        used_hashes[cand] = copied_hash
        rel = cand.relative_to(export_root).as_posix()
        dep.export_rel_path = rel
        dep.sha256 = copied_hash
        dep.size_bytes = cand.stat().st_size
        dep.state = DependencyState.COLLECTED
        rewrites[dep.identifier] = f"${{KIPRJMOD}}/{rel}"

    return rewrites
