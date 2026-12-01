"""3D mechanical model collector with collision-safe naming & SHA-256 verification (§3.3 & §8)."""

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


def collect_models(
    export_root: Path,
    dependencies: list[DependencyItem],
    bundle_standard_libs: bool = True,
) -> dict[str, str]:
    """Copy resolved `.step`/`.stp`/`.wrl` files into ``Libraries/3D_Models/``.

    Returns ``{original_model_identifier: "${KIPRJMOD}/Libraries/3D_Models/<file>"}``
    ONLY for models whose copied destination file was verified by SHA-256.
    """
    models_dir = export_root / "Libraries" / "3D_Models"
    used_dest_hashes: dict[Path, str] = {}
    verified_rewrites: dict[str, str] = {}

    for dep in dependencies:
        if dep.kind != DependencyKind.MODEL_3D or not dep.export_selected:
            continue
        if dep.state != DependencyState.RESOLVED or dep.resolved_path is None or not dep.resolved_path.is_file():
            continue
        if dep.source_type == "kicad_std" and not bundle_standard_libs:
            continue

        src = dep.resolved_path
        src_hash = dep.sha256 or sha256_of(src)
        models_dir.mkdir(parents=True, exist_ok=True)

        cand = models_dir / src.name
        idx = 2
        while cand in used_dest_hashes and used_dest_hashes[cand] != src_hash:
            cand = models_dir / f"{src.stem}_{idx}{src.suffix}"
            idx += 1

        if not cand.is_file():
            shutil.copy2(src, cand)

        copied_hash = sha256_of(cand)
        if copied_hash != src_hash:
            raise KESError(f"3D model checksum mismatch after copy: {cand.name}")

        used_dest_hashes[cand] = copied_hash
        rel = cand.relative_to(export_root).as_posix()
        dep.export_rel_path = rel
        dep.sha256 = copied_hash
        dep.size_bytes = cand.stat().st_size
        dep.state = DependencyState.COLLECTED
        verified_rewrites[dep.identifier] = f"${{KIPRJMOD}}/{rel}"

    return verified_rewrites
