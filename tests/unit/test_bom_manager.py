"""Tests for KES v0.7 BOM & Procurement Manager."""

from __future__ import annotations

import shutil
from datetime import datetime, timezone

import pytest
from openpyxl import load_workbook

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from core.exceptions import KESError
from core.services.bom_service import BOMService
from integrations.kicad_project import load_project
from integrations.sexpr import Quoted, parse_sexpr, serialize_sexpr
from modules.bom_manager.page import BOMManagerPage


def _sym(ref: str, val: str, fp: str, mpn: str = "", dnp: str = "no", uid: str = "1"):
    node = [
        "symbol",
        ["lib_id", Quoted("Device:R")],
        ["at", "101.6", "101.6", "0"],
        ["unit", "1"],
        ["in_bom", "yes"],
        ["on_board", "yes"],
        ["dnp", dnp],
        ["uuid", Quoted(f"0000000{uid}-1234-4234-8234-123456789abc")],
        ["property", Quoted("Reference"), Quoted(ref), ["at", "0", "0", "0"]],
        ["property", Quoted("Value"), Quoted(val), ["at", "0", "0", "0"]],
        ["property", Quoted("Footprint"), Quoted(fp), ["at", "0", "0", "0"]],
    ]
    if mpn:
        node.append(["property", Quoted("MPN"), Quoted(mpn), ["at", "0", "0", "0"]])
    return node


def test_bom_grouping_pricing_warnings_and_xlsx_export(qtbot, tmp_path, fixtures_dir):
    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)
    sch = proj_dir / "simple_project.kicad_sch"
    tree = parse_sexpr(sch.read_text(encoding="utf-8"))
    tree.append(_sym("R10", "10k", "R_0603", "RC0603FR-0710KL", uid="1"))
    tree.append(_sym("R2", "10k", "R_0603", "RC0603FR-0710KL", uid="2"))
    tree.append(_sym("R1", "10k", "R_0603", "RC0603FR-0710KL", uid="3"))
    tree.append(_sym("C1", "100n", "", "", uid="4"))  # missing MPN & footprint
    tree.append(_sym("R99", "10k", "R_0603", "OTHER-10K-MPN", uid="5"))  # inconsistent MPN for 10k/R_0603
    tree.append(_sym("R50", "10k", "R_0603", "RC0603FR-0710KL", dnp="yes", uid="6"))  # DNP excluded
    tree.append(_sym("#PWR01", "GND", "", "", uid="7"))  # power symbol excluded
    sch.write_text(serialize_sexpr(tree) + "\n", encoding="utf-8")

    ctx = ApplicationContext()
    proj = ctx.open_project(proj_dir / "simple_project.kicad_pro")
    svc = BOMService(ctx.db)

    # Price record requires source URL
    with pytest.raises(KESError):
        svc.record_supplier_price("RC0603FR-0710KL", "DigiKey", "311-10.0KHRCT-ND", 0.02, source_url="")

    svc.record_supplier_price(
        part_number="RC0603FR-0710KL",
        supplier_name="DigiKey",
        supplier_part_number="311-10.0KHRCT-ND",
        unit_price=0.02,
        currency="USD",
        source_url="https://www.digikey.com/en/products/detail/RC0603FR-0710KL",
        retrieved_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )

    rep = svc.generate_bom(proj, board_qty=2)
    assert len(rep.lines) == 3
    assert rep.lines[0].references == ["C1"]
    res_line = rep.lines[1]
    assert res_line.references == ["R1", "R2", "R10"]  # natural sort!
    assert res_line.quantity == 6  # 3 * 2 boards
    assert res_line.extended_price == pytest.approx(0.12)
    assert res_line.price_retrieved_at == "2026-12-01"
    assert rep.missing_mpn_refs == ["C1"]
    assert rep.missing_footprint_refs == ["C1"]
    assert len(rep.inconsistencies) == 1

    csv_file = svc.export_csv(rep, tmp_path / "bom.csv")
    xlsx_file = svc.export_xlsx(rep, tmp_path / "bom.xlsx")
    assert csv_file.is_file()
    wb = load_workbook(xlsx_file)
    ws = wb["BOM"]
    assert ws["A3"].value == "R1, R2, R10"
    assert ws["B3"].value == 6

    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    win.open_module("BOM Manager")
    page = win._pages_by_name["BOM Manager"]
    assert isinstance(page, BOMManagerPage)
    assert page.table.rowCount() == 3
    ctx.shutdown()
