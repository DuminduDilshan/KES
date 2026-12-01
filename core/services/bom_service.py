"""BOM extraction, grouping, procurement pricing & CSV/XLSX export (spec §13)."""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from core.exceptions import KESError
from database.database import Database
from database.models import BOMRecord, Component, ComponentSupplier, Project, Supplier
from integrations.kicad_project import KiCadProject
from integrations.kicad_schematic import inspect_schematic


def _natural_ref_key(ref: str) -> tuple[str, int, str]:
    m = re.match(r"^([A-Za-z_]+)(\d+)(.*)$", ref)
    if m:
        return (m.group(1), int(m.group(2)), m.group(3))
    return (ref, 0, "")


@dataclass
class BOMLine:
    references: list[str]
    quantity: int
    value: str
    footprint: str
    manufacturer: str = ""
    part_number: str = ""
    supplier: str = ""
    supplier_part_number: str = ""
    currency: str = "USD"
    unit_price: float | None = None
    quantity_break: int = 1
    extended_price: float | None = None
    price_source_url: str = ""
    price_retrieved_at: str = ""
    taxes_shipping_included: bool = False
    datasheet: str = ""
    lifecycle_status: str = ""
    notes: str = ""

    @property
    def refs_str(self) -> str:
        return ", ".join(self.references)


@dataclass
class BOMReport:
    project_name: str
    lines: list[BOMLine]
    currency: str = "USD"
    subtotal: float = 0.0
    missing_mpn_refs: list[str] = field(default_factory=list)
    missing_footprint_refs: list[str] = field(default_factory=list)
    inconsistencies: list[str] = field(default_factory=list)


BOM_HEADERS = [
    "Reference",
    "Qty",
    "Value",
    "Footprint",
    "Manufacturer",
    "MPN",
    "Supplier",
    "Supplier PN",
    "Currency",
    "Unit Price",
    "Extended Price",
    "Price Date",
    "Price Source",
    "Tax/Ship Incl.",
    "Datasheet",
    "Status",
    "Notes",
]


class BOMService:
    def __init__(self, db: Database):
        self.db = db

    def record_supplier_price(
        self,
        part_number: str,
        supplier_name: str,
        supplier_part_number: str,
        unit_price: float,
        currency: str = "USD",
        quantity_break: int = 1,
        source_url: str = "manual entry",
        taxes_shipping_included: bool = False,
        retrieved_at: datetime | None = None,
    ) -> None:
        if not part_number.strip() or not supplier_name.strip() or not supplier_part_number.strip():
            raise KESError("Part number, supplier and exact supplier part number are required")
        if unit_price < 0 or quantity_break < 1:
            raise KESError("Unit price must be >= 0 and quantity break >= 1")
        if not source_url.strip():
            raise KESError("Price source (URL or quote reference) is required")

        when = retrieved_at or datetime.now(timezone.utc)
        with self.db.session() as s:
            comp = s.execute(
                select(Component).where(Component.part_number == part_number.strip())
            ).scalars().first()
            if comp is None:
                comp = Component(part_number=part_number.strip(), verified_status="unverified", source="bom")
                s.add(comp)
                s.flush()
            sup = s.execute(
                select(Supplier).where(Supplier.name == supplier_name.strip())
            ).scalar_one_or_none()
            if sup is None:
                sup = Supplier(name=supplier_name.strip())
                s.add(sup)
                s.flush()
            s.add(
                ComponentSupplier(
                    component_id=comp.id,
                    supplier_id=sup.id,
                    supplier_part_number=supplier_part_number.strip(),
                    unit_price=unit_price,
                    currency=currency.upper(),
                    quantity_break=quantity_break,
                    taxes_shipping_included=1 if taxes_shipping_included else 0,
                    source_url=source_url.strip(),
                    retrieved_at=when,
                )
            )

    def generate_bom(self, project: KiCadProject, board_qty: int = 1) -> BOMReport:
        if board_qty < 1:
            raise KESError("Board quantity must be >= 1")

        # Deduplicate multi-unit symbols by (reference) across project sheets
        by_ref: dict[str, dict] = {}
        for sch in project.schematic_files():
            info = inspect_schematic(sch)
            for sym in info.symbols:
                if sym.reference.startswith("#") or not sym.in_bom or sym.dnp:
                    continue
                if sym.reference not in by_ref:
                    by_ref[sym.reference] = {
                        "value": sym.value,
                        "footprint": sym.footprint,
                        "manufacturer": sym.manufacturer,
                        "mpn": sym.part_number,
                        "datasheet": "" if sym.datasheet == "~" else sym.datasheet,
                    }

        missing_mpn: list[str] = []
        missing_fp: list[str] = []
        mpns_for_vf: dict[tuple[str, str], set[str]] = defaultdict(set)
        fps_for_mpn: dict[str, set[str]] = defaultdict(set)

        groups: dict[tuple[str, str, str], list[str]] = defaultdict(list)
        meta_by_group: dict[tuple[str, str, str], dict] = {}

        for ref, d in by_ref.items():
            if not d["mpn"]:
                missing_mpn.append(ref)
            if not d["footprint"]:
                missing_fp.append(ref)
            if d["mpn"]:
                mpns_for_vf[(d["value"], d["footprint"])].add(d["mpn"])
                if d["footprint"]:
                    fps_for_mpn[d["mpn"]].add(d["footprint"])
            key = (d["mpn"] or "", d["value"], d["footprint"])
            groups[key].append(ref)
            meta_by_group.setdefault(key, d)

        inconsistencies: list[str] = []
        for (val, fp), mpns in mpns_for_vf.items():
            if len(mpns) > 1:
                inconsistencies.append(
                    f"Value '{val}' ({fp}) maps to multiple MPNs: {', '.join(sorted(mpns))}"
                )
        for mpn, fps in fps_for_mpn.items():
            if len(fps) > 1:
                inconsistencies.append(
                    f"MPN '{mpn}' is assigned to multiple footprints: {', '.join(sorted(fps))}"
                )

        # Lookup DB enrichment by exact MPN
        with self.db.session() as s:
            db_comps = {
                c.part_number: c
                for c in s.execute(
                    select(Component).options(
                        selectinload(Component.supplier_links).selectinload(ComponentSupplier.supplier)
                    )
                ).scalars()
            }

        lines: list[BOMLine] = []
        subtotal = 0.0
        currency = "USD"

        for key in sorted(groups.keys(), key=lambda k: _natural_ref_key(sorted(groups[k], key=_natural_ref_key)[0])):
            refs = sorted(groups[key], key=_natural_ref_key)
            d = meta_by_group[key]
            mpn = d["mpn"]
            qty = len(refs) * board_qty
            mfr = d["manufacturer"]
            ds = d["datasheet"]
            status = ""
            sup_name = spn = src_url = ret_str = ""
            uprice: float | None = None
            qbreak = 1
            tax_inc = False

            comp = db_comps.get(mpn) if mpn else None
            if comp is not None:
                mfr = mfr or comp.manufacturer
                ds = ds or comp.datasheet_path or comp.datasheet_url or ""
                status = comp.verified_status
                priced = [l for l in comp.supplier_links if l.unit_price is not None]
                best = sorted(priced, key=lambda l: (l.retrieved_at or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
                link = best[0] if best else (comp.supplier_links[0] if comp.supplier_links else None)
                if link is not None:
                    sup_name = link.supplier.name
                    spn = link.supplier_part_number
                    uprice = link.unit_price
                    currency = link.currency or currency
                    qbreak = link.quantity_break
                    tax_inc = bool(link.taxes_shipping_included)
                    src_url = link.source_url or ""
                    ret_str = link.retrieved_at.strftime("%Y-%m-%d") if link.retrieved_at else ""

            ext = round(uprice * qty, 4) if uprice is not None else None
            if ext is not None:
                subtotal += ext

            notes = []
            if not mpn:
                notes.append("MISSING MPN")
            if not d["footprint"]:
                notes.append("MISSING FOOTPRINT")

            lines.append(
                BOMLine(
                    references=refs,
                    quantity=qty,
                    value=d["value"],
                    footprint=d["footprint"],
                    manufacturer=mfr,
                    part_number=mpn,
                    supplier=sup_name,
                    supplier_part_number=spn,
                    currency=currency,
                    unit_price=uprice,
                    quantity_break=qbreak,
                    extended_price=ext,
                    price_source_url=src_url,
                    price_retrieved_at=ret_str,
                    taxes_shipping_included=tax_inc,
                    datasheet=ds,
                    lifecycle_status=status,
                    notes="; ".join(notes),
                )
            )

        return BOMReport(
            project_name=project.name,
            lines=lines,
            currency=currency,
            subtotal=round(subtotal, 4),
            missing_mpn_refs=sorted(missing_mpn, key=_natural_ref_key),
            missing_footprint_refs=sorted(missing_fp, key=_natural_ref_key),
            inconsistencies=inconsistencies,
        )

    def _row_values(self, ln: BOMLine) -> list:
        return [
            ln.refs_str,
            ln.quantity,
            ln.value,
            ln.footprint,
            ln.manufacturer,
            ln.part_number,
            ln.supplier,
            ln.supplier_part_number,
            ln.currency if ln.unit_price is not None else "",
            ln.unit_price if ln.unit_price is not None else "",
            ln.extended_price if ln.extended_price is not None else "",
            ln.price_retrieved_at,
            ln.price_source_url,
            "Yes" if ln.taxes_shipping_included else ("No" if ln.unit_price is not None else ""),
            ln.datasheet,
            ln.lifecycle_status,
            ln.notes,
        ]

    def export_csv(self, report: BOMReport, out_path: Path) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(BOM_HEADERS)
            for ln in report.lines:
                writer.writerow(self._row_values(ln))
            writer.writerow([])
            writer.writerow(["TOTAL", sum(l.quantity for l in report.lines), "", "", "", "", "", "", report.currency, "", report.subtotal])
        self._save_snapshot(report, out_path)
        return out_path

    def export_xlsx(self, report: BOMReport, out_path: Path) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        wb = Workbook()
        ws = wb.active
        ws.title = "BOM"
        ws.append(BOM_HEADERS)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for ln in report.lines:
            ws.append(self._row_values(ln))
        ws.append([])
        ws.append(["TOTAL", sum(l.quantity for l in report.lines), "", "", "", "", "", "", report.currency, "", report.subtotal])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
        wb.save(out_path)
        self._save_snapshot(report, out_path)
        return out_path

    def _save_snapshot(self, report: BOMReport, export_path: Path) -> None:
        with self.db.session() as s:
            proj_row = s.execute(select(Project).where(Project.name == report.project_name)).scalars().first()
            s.add(
                BOMRecord(
                    project_id=proj_row.id if proj_row else None,
                    project_name=report.project_name,
                    line_count=len(report.lines),
                    total_cost=report.subtotal,
                    currency=report.currency,
                    snapshot_json=json.dumps([asdict(l) for l in report.lines]),
                    export_path=str(export_path),
                )
            )
