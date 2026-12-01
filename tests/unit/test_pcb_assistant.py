"""Tests for KES v0.6 PCB Layout Assistant (dimensions, unrouted nets & DRC)."""

from __future__ import annotations

import shutil

import pytest

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from core.exceptions import KiCadNotFoundError
from core.services.pcb_service import PCBService
from database.database import Database
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_pcb import inspect_board
from integrations.kicad_project import load_project
from integrations.kicad_version import detect_kicad
from modules.pcb_assistant.page import PCBAssistantPage


def test_board_inspection_dimensions_and_layers(fixtures_dir):
    info = inspect_board(fixtures_dir / "simple_project" / "simple_project.kicad_pcb")
    assert info.width_mm == 50.0
    assert info.height_mm == 30.0
    assert info.thickness_mm == 1.6
    assert info.copper_layers == ["F.Cu", "B.Cu"]


@pytest.mark.kicad
def test_pcb_assistant_detects_unrouted_net_without_corrupting_board(qtbot, tmp_path, fixtures_dir):
    try:
        inst = detect_kicad()
    except KiCadNotFoundError:
        pytest.skip("KiCad not installed")

    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)
    pcb = proj_dir / "simple_project.kicad_pcb"

    # Place two footprints with pads on net 1 ("VCC") and NO track -> must report 1 unconnected item!
    txt = pcb.read_text(encoding="utf-8").rstrip()
    assert txt.endswith(")")
    extra = """
\t(net 1 "VCC")
\t(footprint "Test:R_0603"
\t\t(layer "F.Cu")
\t\t(at 115 115)
\t\t(property "Reference" "R1" (at 0 0 0) (layer "F.SilkS"))
\t\t(property "Value" "10k" (at 0 0 0) (layer "F.Fab"))
\t\t(pad "1" smd rect (at -0.8 0) (size 0.8 0.8) (layers "F.Cu" "F.Paste" "F.Mask") (net 1 "VCC"))
\t)
\t(footprint "Test:R_0603"
\t\t(layer "F.Cu")
\t\t(at 135 115)
\t\t(property "Reference" "R2" (at 0 0 0) (layer "F.SilkS"))
\t\t(property "Value" "10k" (at 0 0 0) (layer "F.Fab"))
\t\t(pad "1" smd rect (at -0.8 0) (size 0.8 0.8) (layers "F.Cu" "F.Paste" "F.Mask") (net 1 "VCC"))
\t)
)
"""
    pcb.write_text(txt[:-1] + extra, encoding="utf-8")
    before = pcb.read_bytes()

    ctx = ApplicationContext()
    ctx.kicad = inst
    proj = ctx.open_project(proj_dir / "simple_project.kicad_pro")

    svc = PCBService(ctx.db)
    info, groups, notes = svc.inspect_project_board(proj)
    assert len(info.footprints) == 2
    assert groups == {"R": ["R1", "R2"]}
    assert len(notes) == 2  # both missing 3D models

    summary, _ = svc.run_drc(proj, KiCadCLI(inst.cli_path))
    assert summary.unconnected_count == 1
    assert pcb.read_bytes() == before  # board never modified

    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    win.open_module("PCB Assistant")
    page = win._pages_by_name["PCB Assistant"]
    assert isinstance(page, PCBAssistantPage)
    assert "50.0 x 30.0 mm" in page.summary_lbl.text()
    page.run_drc()
    assert "1 unconnected" in page.drc_lbl.text()
    ctx.shutdown()
