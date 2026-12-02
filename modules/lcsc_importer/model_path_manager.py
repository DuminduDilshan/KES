"""3D model renaming and KiCad relative/env-var path computation (KES v2.1)."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from core import paths
from core.exceptions import KESError
from integrations.library_tables import global_kicad_config_dir
from modules.lcsc_importer.models import ImportScope, ImportTarget, NamingConfig

GLOBAL_3D_ENV_VAR = "KES_3D_MODELS"
PROJECT_LIB_DIRNAME = "KES_Libraries"
SYMBOLS_SUBDIR_NAME = "Symbols"
FOOTPRINTS_SUBDIR_NAME = "Footprints"
MODEL_SUBDIR_NAME = "3D_Models"
MANIFESTS_SUBDIR_NAME = "Manifests"


@dataclass
class DestinationLayout:
    scope: ImportScope
    library_root: Path
    symbol_lib_path: Path
    footprint_lib_dir: Path
    footprint_file_path: Path
    model_dir: Path
    manifest_path: Path
    sym_table_path: Path
    fp_table_path: Path
    sym_table_uri: str
    fp_table_uri: str
    kicad_config_dir: Path | None = None


def resolve_destination_layout(config: NamingConfig, target: ImportTarget) -> DestinationLayout:
    """Compute canonical destination file/table/URI paths for ``PROJECT`` or ``GLOBAL`` scope."""
    if target.scope == ImportScope.PROJECT:
        if target.project_dir is None:
            raise KESError("A KiCad project directory is required for project-local LCSC import.")
        proj_dir = target.project_dir.resolve()
        lib_root = proj_dir / PROJECT_LIB_DIRNAME
        sym_lib = lib_root / SYMBOLS_SUBDIR_NAME / f"{config.library_nickname}.kicad_sym"
        fp_dir = lib_root / FOOTPRINTS_SUBDIR_NAME / f"{config.footprint_library_nickname}.pretty"
        fp_file = fp_dir / f"{config.footprint_name}.kicad_mod"
        mdl_dir = lib_root / MODEL_SUBDIR_NAME
        manifest = lib_root / MANIFESTS_SUBDIR_NAME / "KES_Components.json"
        sym_tbl = proj_dir / "sym-lib-table"
        fp_tbl = proj_dir / "fp-lib-table"
        sym_uri = f"${{KIPRJMOD}}/{PROJECT_LIB_DIRNAME}/{SYMBOLS_SUBDIR_NAME}/{sym_lib.name}"
        fp_uri = f"${{KIPRJMOD}}/{PROJECT_LIB_DIRNAME}/{FOOTPRINTS_SUBDIR_NAME}/{fp_dir.name}"
        return DestinationLayout(
            scope=ImportScope.PROJECT,
            library_root=lib_root,
            symbol_lib_path=sym_lib,
            footprint_lib_dir=fp_dir,
            footprint_file_path=fp_file,
            model_dir=mdl_dir,
            manifest_path=manifest,
            sym_table_path=sym_tbl,
            fp_table_path=fp_tbl,
            sym_table_uri=sym_uri,
            fp_table_uri=fp_uri,
            kicad_config_dir=None,
        )

    lib_root = (target.global_root or (paths.library_dir() / "KES_Global")).resolve()
    kcfg = (target.kicad_config_dir or global_kicad_config_dir()).resolve()
    sym_lib = lib_root / SYMBOLS_SUBDIR_NAME / f"{config.library_nickname}.kicad_sym"
    fp_dir = lib_root / FOOTPRINTS_SUBDIR_NAME / f"{config.footprint_library_nickname}.pretty"
    fp_file = fp_dir / f"{config.footprint_name}.kicad_mod"
    mdl_dir = lib_root / MODEL_SUBDIR_NAME
    manifest = lib_root / MANIFESTS_SUBDIR_NAME / "KES_Components.json"
    return DestinationLayout(
        scope=ImportScope.GLOBAL,
        library_root=lib_root,
        symbol_lib_path=sym_lib,
        footprint_lib_dir=fp_dir,
        footprint_file_path=fp_file,
        model_dir=mdl_dir,
        manifest_path=manifest,
        sym_table_path=kcfg / "sym-lib-table",
        fp_table_path=kcfg / "fp-lib-table",
        sym_table_uri=sym_lib.as_posix(),
        fp_table_uri=fp_dir.as_posix(),
        kicad_config_dir=kcfg,
    )


def model_ref_for_filename(filename: str, scope: ImportScope) -> str:
    """Return KiCad footprint `(model ...)` reference string for ``scope``."""
    if scope == ImportScope.PROJECT:
        return f"${{KIPRJMOD}}/{PROJECT_LIB_DIRNAME}/{MODEL_SUBDIR_NAME}/{filename}"
    return f"${{{GLOBAL_3D_ENV_VAR}}}/{filename}"


def prepare_renamed_models(
    src_models: list[Path],
    out_dir: Path,
    model_base_name: str,
    scope: ImportScope,
) -> tuple[list[Path], dict[str, str], list[str]]:
    """Copy staged STEP/WRL files under ``model_base_name`` into ``out_dir``.

    Returns ``(copied_paths, ref_by_ext, ordered_model_refs)``.
    """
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
        ref = model_ref_for_filename(cand_name, scope)
        ref_by_ext.setdefault(ext, ref)
        all_refs.append(ref)

    return copied, ref_by_ext, all_refs
