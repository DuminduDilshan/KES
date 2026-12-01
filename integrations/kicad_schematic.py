"""Format-aware KiCad schematic inspection and hierarchical-sheet insertion.

Uses S-expression parsing (`integrations.sexpr`) — never regex text replacement.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from core.exceptions import ParseError
from integrations.sexpr import (
    Quoted,
    find_child,
    find_children,
    head,
    parse_sexpr,
    scalar_attr,
    serialize_sexpr,
    text_of,
)

# Sheet pin shape corresponding to a sub-sheet's `(hierarchical_label ... (shape X))`.
VALID_PIN_SHAPES = {"input", "output", "bidirectional", "tri_state", "passive"}


@dataclass
class HierarchicalPort:
    name: str
    shape: str  # input | output | bidirectional | tri_state | passive


@dataclass
class PlacedSymbolInfo:
    reference: str
    value: str
    lib_id: str
    footprint: str
    datasheet: str
    manufacturer: str
    part_number: str
    dnp: bool
    in_bom: bool
    unit: int
    uuid: str
    on_board: bool = True


@dataclass
class SchematicInspection:
    path: Path
    root_uuid: str
    symbols: list[PlacedSymbolInfo] = field(default_factory=list)
    hierarchical_ports: list[HierarchicalPort] = field(default_factory=list)
    net_labels: list[str] = field(default_factory=list)
    subsheets: list[tuple[str, str, str]] = field(default_factory=list)  # (sheetname, sheetfile, uuid)
    lib_ids_used: set[str] = field(default_factory=set)


@dataclass
class ERCViolation:
    type: str
    severity: str
    description: str
    sheet: str
    items: list[str] = field(default_factory=list)


@dataclass
class ERCSummary:
    source: str
    kicad_version: str
    error_count: int
    warning_count: int
    violations: list[ERCViolation] = field(default_factory=list)


def _symbol_props(sym_node: list) -> dict[str, str]:
    out: dict[str, str] = {}
    for prop in find_children(sym_node, "property"):
        if len(prop) >= 3 and not isinstance(prop[1], list) and not isinstance(prop[2], list):
            out[text_of(prop[1])] = text_of(prop[2])
    return out


def _instance_ref(sym_node: list) -> str | None:
    inst = find_child(sym_node, "instances")
    if not inst:
        return None
    for proj in find_children(inst, "project"):
        for p in find_children(proj, "path"):
            ref = scalar_attr(p, "reference")
            if ref:
                return ref
    return None


def inspect_schematic(path: str | Path) -> SchematicInspection:
    sch_path = Path(path)
    try:
        tree = parse_sexpr(sch_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ParseError(f"Cannot read schematic {sch_path}: {exc}") from exc
    if head(tree) != "kicad_sch":
        raise ParseError(f"Not a KiCad schematic: {sch_path}")

    info = SchematicInspection(path=sch_path, root_uuid=scalar_attr(tree, "uuid"))

    for sym in find_children(tree, "symbol"):
        props = _symbol_props(sym)
        lowered = {k.lower(): v for k, v in props.items()}
        ref = _instance_ref(sym) or props.get("Reference", "")
        lib_id = scalar_attr(sym, "lib_id")
        if lib_id:
            info.lib_ids_used.add(lib_id)
        mpn = (
            lowered.get("mpn")
            or lowered.get("part number")
            or lowered.get("manufacturer_part_number")
            or lowered.get("snapeda_pn")
            or lowered.get("lcsc")
            or lowered.get("lcsc part")
            or lowered.get("lcsc part #")
            or lowered.get("mfr. #")
            or lowered.get("manf#")
            or ""
        )
        mfr = (
            lowered.get("manufacturer")
            or lowered.get("mfr")
            or lowered.get("manf")
            or lowered.get("manufacturer_name")
            or ""
        )
        unit_str = scalar_attr(sym, "unit", "1")
        info.symbols.append(
            PlacedSymbolInfo(
                reference=ref,
                value=props.get("Value", ""),
                lib_id=lib_id,
                footprint=props.get("Footprint", ""),
                datasheet=props.get("Datasheet", ""),
                manufacturer=mfr,
                part_number=mpn,
                dnp=scalar_attr(sym, "dnp", "no") == "yes",
                in_bom=scalar_attr(sym, "in_bom", "yes") == "yes",
                unit=int(unit_str) if unit_str.isdigit() else 1,
                uuid=scalar_attr(sym, "uuid"),
                on_board=scalar_attr(sym, "on_board", "yes") == "yes",
            )
        )

    seen_ports: set[str] = set()
    for hl in find_children(tree, "hierarchical_label"):
        if len(hl) < 2 or isinstance(hl[1], list):
            continue
        pname = text_of(hl[1])
        shape = scalar_attr(hl, "shape", "bidirectional")
        if shape not in VALID_PIN_SHAPES:
            shape = "bidirectional"
        if pname not in seen_ports:
            seen_ports.add(pname)
            info.hierarchical_ports.append(HierarchicalPort(pname, shape))

    for tag in ("label", "global_label"):
        for lbl in find_children(tree, tag):
            if len(lbl) >= 2 and not isinstance(lbl[1], list):
                info.net_labels.append(text_of(lbl[1]))

    for sh in find_children(tree, "sheet"):
        props = _symbol_props(sh)
        info.subsheets.append(
            (props.get("Sheetname", ""), props.get("Sheetfile", ""), scalar_attr(sh, "uuid"))
        )

    return info


def collect_project_references(schematic_files: list[Path]) -> set[str]:
    refs: set[str] = set()
    for f in schematic_files:
        if f.is_file():
            for sym in inspect_schematic(f).symbols:
                if sym.reference and not sym.reference.startswith("#"):
                    refs.add(sym.reference)
    return refs


def _split_ref(ref: str) -> tuple[str, int | None]:
    m = re.match(r"^([#A-Za-z_]+)(\d+)$", ref)
    if not m:
        return ref, None
    return m.group(1), int(m.group(2))


def next_free_ref(prefix: str, used: set[str], start: int = 1) -> str:
    n = start
    while f"{prefix}{n}" in used:
        n += 1
    cand = f"{prefix}{n}"
    used.add(cand)
    return cand


def annotate_unannotated_symbols(sch_path: Path, used_refs: set[str] | None = None) -> dict[str, str]:
    """Assign numbers to ``R?`` / ``U?`` references in ``sch_path``."""
    tree = parse_sexpr(sch_path.read_text(encoding="utf-8"))
    used = set(used_refs or set())
    for sym in find_children(tree, "symbol"):
        props = _symbol_props(sym)
        r = _instance_ref(sym) or props.get("Reference", "")
        if r and "?" not in r:
            used.add(r)

    assigned: dict[str, str] = {}
    for sym in find_children(tree, "symbol"):
        props = _symbol_props(sym)
        cur = _instance_ref(sym) or props.get("Reference", "")
        if "?" not in cur:
            continue
        prefix = cur.rstrip("?") or "U"
        new_ref = next_free_ref(prefix, used)
        _set_symbol_reference(sym, new_ref)
        assigned[scalar_attr(sym, "uuid") or cur] = new_ref

    if assigned:
        sch_path.write_text(serialize_sexpr(tree) + "\n", encoding="utf-8")
    return assigned


def _set_symbol_reference(sym_node: list, new_ref: str) -> None:
    for prop in find_children(sym_node, "property"):
        if len(prop) >= 3 and not isinstance(prop[1], list) and text_of(prop[1]) == "Reference":
            prop[2] = Quoted(new_ref)
    inst = find_child(sym_node, "instances")
    if inst:
        for proj in find_children(inst, "project"):
            for p in find_children(proj, "path"):
                ref_node = find_child(p, "reference")
                if ref_node and len(ref_node) >= 2:
                    ref_node[1] = Quoted(new_ref)


def prepare_subsheet_for_project(
    subsheet_path: Path,
    project_name: str,
    root_uuid: str,
    sheet_uuid: str,
    existing_refs: set[str],
) -> dict[str, str]:
    """Rewrite instance paths & resolve reference conflicts inside an inserted sub-sheet.

    Returns a mapping ``{old_ref: new_ref}`` for every renamed designator.
    """
    tree = parse_sexpr(subsheet_path.read_text(encoding="utf-8"))
    if head(tree) != "kicad_sch":
        raise ParseError(f"Invalid block schematic: {subsheet_path}")

    # Remove top-level `(sheet_instances ...)` from a standalone schematic so the
    # root schematic owns page numbering cleanly.
    tree[:] = [c for c in tree if not (isinstance(c, list) and head(c) == "sheet_instances")]

    used = set(existing_refs)
    renames: dict[str, str] = {}
    hier_path = f"/{root_uuid}/{sheet_uuid}"
    pwr_idx = 100

    for sym in find_children(tree, "symbol"):
        # Give each placed symbol a fresh UUID so inserting the same block twice is safe.
        uuid_node = find_child(sym, "uuid")
        if uuid_node and len(uuid_node) >= 2:
            uuid_node[1] = Quoted(str(uuid.uuid4()))

        props = _symbol_props(sym)
        old_ref = _instance_ref(sym) or props.get("Reference", "U?")
        unit_str = scalar_attr(sym, "unit", "1")

        if old_ref.startswith("#"):
            prefix = re.match(r"^(#[A-Za-z]+)", old_ref)
            pref = prefix.group(1) if prefix else "#PWR"
            new_ref = f"{pref}{pwr_idx:04d}"
            pwr_idx += 1
        elif old_ref in renames:
            new_ref = renames[old_ref]
        elif "?" in old_ref or old_ref in used:
            pref, _ = _split_ref(old_ref.rstrip("?"))
            new_ref = next_free_ref(pref or "U", used)
            if old_ref != new_ref:
                renames[old_ref] = new_ref
        else:
            new_ref = old_ref
            used.add(new_ref)

        _set_symbol_reference(sym, new_ref)
        # Ensure `(instances (project "<proj>" (path "/root/sheet" (reference ...) (unit ...))))`
        sym[:] = [c for c in sym if not (isinstance(c, list) and head(c) == "instances")]
        sym.append(
            [
                "instances",
                [
                    "project",
                    Quoted(project_name),
                    [
                        "path",
                        Quoted(hier_path),
                        ["reference", Quoted(new_ref)],
                        ["unit", unit_str],
                    ],
                ],
            ]
        )

    subsheet_path.write_text(serialize_sexpr(tree) + "\n", encoding="utf-8")
    return renames


def add_hierarchical_sheet_to_root(
    root_sch_path: Path,
    project_name: str,
    sheet_name: str,
    sheet_filename: str,
    ports: list[HierarchicalPort],
) -> str:
    """Append a ``(sheet ...)`` block to ``root_sch_path`` and return its UUID."""
    tree = parse_sexpr(root_sch_path.read_text(encoding="utf-8"))
    if head(tree) != "kicad_sch":
        raise ParseError(f"Not a KiCad schematic: {root_sch_path}")

    root_uuid = scalar_attr(tree, "uuid")
    if not root_uuid:
        root_uuid = str(uuid.uuid4())
        tree.insert(2, ["uuid", Quoted(root_uuid)])

    existing_sheets = find_children(tree, "sheet")
    idx = len(existing_sheets)
    x = round(40.64 + (idx % 3) * 55.88, 4)
    y = round(40.64 + (idx // 3) * 40.64, 4)
    width = 35.56
    height = round(max(15.24, 7.62 + len(ports) * 2.54), 4)
    sheet_uuid = str(uuid.uuid4())
    page_num = str(idx + 2)

    sheet_node: list = [
        "sheet",
        ["at", str(x), str(y)],
        ["size", str(width), str(height)],
        ["exclude_from_sim", "no"],
        ["in_bom", "yes"],
        ["on_board", "yes"],
        ["dnp", "no"],
        ["fields_autoplaced", "yes"],
        ["stroke", ["width", "0.1524"], ["type", "solid"]],
        ["fill", ["color", "0", "0", "0", "0.0000"]],
        ["uuid", Quoted(sheet_uuid)],
        [
            "property",
            Quoted("Sheetname"),
            Quoted(sheet_name),
            ["at", str(x), str(round(y - 1.27, 4)), "0"],
            ["effects", ["font", ["size", "1.27", "1.27"]], ["justify", "left", "bottom"]],
        ],
        [
            "property",
            Quoted("Sheetfile"),
            Quoted(sheet_filename),
            ["at", str(x), str(round(y + height + 1.27, 4)), "0"],
            ["effects", ["font", ["size", "1.27", "1.27"]], ["justify", "left", "top"]],
        ],
    ]

    for p_idx, port in enumerate(ports):
        py = round(y + 5.08 + p_idx * 2.54, 4)
        px = round(x + width, 4)
        sheet_node.append(
            [
                "pin",
                Quoted(port.name),
                port.shape if port.shape in VALID_PIN_SHAPES else "bidirectional",
                ["at", str(px), str(py), "0"],
                ["uuid", Quoted(str(uuid.uuid4()))],
                ["effects", ["font", ["size", "1.27", "1.27"]], ["justify", "right"]],
            ]
        )

    sheet_node.append(
        [
            "instances",
            ["project", Quoted(project_name), ["path", Quoted(f"/{root_uuid}"), ["page", Quoted(page_num)]]],
        ]
    )

    # Insert before `(sheet_instances ...)` if present so root layout stays canonical.
    insert_at = len(tree)
    for i, child in enumerate(tree):
        if isinstance(child, list) and head(child) == "sheet_instances":
            insert_at = i
            break
    tree.insert(insert_at, sheet_node)
    root_sch_path.write_text(serialize_sexpr(tree) + "\n", encoding="utf-8")
    return sheet_uuid


def parse_erc_json(report_path: Path) -> ERCSummary:
    data = json.loads(report_path.read_text(encoding="utf-8"))
    violations: list[ERCViolation] = []
    err = warn = 0
    for sheet in data.get("sheets", []):
        sheet_path = sheet.get("path", "/")
        for v in sheet.get("violations", []):
            sev = v.get("severity", "warning")
            if sev == "error":
                err += 1
            elif sev == "warning":
                warn += 1
            items = [it.get("description", "") for it in v.get("items", [])]
            violations.append(
                ERCViolation(
                    type=v.get("type", "unknown"),
                    severity=sev,
                    description=v.get("description", ""),
                    sheet=sheet_path,
                    items=items,
                )
            )
    return ERCSummary(
        source=data.get("source", ""),
        kicad_version=data.get("kicad_version", ""),
        error_count=err,
        warning_count=warn,
        violations=violations,
    )
