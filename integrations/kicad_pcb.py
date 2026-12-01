"""Read-only KiCad `.kicad_pcb` S-expression inspector and DRC JSON parser.

Never writes to `.kicad_pcb` — board geometry and connectivity are preserved.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from core.exceptions import ParseError
from integrations.sexpr import find_child, find_children, head, parse_sexpr, scalar_attr, text_of


@dataclass
class PlacedFootprintInfo:
    reference: str
    value: str
    footprint_id: str
    layer: str
    x_mm: float
    y_mm: float
    rotation_deg: float
    pad_count: int
    models: list[str] = field(default_factory=list)
    is_mounting_hole: bool = False


@dataclass
class BoardInspection:
    path: Path
    thickness_mm: float
    width_mm: float | None
    height_mm: float | None
    outline_element_count: int
    copper_layers: list[str]
    all_layers: list[str]
    net_count: int
    track_count: int
    via_count: int
    zone_count: int
    footprints: list[PlacedFootprintInfo] = field(default_factory=list)


@dataclass
class DRCItem:
    category: str  # violation | unconnected | parity
    type: str
    severity: str
    description: str
    items: list[str] = field(default_factory=list)


@dataclass
class DRCSummary:
    source: str
    kicad_version: str
    error_count: int
    warning_count: int
    unconnected_count: int
    parity_count: int
    entries: list[DRCItem] = field(default_factory=list)


def _fp_props(fp_node: list) -> dict[str, str]:
    props: dict[str, str] = {}
    for prop in find_children(fp_node, "property"):
        if len(prop) >= 3 and not isinstance(prop[1], list) and not isinstance(prop[2], list):
            props[text_of(prop[1])] = text_of(prop[2])
    for ft in find_children(fp_node, "fp_text"):
        if len(ft) >= 3 and not isinstance(ft[1], list) and not isinstance(ft[2], list):
            key = text_of(ft[1]).capitalize()
            props.setdefault(key, text_of(ft[2]))
    return props


def _edge_points(tree: list) -> tuple[list[tuple[float, float]], int]:
    pts: list[tuple[float, float]] = []
    count = 0
    for tag in ("gr_rect", "gr_line", "gr_arc", "gr_circle", "gr_poly"):
        for g in find_children(tree, tag):
            if scalar_attr(g, "layer") != "Edge.Cuts":
                continue
            count += 1
            for sub_tag in ("start", "end", "mid", "center"):
                sub = find_child(g, sub_tag)
                if sub and len(sub) >= 3:
                    pts.append((float(text_of(sub[1])), float(text_of(sub[2]))))
            pts_node = find_child(g, "pts")
            if pts_node:
                for xy in find_children(pts_node, "xy"):
                    if len(xy) >= 3:
                        pts.append((float(text_of(xy[1])), float(text_of(xy[2]))))
    return pts, count


def inspect_board(path: str | Path) -> BoardInspection:
    pcb_path = Path(path)
    try:
        tree = parse_sexpr(pcb_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ParseError(f"Cannot read PCB {pcb_path}: {exc}") from exc
    if head(tree) != "kicad_pcb":
        raise ParseError(f"Not a KiCad PCB file: {pcb_path}")

    general = find_child(tree, "general")
    thickness = float(scalar_attr(general, "thickness", "1.6")) if general else 1.6

    copper_layers: list[str] = []
    all_layers: list[str] = []
    layers_node = find_child(tree, "layers")
    if layers_node:
        for entry in layers_node[1:]:
            if isinstance(entry, list) and len(entry) >= 3:
                lname = text_of(entry[1])
                ltype = text_of(entry[2])
                all_layers.append(lname)
                if ltype in ("signal", "power", "mixed") or lname.endswith(".Cu"):
                    copper_layers.append(lname)

    edge_pts, edge_cnt = _edge_points(tree)
    width = height = None
    if edge_pts:
        xs = [p[0] for p in edge_pts]
        ys = [p[1] for p in edge_pts]
        width = round(max(xs) - min(xs), 4)
        height = round(max(ys) - min(ys), 4)

    footprints: list[PlacedFootprintInfo] = []
    for fp in find_children(tree, "footprint"):
        fpid = text_of(fp[1]) if len(fp) >= 2 and not isinstance(fp[1], list) else ""
        props = _fp_props(fp)
        at = find_child(fp, "at")
        x = float(text_of(at[1])) if at and len(at) >= 3 else 0.0
        y = float(text_of(at[2])) if at and len(at) >= 3 else 0.0
        rot = float(text_of(at[3])) if at and len(at) >= 4 and not isinstance(at[3], list) else 0.0
        pads = find_children(fp, "pad")
        npth = any(len(p) >= 3 and text_of(p[2]) == "np_thru_hole" for p in pads)
        models = [
            text_of(m[1]) for m in find_children(fp, "model") if len(m) >= 2 and not isinstance(m[1], list)
        ]
        ref = props.get("Reference", "")
        is_mh = npth and (
            "mountinghole" in fpid.lower() or ref.upper().startswith(("H", "MH"))
        )
        footprints.append(
            PlacedFootprintInfo(
                reference=ref,
                value=props.get("Value", ""),
                footprint_id=fpid,
                layer=scalar_attr(fp, "layer", "F.Cu"),
                x_mm=x,
                y_mm=y,
                rotation_deg=rot,
                pad_count=len(pads),
                models=models,
                is_mounting_hole=is_mh,
            )
        )

    nets = [n for n in find_children(tree, "net") if len(n) >= 3 and text_of(n[2]) != ""]
    tracks = len(find_children(tree, "segment")) + len(find_children(tree, "arc"))
    vias = len(find_children(tree, "via"))
    zones = len(find_children(tree, "zone"))

    return BoardInspection(
        path=pcb_path,
        thickness_mm=thickness,
        width_mm=width,
        height_mm=height,
        outline_element_count=edge_cnt,
        copper_layers=copper_layers,
        all_layers=all_layers,
        net_count=len(nets),
        track_count=tracks,
        via_count=vias,
        zone_count=zones,
        footprints=footprints,
    )


def parse_drc_json(report_path: Path) -> DRCSummary:
    data = json.loads(report_path.read_text(encoding="utf-8"))
    entries: list[DRCItem] = []
    err = warn = 0

    for v in data.get("violations", []):
        sev = v.get("severity", "warning")
        if sev == "error":
            err += 1
        elif sev == "warning":
            warn += 1
        entries.append(
            DRCItem(
                category="violation",
                type=v.get("type", "unknown"),
                severity=sev,
                description=v.get("description", ""),
                items=[it.get("description", "") for it in v.get("items", [])],
            )
        )

    unconn = data.get("unconnected_items", [])
    for u in unconn:
        entries.append(
            DRCItem(
                category="unconnected",
                type=u.get("type", "unconnected_items"),
                severity=u.get("severity", "error"),
                description=u.get("description", "Unconnected items"),
                items=[it.get("description", "") for it in u.get("items", [])],
            )
        )

    parity = data.get("schematic_parity", [])
    for p in parity:
        entries.append(
            DRCItem(
                category="parity",
                type=p.get("type", "schematic_parity"),
                severity=p.get("severity", "warning"),
                description=p.get("description", "Schematic parity"),
                items=[it.get("description", "") for it in p.get("items", [])],
            )
        )

    return DRCSummary(
        source=data.get("source", ""),
        kicad_version=data.get("kicad_version", ""),
        error_count=err,
        warning_count=warn,
        unconnected_count=len(unconn),
        parity_count=len(parity),
        entries=entries,
    )
