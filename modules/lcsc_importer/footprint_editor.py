"""Structured S-expression footprint renamer & 3D model path updater (.kicad_mod)."""

from __future__ import annotations

import copy
from pathlib import Path

from core.exceptions import KESError
from integrations.kicad_library_parser import ParsedFootprint, parse_footprint_file
from integrations.sexpr import Quoted, head, parse_sexpr, serialize_sexpr, text_of
from modules.lcsc_importer.models import NamingConfig


def rewrite_footprint_file(
    src_mod_file: Path,
    dest_mod_file: Path,
    config: NamingConfig,
    ref_by_ext: dict[str, str],
    all_model_refs: list[str],
    strip_missing_models: bool = False,
) -> ParsedFootprint:
    """Rename footprint identifier, update `(model ...)` paths and preserve transforms/pads."""
    tree = parse_sexpr(src_mod_file.read_text(encoding="utf-8"))
    if head(tree) not in ("footprint", "module") or len(tree) < 2:
        raise KESError(f"Not a valid KiCad footprint: {src_mod_file}")

    cloned = copy.deepcopy(tree)
    cloned[1] = Quoted(config.footprint_name)

    used_refs: set[str] = set()
    sample_transforms: list = []
    kept_children: list = []

    for child in cloned[2:]:
        if isinstance(child, list) and head(child) == "model" and len(child) >= 2 and not isinstance(child[1], list):
            if not sample_transforms:
                sample_transforms = [copy.deepcopy(sub) for sub in child[2:] if isinstance(sub, list)]
            old_ref = text_of(child[1]).strip()
            ext = Path(old_ref.replace("\\", "/")).suffix.lower()
            new_ref = ref_by_ext.get(ext)
            if new_ref is None and all_model_refs and len(ref_by_ext) == 1:
                new_ref = next(iter(ref_by_ext.values()))
            if new_ref:
                child[1] = Quoted(new_ref)
                used_refs.add(new_ref)
                kept_children.append(child)
            elif strip_missing_models and not all_model_refs:
                continue
            else:
                kept_children.append(child)
        else:
            kept_children.append(child)

    # Ensure any extra generated model formats (e.g. STEP generated alongside WRL) are also linked
    for ref in all_model_refs:
        if ref not in used_refs:
            transforms = copy.deepcopy(sample_transforms) if sample_transforms else [
                ["offset", ["xyz", "0", "0", "0"]],
                ["scale", ["xyz", "1", "1", "1"]],
                ["rotate", ["xyz", "0", "0", "0"]],
            ]
            kept_children.append(["model", Quoted(ref), *transforms])
            used_refs.add(ref)

    cloned[2:] = kept_children
    dest_mod_file.parent.mkdir(parents=True, exist_ok=True)
    dest_mod_file.write_text(serialize_sexpr(cloned) + "\n", encoding="utf-8")

    reparsed = parse_footprint_file(dest_mod_file)
    if reparsed.header_name != config.footprint_name:
        raise KESError(f"Failed verifying renamed footprint '{config.footprint_name}' in {dest_mod_file.name}")
    return reparsed
