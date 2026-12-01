"""Format-aware parsers for KiCad `.kicad_sym` and `.kicad_mod` files."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from core.exceptions import ParseError
from integrations.sexpr import find_child, find_children, head, parse_sexpr, scalar_attr, text_of

MPN_KEYS = ("mpn", "mfr. #", "manf#", "manufacturer_part_number", "part number", "partnumber", "lcsc")
MFR_KEYS = ("manufacturer", "mfr", "manf", "manufacturer_name")
PKG_KEYS = ("package", "case")
SUPPLIER_KEYS = ("supplier", "distributor", "vendor")
SUPPLIER_PN_KEYS = ("supplier part number", "supplier_part_number", "digikey", "mouser", "lcsc part #")


@dataclass
class PinInfo:
    number: str
    name: str
    electrical_type: str


@dataclass
class ParsedSymbol:
    name: str
    library_path: Path
    extends: str | None = None
    properties: dict[str, str] = field(default_factory=dict)
    pins: list[PinInfo] = field(default_factory=list)

    def _ci(self, keys: tuple[str, ...]) -> str:
        lowered = {k.lower(): v for k, v in self.properties.items()}
        for k in keys:
            if lowered.get(k):
                return lowered[k].strip()
        return ""

    @property
    def reference(self) -> str:
        return self.properties.get("Reference", "")

    @property
    def value(self) -> str:
        return self.properties.get("Value", self.name)

    @property
    def footprint(self) -> str:
        return self.properties.get("Footprint", "")

    @property
    def datasheet(self) -> str:
        ds = self.properties.get("Datasheet", "")
        return "" if ds == "~" else ds

    @property
    def description(self) -> str:
        return self.properties.get("Description") or self.properties.get("ki_description", "")

    @property
    def keywords(self) -> str:
        return self.properties.get("ki_keywords", "")

    @property
    def manufacturer(self) -> str:
        return self._ci(MFR_KEYS)

    @property
    def part_number(self) -> str:
        return self._ci(MPN_KEYS) or self.value

    @property
    def package(self) -> str:
        pkg = self._ci(PKG_KEYS)
        if pkg:
            return pkg
        if ":" in self.footprint:
            return self.footprint.split(":", 1)[1]
        return self.footprint

    @property
    def supplier(self) -> str:
        return self._ci(SUPPLIER_KEYS)

    @property
    def supplier_part_number(self) -> str:
        return self._ci(SUPPLIER_PN_KEYS)


@dataclass
class ParsedFootprint:
    name: str
    file_path: Path
    library_dir: Path
    header_name: str = ""
    description: str = ""
    tags: str = ""
    properties: dict[str, str] = field(default_factory=dict)
    pad_numbers: list[str] = field(default_factory=list)
    models: list[str] = field(default_factory=list)


def _extract_properties(node: list) -> dict[str, str]:
    props: dict[str, str] = {}
    for prop in find_children(node, "property"):
        if len(prop) >= 3 and not isinstance(prop[1], list) and not isinstance(prop[2], list):
            props[text_of(prop[1])] = text_of(prop[2])
    return props


def _collect_pins(sym_node: list) -> list[PinInfo]:
    pins: list[PinInfo] = []
    # Pins live inside unit sub-symbols `(symbol "NAME_1_1" (pin ...))` or directly.
    targets = [sym_node, *find_children(sym_node, "symbol")]
    for target in targets:
        for p in find_children(target, "pin"):
            etype = text_of(p[1]) if len(p) >= 2 and not isinstance(p[1], list) else ""
            name_node = find_child(p, "name")
            num_node = find_child(p, "number")
            pname = text_of(name_node[1]) if name_node and len(name_node) >= 2 else ""
            pnum = text_of(num_node[1]) if num_node and len(num_node) >= 2 else ""
            pins.append(PinInfo(number=pnum, name=pname, electrical_type=etype))
    return pins


def parse_symbol_library(path: str | Path) -> list[ParsedSymbol]:
    lib_path = Path(path)
    try:
        raw = lib_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ParseError(f"Cannot read symbol library {lib_path}: {exc}") from exc
    tree = parse_sexpr(raw)
    if head(tree) != "kicad_symbol_lib":
        raise ParseError(f"Not a KiCad symbol library: {lib_path}")

    by_name: dict[str, ParsedSymbol] = {}
    for sym in find_children(tree, "symbol"):
        if len(sym) < 2 or isinstance(sym[1], list):
            continue
        name = text_of(sym[1])
        ext = scalar_attr(sym, "extends") or None
        parsed = ParsedSymbol(
            name=name,
            library_path=lib_path,
            extends=ext,
            properties=_extract_properties(sym),
            pins=_collect_pins(sym),
        )
        by_name[name] = parsed

    # Inherit pins and generic properties from parent when `(extends ...)` is
    # used, without copying part-specific order codes onto a different variant.
    non_inherited = {*MPN_KEYS, *SUPPLIER_PN_KEYS}
    for sym in by_name.values():
        if sym.extends and sym.extends in by_name:
            parent = by_name[sym.extends]
            merged = {
                k: v for k, v in parent.properties.items() if k.lower() not in non_inherited
            }
            merged.update(sym.properties)
            sym.properties = merged
            if not sym.pins:
                sym.pins = list(parent.pins)
    return list(by_name.values())


def parse_footprint_file(path: str | Path) -> ParsedFootprint:
    fp_path = Path(path)
    try:
        raw = fp_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ParseError(f"Cannot read footprint {fp_path}: {exc}") from exc
    tree = parse_sexpr(raw)
    if head(tree) not in ("footprint", "module"):
        raise ParseError(f"Not a KiCad footprint: {fp_path}")
    header_name = text_of(tree[1]) if len(tree) >= 2 and not isinstance(tree[1], list) else fp_path.stem
    name = fp_path.stem if fp_path.suffix.lower() == ".kicad_mod" else header_name
    pads: list[str] = []
    for pad in find_children(tree, "pad"):
        if len(pad) >= 2 and not isinstance(pad[1], list):
            pads.append(text_of(pad[1]))
    models: list[str] = []
    for mdl in find_children(tree, "model"):
        if len(mdl) >= 2 and not isinstance(mdl[1], list):
            models.append(text_of(mdl[1]))
    return ParsedFootprint(
        name=name,
        file_path=fp_path,
        library_dir=fp_path.parent,
        header_name=header_name,
        description=scalar_attr(tree, "descr"),
        tags=scalar_attr(tree, "tags"),
        properties=_extract_properties(tree),
        pad_numbers=pads,
        models=models,
    )
