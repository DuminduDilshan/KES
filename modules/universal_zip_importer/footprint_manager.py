"""Structured S-expression PCB footprint renaming & 3D model transform-preserving linker."""

from __future__ import annotations

from pathlib import Path

from integrations.kicad_library_parser import ParsedFootprint
from modules.lcsc_importer.footprint_editor import rewrite_footprint_file
from modules.lcsc_importer.models import NamingConfig as _LCSCNamingCompat
from modules.universal_zip_importer.models import ZipNamingConfig


def prepare_footprint(
    src_mod_file: Path,
    out_mod_file: Path,
    config: ZipNamingConfig,
    ref_by_ext: dict[str, str],
    all_model_refs: list[str],
    strip_broken_models: bool = False,
) -> ParsedFootprint:
    """Rename ``src_mod_file`` identifier & update ``(model ...)`` paths preserving transforms."""
    compat_cfg = _LCSCNamingCompat(
        lcsc_id="ZIP",
        preset=None,  # type: ignore[arg-type]
        library_nickname=config.symbol_library,
        footprint_library_nickname=config.footprint_library,
        symbol_name=config.symbol_name,
        footprint_name=config.footprint_name,
        model_base_name=config.model_base_name,
        reference_prefix=config.reference_prefix,
        default_value=config.default_value,
    )
    return rewrite_footprint_file(
        src_mod_file,
        out_mod_file,
        compat_cfg,
        ref_by_ext,
        all_model_refs,
        strip_missing_models=strip_broken_models,
    )
