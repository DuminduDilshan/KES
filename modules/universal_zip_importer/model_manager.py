"""3D model renaming and portable reference builder for Universal ZIP imports."""

from __future__ import annotations

import shutil
from pathlib import Path

from modules.lcsc_importer.model_path_manager import GLOBAL_3D_ENV_VAR
from modules.universal_zip_importer.models import ImportScope
from modules.universal_zip_importer.naming_manager import ZIP_PROJECT_LIB_DIRNAME

ZIP_MODEL_SUBDIR = "3D_Models"


def zip_model_ref(filename: str, scope: ImportScope) -> str:
    """Return canonical `(model ...)` reference string for ``scope``."""
    if scope == ImportScope.PROJECT:
        return f"${{KIPRJMOD}}/{ZIP_PROJECT_LIB_DIRNAME}/{ZIP_MODEL_SUBDIR}/{filename}"
    return f"${{{GLOBAL_3D_ENV_VAR}}}/{filename}"


def prepare_models(
    src_models: list[Path],
    out_dir: Path,
    model_base_name: str,
    scope: ImportScope,
) -> tuple[list[Path], dict[str, str], list[str]]:
    """Copy selected STEP/WRL files under ``model_base_name`` into ``out_dir``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    ref_by_ext: dict[str, str] = {}
    all_refs: list[str] = []
    used_names: set[str] = set()

    for src in src_models:
        if not src.is_file() or src.stat().st_size == 0:
            continue
        ext = src.suffix.lower()
        cand_name = f"{model_base_name}{ext}"
        idx = 2
        while cand_name.lower() in used_names:
            cand_name = f"{model_base_name}_{idx}{ext}"
            idx += 1
        used_names.add(cand_name.lower())

        dest = out_dir / cand_name
        shutil.copy2(src, dest)
        copied.append(dest)
        ref = zip_model_ref(cand_name, scope)
        ref_by_ext.setdefault(ext, ref)
        all_refs.append(ref)

    return copied, ref_by_ext, all_refs
