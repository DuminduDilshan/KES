"""Structured S-expression schematic symbol renaming & footprint linking for ZIP imports."""

from __future__ import annotations

import copy
from pathlib import Path

from core.exceptions import KESError
from integrations.kicad_library_parser import ParsedSymbol, parse_symbol_library
from integrations.sexpr import Quoted, head, parse_sexpr, scalar_attr, serialize_sexpr, text_of
from modules.lcsc_importer.symbol_editor import _rename_subsymbols, _upsert_symbol_property
from modules.universal_zip_importer.models import ComponentSelection, ZipNamingConfig


def prepare_symbol(
    selection: ComponentSelection,
    config: ZipNamingConfig,
    out_sym_file: Path,
) -> ParsedSymbol:
    """Extract, rename & link the selected schematic symbol into ``out_sym_file``."""
    if selection.symbol is None:
        raise KESError("No symbol is selected.")

    src_sym = selection.symbol.library_path
    tree = parse_sexpr(src_sym.read_text(encoding="utf-8"))
    if head(tree) != "kicad_symbol_lib":
        raise KESError(f"Invalid KiCad symbol library: {src_sym.name}")

    top_by_name: dict[str, list] = {}
    for ch in tree[1:]:
        if isinstance(ch, list) and head(ch) == "symbol" and len(ch) >= 2 and not isinstance(ch[1], list):
            top_by_name[text_of(ch[1])] = ch

    orig_name = selection.symbol.name
    if orig_name not in top_by_name:
        raise KESError(f"Selected symbol '{orig_name}' not found inside {src_sym.name}")

    # Collect any `(extends ...)` parent symbols needed so inheritance stays valid
    needed: list[str] = []
    cur: str | None = orig_name
    while cur and cur in top_by_name and cur not in needed:
        needed.append(cur)
        cur = scalar_attr(top_by_name[cur], "extends") or None

    out_nodes: list[list] = []
    for nm in reversed(needed):
        cloned = copy.deepcopy(top_by_name[nm])
        if nm == orig_name:
            cloned[1] = Quoted(config.symbol_name)
            _rename_subsymbols(cloned, orig_name, config.symbol_name)
            _upsert_symbol_property(cloned, "Reference", config.reference_prefix, visible=True)
            _upsert_symbol_property(
                cloned, "Value", config.default_value or config.symbol_name, visible=True
            )
            if selection.footprint is not None:
                fp_link = f"{config.footprint_library}:{config.footprint_name}"
                _upsert_symbol_property(cloned, "Footprint", fp_link, visible=False)
            ds_val = config.datasheet_url or (
                f"${{KIPRJMOD}}/KES_Libraries/Datasheets/{config.datasheet_name}.pdf"
                if selection.datasheet is not None
                else "~"
            )
            _upsert_symbol_property(cloned, "Datasheet", ds_val, visible=False)
            if config.description:
                _upsert_symbol_property(cloned, "Description", config.description, visible=False)
            if config.manufacturer:
                _upsert_symbol_property(cloned, "Manufacturer", config.manufacturer, visible=False)
            if config.mpn:
                _upsert_symbol_property(cloned, "MPN", config.mpn, visible=False)
        out_nodes.append(cloned)

    new_tree: list = [
        "kicad_symbol_lib",
        ["version", "20231120"],
        ["generator", Quoted("kes_universal_zip_importer")],
        *out_nodes,
    ]
    out_sym_file.parent.mkdir(parents=True, exist_ok=True)
    out_sym_file.write_text(serialize_sexpr(new_tree) + "\n", encoding="utf-8")

    reparsed = parse_symbol_library(out_sym_file)
    matched = next((s for s in reparsed if s.name == config.symbol_name), None)
    if matched is None:
        raise KESError(f"Failed verifying renamed symbol '{config.symbol_name}'")
    return matched
