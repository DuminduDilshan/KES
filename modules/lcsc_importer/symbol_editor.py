"""Structured S-expression symbol renamer & property updater (.kicad_sym)."""

from __future__ import annotations

import copy
from pathlib import Path

from core.exceptions import KESError
from integrations.kicad_library_parser import ParsedSymbol, parse_symbol_library
from integrations.sexpr import Quoted, find_children, head, parse_sexpr, serialize_sexpr, text_of
from modules.lcsc_importer.models import NamingConfig


def _rename_subsymbols(node: list, old_name: str, new_name: str) -> None:
    prefix = f"{old_name}_"
    for child in node[1:]:
        if isinstance(child, list) and head(child) == "symbol" and len(child) >= 2 and not isinstance(child[1], list):
            sub_name = text_of(child[1])
            if sub_name.startswith(prefix):
                child[1] = Quoted(f"{new_name}_{sub_name[len(prefix):]}")
            _rename_subsymbols(child, old_name, new_name)


def _upsert_symbol_property(sym_node: list, key: str, value: str, visible: bool = False) -> None:
    for prop in find_children(sym_node, "property"):
        if len(prop) >= 3 and not isinstance(prop[1], list) and text_of(prop[1]).lower() == key.lower():
            prop[1] = Quoted(key)
            prop[2] = Quoted(value)
            return

    effects = ["effects", ["font", ["size", "1.27", "1.27"]]]
    if not visible:
        effects.append(["hide", "yes"])
    new_prop = ["property", Quoted(key), Quoted(value), ["at", "0", "0", "0"], effects]

    # Insert right after existing `(property ...)` nodes so KiCad ordering stays idiomatic
    insert_at = len(sym_node)
    for idx in range(len(sym_node) - 1, 1, -1):
        ch = sym_node[idx]
        if isinstance(ch, list) and head(ch) == "property":
            insert_at = idx + 1
            break
    sym_node.insert(insert_at, new_prop)


def rewrite_symbol_library(
    src_sym_file: Path,
    dest_sym_file: Path,
    config: NamingConfig,
    original_symbol_name: str | None = None,
) -> ParsedSymbol:
    """Rename the target symbol + sub-units and update linked Footprint/metadata in ``dest_sym_file``."""
    tree = parse_sexpr(src_sym_file.read_text(encoding="utf-8"))
    if head(tree) != "kicad_symbol_lib":
        raise KESError(f"Not a valid KiCad symbol library: {src_sym_file}")

    top_syms = [
        node
        for node in tree[1:]
        if isinstance(node, list) and head(node) == "symbol" and len(node) >= 2 and not isinstance(node[1], list)
    ]
    if not top_syms:
        raise KESError(f"No symbols found in {src_sym_file}")

    target_node = None
    if original_symbol_name:
        target_node = next((n for n in top_syms if text_of(n[1]) == original_symbol_name), None)
    if target_node is None:
        target_node = top_syms[0]

    cloned_tree = copy.deepcopy(tree)
    target_idx = tree.index(target_node)
    sym_node = cloned_tree[target_idx]
    old_name = text_of(sym_node[1])

    sym_node[1] = Quoted(config.symbol_name)
    _rename_subsymbols(sym_node, old_name, config.symbol_name)

    fp_ref = f"{config.footprint_library_nickname}:{config.footprint_name}"
    _upsert_symbol_property(sym_node, "Reference", config.reference_prefix, visible=True)
    _upsert_symbol_property(sym_node, "Value", config.default_value or config.symbol_name, visible=True)
    _upsert_symbol_property(sym_node, "Footprint", fp_ref, visible=False)
    _upsert_symbol_property(sym_node, "Datasheet", config.datasheet_url or "~", visible=False)
    if config.description:
        _upsert_symbol_property(sym_node, "Description", config.description, visible=False)
    _upsert_symbol_property(sym_node, "LCSC", config.lcsc_id, visible=False)
    if config.manufacturer:
        _upsert_symbol_property(sym_node, "Manufacturer", config.manufacturer, visible=False)
    if config.mpn:
        _upsert_symbol_property(sym_node, "MPN", config.mpn, visible=False)

    dest_sym_file.parent.mkdir(parents=True, exist_ok=True)
    dest_sym_file.write_text(serialize_sexpr(cloned_tree) + "\n", encoding="utf-8")

    reparsed = parse_symbol_library(dest_sym_file)
    matched = next((s for s in reparsed if s.name == config.symbol_name), None)
    if matched is None:
        raise KESError(f"Failed verifying renamed symbol '{config.symbol_name}' in {dest_sym_file.name}")
    return matched
