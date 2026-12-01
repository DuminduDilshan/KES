"""Tests for KES v0.4 Schematic Assistant."""

from __future__ import annotations

import shutil

import pytest

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from core.exceptions import KiCadNotFoundError
from core.services.schematic_service import SchematicService, group_erc_violations
from database.database import Database
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_project import load_project
from integrations.kicad_schematic import ERCSummary, ERCViolation
from integrations.kicad_version import detect_kicad
from integrations.sexpr import Quoted, parse_sexpr, serialize_sexpr
from modules.schematic_assistant.page import SchematicAssistantPage


def _add_unannotated_symbol(sch_path, ref="R?", footprint=""):
    tree = parse_sexpr(sch_path.read_text(encoding="utf-8"))
    tree.append(
        [
            "symbol",
            ["lib_id", Quoted("Device:R")],
            ["at", "101.6", "101.6", "0"],
            ["unit", "1"],
            ["in_bom", "yes"],
            ["on_board", "yes"],
            ["uuid", Quoted("77777777-1234-4234-8234-123456789abc")],
            ["property", Quoted("Reference"), Quoted(ref), ["at", "101.6", "101.6", "0"]],
            ["property", Quoted("Value"), Quoted("4k7"), ["at", "101.6", "104.14", "0"]],
            ["property", Quoted("Footprint"), Quoted(footprint), ["at", "101.6", "101.6", "0"]],
        ]
    )
    sch_path.write_text(serialize_sexpr(tree) + "\n", encoding="utf-8")


def test_review_annotate_and_undo_restores_exact_files(tmp_path, fixtures_dir):
    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)
    proj = load_project(proj_dir / "simple_project.kicad_pro")
    _add_unannotated_symbol(proj.root_schematic, ref="R?", footprint="")
    before_bytes = proj.root_schematic.read_bytes()

    db = Database()
    db.migrate()
    svc = SchematicService(db)
    rev = svc.review_project(proj)
    assert len(rev.unannotated_refs) == 1
    assert len(rev.missing_footprints) == 1

    assigned, bzip = svc.annotate_project(proj)
    assert list(assigned.values()) == ["R1"]
    assert bzip.is_file()
    assert svc.review_project(proj).unannotated_refs == []

    svc.undo_from_backup(proj)
    assert proj.root_schematic.read_bytes() == before_bytes
    db.close()


def test_group_erc_violations():
    summary = ERCSummary(
        source="x.kicad_sch",
        kicad_version="10.0.7",
        error_count=2,
        warning_count=0,
        violations=[
            ERCViolation("pin_not_connected", "error", "Pin not connected", "/", ["U1 pin 1"]),
            ERCViolation("pin_not_connected", "error", "Pin not connected", "/", ["U1 pin 2"]),
        ],
    )
    grouped = group_erc_violations(summary)
    assert len(grouped) == 1
    assert grouped[0].count == 2
    assert "no-connect" in grouped[0].likely_cause


@pytest.mark.kicad
def test_schematic_assistant_real_erc_and_ui(qtbot, tmp_path, fixtures_dir):
    try:
        inst = detect_kicad()
    except KiCadNotFoundError:
        pytest.skip("KiCad not installed")

    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)
    ctx = ApplicationContext()
    ctx.kicad = inst
    ctx.open_project(proj_dir / "simple_project.kicad_pro")

    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    win.open_module("Schematic Assistant")
    page = win._pages_by_name["Schematic Assistant"]
    assert isinstance(page, SchematicAssistantPage)
    page.run_erc()
    assert "0 error(s)" in page.erc_lbl.text()
    ctx.shutdown()
