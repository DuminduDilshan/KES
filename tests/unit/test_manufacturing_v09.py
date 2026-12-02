"""Tests for KES v0.9 3D & Mechanical Integration and Manufacturing Center."""

from __future__ import annotations

import shutil
import zipfile

import pytest

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from core.exceptions import KESError, KiCadNotFoundError
from core.services.manufacturing_service import ManufacturingService
from core.services.mechanical_service import MechanicalService
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_project import load_project
from integrations.kicad_version import detect_kicad
from modules.manufacturing.page import ManufacturingPage
from modules.mechanical.page import MechanicalPage


def test_mechanical_audit_detects_holes_connectors_and_vrml(tmp_path, fixtures_dir):
    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)
    pcb = proj_dir / "simple_project.kicad_pcb"
    txt = pcb.read_text(encoding="utf-8").rstrip()
    extra = """
\t(footprint "MountingHole:MountingHole_3.2mm_M3"
\t\t(layer "F.Cu")
\t\t(at 105 105)
\t\t(property "Reference" "H1" (at 0 0 0) (layer "F.SilkS"))
\t\t(pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask"))
\t)
\t(footprint "Connector:USB_C"
\t\t(layer "F.Cu")
\t\t(at 100 115 90)
\t\t(property "Reference" "J1" (at 0 0 0) (layer "F.SilkS"))
\t\t(model "usb.wrl" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))
\t)
)
"""
    pcb.write_text(txt[:-1] + extra, encoding="utf-8")
    proj = load_project(proj_dir / "simple_project.kicad_pro")
    aud = MechanicalService().audit_board(proj)
    assert len(aud.mounting_holes) == 1
    assert len(aud.connectors) == 1 and aud.connectors[0].rotation_deg == 90.0
    assert aud.vrml_only_refs == ["J1"]


@pytest.mark.kicad
def test_complete_manufacturing_package_and_preflight_block(qtbot, tmp_path, fixtures_dir):
    try:
        inst = detect_kicad()
    except KiCadNotFoundError:
        pytest.skip("KiCad not installed")

    proj_dir = tmp_path / "clean_proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)
    ctx = ApplicationContext()
    ctx.kicad = inst
    proj = ctx.open_project(proj_dir / "simple_project.kicad_pro")
    cli = KiCadCLI(inst.cli_path)

    svc = ManufacturingService(ctx.db)
    pkg = svc.generate_package(proj, cli, tmp_path / "fab_out")
    assert pkg.package_zip.is_file() and pkg.package_zip.stat().st_size > 1000
    with zipfile.ZipFile(pkg.package_zip) as zf:
        names = zf.namelist()
    assert any(n.startswith("gerbers/") for n in names)
    assert any(n.startswith("drill/") for n in names)
    assert any(n.endswith(".step") for n in names)
    assert any(n.endswith("_BOM.xlsx") for n in names)
    assert any(n.endswith("_positions_mm.csv") for n in names)
    assert "fabrication_notes.md" in names

    # Now introduce an unrouted net on a second project copy -> pre-flight MUST block!
    bad_dir = tmp_path / "bad_proj"
    shutil.copytree(fixtures_dir / "simple_project", bad_dir)
    pcb = bad_dir / "simple_project.kicad_pcb"
    txt = pcb.read_text(encoding="utf-8").rstrip()
    pcb.write_text(
        txt[:-1]
        + '\n\t(net 1 "V")\n'
        + '\t(footprint "T:R" (layer "F.Cu") (at 110 110) (property "Reference" "R1" (at 0 0 0) (layer "F.SilkS")) (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "V")))\n'
        + '\t(footprint "T:R" (layer "F.Cu") (at 130 110) (property "Reference" "R2" (at 0 0 0) (layer "F.SilkS")) (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "V")))\n)\n',
        encoding="utf-8",
    )
    bad_proj = load_project(bad_dir / "simple_project.kicad_pro")
    with pytest.raises(KESError, match="Pre-flight blocked"):
        svc.generate_package(bad_proj, cli, tmp_path / "blocked_out")

    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    win.open_module("3D / Mechanical")
    assert isinstance(win._pages_by_name["3D / Mechanical"], MechanicalPage)
    win.open_module("Manufacturing")
    assert isinstance(win._pages_by_name["Manufacturing"], ManufacturingPage)
    ctx.shutdown()


def test_export_turnkey_jlcpcb_bom_and_cpl(tmp_path: Path):
    import csv
    from core.services.bom_service import BOMLine, BOMReport
    from core.services.manufacturing_service import export_turnkey_assembly_files

    report = BOMReport(
        project_name="Demo",
        lines=[
            BOMLine(
                references=["U1"],
                quantity=1,
                value="XC6206P332MR",
                footprint="Package_TO_SOT_SMD:SOT-23",
                part_number="XC6206",
                supplier="LCSC",
                supplier_part_number="C5446",
            ),
            BOMLine(
                references=["R1", "R2"],
                quantity=2,
                value="10k",
                footprint="Resistor_SMD:R_0603",
                part_number="C25804",
            ),
        ],
    )
    pos_csv = tmp_path / "Demo_positions_mm.csv"
    pos_csv.write_text(
        "Ref,Val,Package,PosX,PosY,Rot,Side\n"
        "U1,XC6206P332MR,SOT-23,12.50,-4.00,90,top\n"
        "R1,10k,R_0603,20.00,10.00,0,bottom\n",
        encoding="utf-8",
    )
    bom_p, cpl_p = export_turnkey_assembly_files(report, pos_csv, tmp_path / "asm", vendor="jlcpcb")
    assert bom_p.name == "BOM_JLCPCB.csv" and cpl_p.name == "CPL_JLCPCB.csv"

    with bom_p.open("r", encoding="utf-8") as fh:
        bom_rows = list(csv.reader(fh))
    assert bom_rows[0] == ["Comment", "Designator", "Footprint", "LCSC Part #"]
    assert bom_rows[1] == ["XC6206P332MR", "U1", "Package_TO_SOT_SMD:SOT-23", "C5446"]
    assert bom_rows[2][3] == "C25804"

    with cpl_p.open("r", encoding="utf-8") as fh:
        cpl_rows = list(csv.reader(fh))
    assert cpl_rows[0] == ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"]
    assert cpl_rows[1] == ["U1", "12.50mm", "-4.00mm", "Top", "270"]  # 90 + 180 SOT-23 offset
    assert cpl_rows[2] == ["R1", "20.00mm", "10.00mm", "Bottom", "0"]
