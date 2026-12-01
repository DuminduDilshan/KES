"""Schematic sheet analyzer: placed instances, embedded `lib_symbols` ASTs & Spice/doc refs."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from core.exceptions import ParseError
from integrations.sexpr import find_child, find_children, head, parse_sexpr, scalar_attr, text_of
from modules.project_dependency_manager.models import DiscoveredProject


@dataclass
class SchematicSymbolUse:
    lib_id: str  # e.g. Custom_MCU:ESP32-S3
    library_nickname: str
    symbol_name: str
    reference: str
    value: str
    footprint: str
    datasheet: str
    sim_library: str
    dnp: bool
    in_bom: bool
    on_board: bool
    unit: int
    sheet_file: Path


@dataclass
class EmbeddedSymbolDef:
    full_id: str  # e.g. Custom_MCU:ESP32-S3
    library_nickname: str
    symbol_name: str
    extends_name: str  # parent symbol name within same library if `(extends ...)` present
    ast_node: list
    source_sheet: Path


@dataclass
class SchematicAnalysis:
    uses: list[SchematicSymbolUse] = field(default_factory=list)
    embedded_defs: dict[str, EmbeddedSymbolDef] = field(default_factory=dict)  # full_id -> def
    worksheet_refs: list[str] = field(default_factory=list)


def _split_id(identifier: str) -> tuple[str, str]:
    if ":" in identifier:
        nick, name = identifier.split(":", 1)
        return nick.strip(), name.strip()
    return "", identifier.strip()


def _props_dict(node: list) -> dict[str, str]:
    props: dict[str, str] = {}
    for prop in find_children(node, "property"):
        if len(prop) >= 3 and not isinstance(prop[1], list) and not isinstance(prop[2], list):
            props[text_of(prop[1])] = text_of(prop[2])
    return props


def _instance_ref(sym_node: list) -> str:
    inst = find_child(sym_node, "instances")
    if inst:
        for proj in find_children(inst, "project"):
            for p in find_children(proj, "path"):
                r = scalar_attr(p, "reference")
                if r:
                    return r
    return ""


def analyze_schematics(discovered: DiscoveredProject) -> SchematicAnalysis:
    result = SchematicAnalysis()
    for sch_path in discovered.schematic_sheets:
        if not sch_path.is_file():
            continue
        try:
            tree = parse_sexpr(sch_path.read_text(encoding="utf-8"))
        except (OSError, ParseError):
            continue
        if head(tree) != "kicad_sch":
            continue

        wks = scalar_attr(tree, "paper")
        _ = wks
        tb = find_child(tree, "title_block")
        _ = tb

        # 1. Embedded `(lib_symbols ...)` definitions
        lib_syms = find_child(tree, "lib_symbols")
        if lib_syms:
            for snode in find_children(lib_syms, "symbol"):
                if len(snode) < 2 or isinstance(snode[1], list):
                    continue
                raw_id = text_of(snode[1])
                nick, sname = _split_id(raw_id)
                ext = scalar_attr(snode, "extends")
                full_id = f"{nick}:{sname}" if nick else sname
                result.embedded_defs.setdefault(
                    full_id,
                    EmbeddedSymbolDef(
                        full_id=full_id,
                        library_nickname=nick,
                        symbol_name=sname,
                        extends_name=ext,
                        ast_node=snode,
                        source_sheet=sch_path,
                    ),
                )

        # 2. Placed symbol instances
        for sym in find_children(tree, "symbol"):
            lib_id = scalar_attr(sym, "lib_id")
            if not lib_id:
                continue
            nick, sname = _split_id(lib_id)
            props = _props_dict(sym)
            ref = _instance_ref(sym) or props.get("Reference", "")
            sim_lib = props.get("Sim.Library") or props.get("Spice_Lib_File") or ""
            unit_s = scalar_attr(sym, "unit", "1")
            result.uses.append(
                SchematicSymbolUse(
                    lib_id=lib_id,
                    library_nickname=nick,
                    symbol_name=sname,
                    reference=ref,
                    value=props.get("Value", ""),
                    footprint=props.get("Footprint", "").strip(),
                    datasheet=props.get("Datasheet", "").strip(),
                    sim_library=sim_lib.strip(),
                    dnp=scalar_attr(sym, "dnp", "no") == "yes",
                    in_bom=scalar_attr(sym, "in_bom", "yes") == "yes",
                    on_board=scalar_attr(sym, "on_board", "yes") == "yes",
                    unit=int(unit_s) if unit_s.isdigit() else 1,
                    sheet_file=sch_path,
                )
            )
    return result
