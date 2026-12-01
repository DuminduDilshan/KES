"""PCB analyzer: placed footprints, embedded footprint ASTs, pad geometry & 3D model refs."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from core.exceptions import ParseError
from integrations.sexpr import find_child, find_children, head, parse_sexpr, scalar_attr, text_of
from modules.project_dependency_manager.models import DiscoveredProject, Transform3D


@dataclass
class PCBModelRef:
    path: str
    transform: Transform3D


@dataclass
class PCBFootprintUse:
    footprint_id: str  # e.g. Custom_MCU:ESP32-S3
    library_nickname: str
    footprint_name: str
    reference: str
    value: str
    dnp: bool
    pad_numbers: list[str]
    models: list[PCBModelRef]
    ast_node: list
    board_file: Path


@dataclass
class PCBAnalysis:
    footprints: list[PCBFootprintUse] = field(default_factory=list)


def _xyz_tuple(parent: list | None, tag: str, default: tuple[float, float, float]) -> tuple[float, float, float]:
    if parent is None:
        return default
    sub = find_child(parent, tag)
    if sub is None:
        return default
    xyz = find_child(sub, "xyz")
    if xyz and len(xyz) >= 4:
        try:
            return (float(text_of(xyz[1])), float(text_of(xyz[2])), float(text_of(xyz[3])))
        except ValueError:
            return default
    return default


def _fp_props(fp_node: list) -> dict[str, str]:
    props: dict[str, str] = {}
    for prop in find_children(fp_node, "property"):
        if len(prop) >= 3 and not isinstance(prop[1], list) and not isinstance(prop[2], list):
            props[text_of(prop[1])] = text_of(prop[2])
    for ft in find_children(fp_node, "fp_text"):
        if len(ft) >= 3 and not isinstance(ft[1], list) and not isinstance(ft[2], list):
            props.setdefault(text_of(ft[1]).capitalize(), text_of(ft[2]))
    return props


def analyze_pcb(discovered: DiscoveredProject) -> PCBAnalysis:
    result = PCBAnalysis()
    pcb = discovered.board_file
    if pcb is None or not pcb.is_file():
        return result
    try:
        tree = parse_sexpr(pcb.read_text(encoding="utf-8"))
    except (OSError, ParseError):
        return result
    if head(tree) not in ("kicad_pcb",):
        return result

    for fp in find_children(tree, "footprint"):
        fpid = text_of(fp[1]) if len(fp) >= 2 and not isinstance(fp[1], list) else ""
        if ":" in fpid:
            nick, fname = fpid.split(":", 1)
        else:
            nick, fname = "", fpid
        props = _fp_props(fp)
        pads = [text_of(p[1]) for p in find_children(fp, "pad") if len(p) >= 2 and not isinstance(p[1], list)]

        models: list[PCBModelRef] = []
        for mnode in find_children(fp, "model"):
            if len(mnode) < 2 or isinstance(mnode[1], list):
                continue
            mpath = text_of(mnode[1]).strip()
            transform = Transform3D(
                offset=_xyz_tuple(mnode, "offset", (0.0, 0.0, 0.0)),
                scale=_xyz_tuple(mnode, "scale", (1.0, 1.0, 1.0)),
                rotate=_xyz_tuple(mnode, "rotate", (0.0, 0.0, 0.0)),
            )
            models.append(PCBModelRef(path=mpath, transform=transform))

        attr_node = find_child(fp, "attr")
        dnp_attr = bool(attr_node and "dnp" in [text_of(x) for x in attr_node[1:] if not isinstance(x, list)])
        dnp = dnp_attr or scalar_attr(fp, "dnp", "no") == "yes"

        result.footprints.append(
            PCBFootprintUse(
                footprint_id=fpid,
                library_nickname=nick.strip(),
                footprint_name=fname.strip(),
                reference=props.get("Reference", ""),
                value=props.get("Value", ""),
                dnp=dnp,
                pad_numbers=pads,
                models=models,
                ast_node=fp,
                board_file=pcb,
            )
        )
    return result
