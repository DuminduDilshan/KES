"""Component search, detail retrieval, SVG preview generation and verification."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from core import paths
from core.exceptions import KESError
from core.logging_config import get_logger
from database.database import Database
from database.models import (
    VERIFICATION_STATES,
    Component,
    ComponentSupplier,
    ComponentTag,
    FootprintLibrary,
    SymbolLibrary,
)
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_library_parser import parse_footprint_file, parse_symbol_library

log = get_logger("component_service")


@dataclass
class ComponentFilter:
    query: str = ""
    exact: bool = False
    manufacturer: str = ""
    package: str = ""
    library: str = ""
    verified_status: str = ""
    tag: str = ""


@dataclass
class ComponentDetail:
    component: Component
    symbol_lib_path: str | None
    footprint_lib_dir: str | None
    tags: list[str] = field(default_factory=list)
    suppliers: list[tuple[str, str]] = field(default_factory=list)  # (supplier, spn)


class ComponentService:
    def __init__(self, db: Database):
        self.db = db

    def search(self, flt: ComponentFilter | None = None) -> list[Component]:
        flt = flt or ComponentFilter()
        stmt = select(Component).options(selectinload(Component.tags)).order_by(Component.part_number)

        q = flt.query.strip()
        if q:
            if flt.exact:
                low = q.lower()
                tag_sub = select(ComponentTag.component_id).where(func.lower(ComponentTag.tag) == low)
                sup_sub = select(ComponentSupplier.component_id).where(
                    func.lower(ComponentSupplier.supplier_part_number) == low
                )
                stmt = stmt.where(
                    or_(
                        func.lower(Component.part_number) == low,
                        func.lower(Component.manufacturer) == low,
                        func.lower(Component.symbol_name) == low,
                        func.lower(Component.footprint_name) == low,
                        func.lower(Component.package) == low,
                        Component.id.in_(tag_sub),
                        Component.id.in_(sup_sub),
                    )
                )
            else:
                pat = f"%{q}%"
                tag_sub = select(ComponentTag.component_id).where(ComponentTag.tag.ilike(pat))
                sup_sub = select(ComponentSupplier.component_id).where(
                    ComponentSupplier.supplier_part_number.ilike(pat)
                )
                stmt = stmt.where(
                    or_(
                        Component.part_number.ilike(pat),
                        Component.manufacturer.ilike(pat),
                        Component.description.ilike(pat),
                        Component.package.ilike(pat),
                        Component.symbol_name.ilike(pat),
                        Component.footprint_name.ilike(pat),
                        Component.id.in_(tag_sub),
                        Component.id.in_(sup_sub),
                    )
                )

        if flt.manufacturer:
            stmt = stmt.where(Component.manufacturer == flt.manufacturer)
        if flt.package:
            stmt = stmt.where(Component.package == flt.package)
        if flt.library:
            stmt = stmt.where(
                or_(
                    Component.symbol_library == flt.library,
                    Component.footprint_library == flt.library,
                )
            )
        if flt.verified_status:
            stmt = stmt.where(Component.verified_status == flt.verified_status)
        if flt.tag:
            stmt = stmt.where(
                Component.id.in_(select(ComponentTag.component_id).where(ComponentTag.tag == flt.tag))
            )

        with self.db.session() as s:
            return list(s.execute(stmt).scalars().all())

    def find_potential_duplicates(
        self,
        mpn: str = "",
        lcsc_id: str = "",
        symbol_name: str = "",
    ) -> list[Component]:
        """Return existing indexed Components matching MPN, LCSC ID, or symbol name (case-insensitive)."""
        clauses = []
        mpn_c = mpn.strip().lower()
        lcsc_c = lcsc_id.strip().lower()
        sym_c = symbol_name.strip().lower()
        if mpn_c:
            clauses.append(func.lower(Component.part_number) == mpn_c)
        if sym_c:
            clauses.append(func.lower(Component.symbol_name) == sym_c)
        if lcsc_c:
            sup_sub = select(ComponentSupplier.component_id).where(
                func.lower(ComponentSupplier.supplier_part_number) == lcsc_c
            )
            clauses.append(Component.id.in_(sup_sub))
        if not clauses:
            return []
        stmt = select(Component).where(or_(*clauses)).order_by(Component.id.desc()).limit(10)
        with self.db.session() as s:
            return list(s.execute(stmt).scalars().all())

    def distinct_facets(self) -> dict[str, list[str]]:
        with self.db.session() as s:
            mfrs = sorted(
                x for x in s.execute(select(Component.manufacturer).distinct()).scalars() if x
            )
            pkgs = sorted(x for x in s.execute(select(Component.package).distinct()).scalars() if x)
            slibs = set(s.execute(select(Component.symbol_library).distinct()).scalars())
            flibs = set(s.execute(select(Component.footprint_library).distinct()).scalars())
            libs = sorted(x for x in (slibs | flibs) if x)
        return {"manufacturers": mfrs, "packages": pkgs, "libraries": libs}

    def get_detail(self, component_id: int) -> ComponentDetail:
        with self.db.session() as s:
            comp = s.execute(
                select(Component)
                .options(
                    selectinload(Component.tags),
                    selectinload(Component.supplier_links).selectinload(ComponentSupplier.supplier),
                )
                .where(Component.id == component_id)
            ).scalar_one_or_none()
            if comp is None:
                raise KESError(f"Component {component_id} not found")
            sym_path = None
            if comp.symbol_library_id:
                sl = s.get(SymbolLibrary, comp.symbol_library_id)
                sym_path = sl.file_path if sl else None
            fp_dir = None
            if comp.footprint_library_id:
                fl = s.get(FootprintLibrary, comp.footprint_library_id)
                fp_dir = fl.dir_path if fl else None
            return ComponentDetail(
                component=comp,
                symbol_lib_path=sym_path,
                footprint_lib_dir=fp_dir,
                tags=[t.tag for t in comp.tags],
                suppliers=[(lnk.supplier.name, lnk.supplier_part_number) for lnk in comp.supplier_links],
            )

    def run_structural_checks(self, component_id: int) -> tuple[str, list[str]]:
        """Update verification status based on actual file checks (spec §17.3)."""
        notes: list[str] = []
        detail = self.get_detail(component_id)
        comp = detail.component
        new_state = comp.verified_status

        if comp.part_number and (comp.manufacturer or comp.description):
            new_state = "metadata_checked"
            notes.append("Metadata present (part number + manufacturer/description).")

        sym_ok = False
        if detail.symbol_lib_path and Path(detail.symbol_lib_path).is_file():
            syms = {s.name: s for s in parse_symbol_library(detail.symbol_lib_path)}
            if comp.symbol_name in syms and syms[comp.symbol_name].pins:
                sym_ok = True
                new_state = "symbol_checked"
                notes.append(f"Symbol '{comp.symbol_name}' parsed ({len(syms[comp.symbol_name].pins)} pins).")
            else:
                notes.append("Symbol missing or has 0 pins.")

        fp_ok = False
        if comp.footprint_file and Path(comp.footprint_file).is_file():
            fp = parse_footprint_file(comp.footprint_file)
            if fp.pad_numbers:
                fp_ok = True
                if sym_ok:
                    new_state = "footprint_checked"
                notes.append(f"Footprint '{fp.name}' parsed ({len(fp.pad_numbers)} pads).")
            else:
                notes.append("Footprint has 0 pads.")

        if sym_ok and fp_ok and comp.model_path and Path(comp.model_path).is_file():
            if Path(comp.model_path).stat().st_size > 0:
                new_state = "3d_checked"
                notes.append(f"3D model file exists ({Path(comp.model_path).name}).")

        assert new_state in VERIFICATION_STATES
        with self.db.session() as s:
            row = s.get(Component, component_id)
            if row:
                row.verified_status = new_state
        return new_state, notes

    # ------------------------------------------------------------ SVG previews
    def render_symbol_svg(self, detail: ComponentDetail, cli: KiCadCLI) -> Path | None:
        if not detail.symbol_lib_path or not detail.component.symbol_name:
            return None
        lib = Path(detail.symbol_lib_path)
        if not lib.is_file():
            return None
        key = hashlib.sha1(f"sym|{lib}|{lib.stat().st_mtime_ns}|{detail.component.symbol_name}".encode()).hexdigest()[:16]
        out_dir = paths.app_data_dir() / "preview_cache" / f"sym_{key}"
        cached = list(out_dir.glob("*.svg"))
        if cached:
            return cached[0]
        res = cli.export_symbol_svg(lib, out_dir, symbol=detail.component.symbol_name)
        return res.outputs[0] if res.ok and res.outputs else None

    def render_footprint_svg(self, detail: ComponentDetail, cli: KiCadCLI) -> Path | None:
        if not detail.footprint_lib_dir or not detail.component.footprint_name:
            return None
        fp_dir = Path(detail.footprint_lib_dir)
        if not fp_dir.is_dir():
            return None
        mtime = Path(detail.component.footprint_file).stat().st_mtime_ns if detail.component.footprint_file and Path(detail.component.footprint_file).is_file() else 0
        key = hashlib.sha1(f"fp|{fp_dir}|{mtime}|{detail.component.footprint_name}".encode()).hexdigest()[:16]
        out_dir = paths.app_data_dir() / "preview_cache" / f"fp_{key}"
        cached = list(out_dir.glob("*.svg"))
        if cached:
            return cached[0]
        res = cli.export_footprint_svg(fp_dir, out_dir, footprint=detail.component.footprint_name)
        return res.outputs[0] if res.ok and res.outputs else None
