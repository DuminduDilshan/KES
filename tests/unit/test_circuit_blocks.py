"""Tests for KES v0.3 Circuit Block Manager + real KiCad hierarchical ERC."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from core.exceptions import KiCadNotFoundError
from core.services.circuit_block_service import BlockManifest, CircuitBlockService
from database.database import Database
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_project import load_project
from integrations.kicad_schematic import collect_project_references, inspect_schematic
from integrations.kicad_version import detect_kicad
from modules.circuit_blocks.page import CircuitBlocksPage

BLOCK_SYM_LIB = """\
(kicad_symbol_lib
\t(version 20231120)
\t(generator "kes_test")
\t(symbol "R_Block"
\t\t(pin_names (offset 0))
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(property "Reference" "R" (at 0 0 0))
\t\t(property "Value" "10k" (at 0 0 0))
\t\t(property "Footprint" "Resistor_SMD:R_0603_1608Metric" (at 0 0 0))
\t\t(symbol "R_Block_1_1"
\t\t\t(pin passive line (at 0 2.54 270) (length 2.54) (name "~") (number "1"))
\t\t\t(pin passive line (at 0 -2.54 90) (length 2.54) (name "~") (number "2"))
\t\t)
\t)
)
"""

BLOCK_SCH = """\
(kicad_sch
\t(version 20231120)
\t(generator "eeschema")
\t(generator_version "8.0")
\t(uuid "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
\t(paper "A4")
\t(lib_symbols
\t\t(symbol "BlockParts:R_Block"
\t\t\t(pin_names (offset 0))
\t\t\t(in_bom yes)
\t\t\t(on_board yes)
\t\t\t(property "Reference" "R" (at 0 0 0))
\t\t\t(property "Value" "10k" (at 0 0 0))
\t\t\t(property "Footprint" "Resistor_SMD:R_0603_1608Metric" (at 0 0 0))
\t\t\t(symbol "R_Block_1_1"
\t\t\t\t(pin passive line (at 0 2.54 270) (length 2.54) (name "~") (number "1"))
\t\t\t\t(pin passive line (at 0 -2.54 90) (length 2.54) (name "~") (number "2"))
\t\t\t)
\t\t)
\t)
\t(symbol
\t\t(lib_id "BlockParts:R_Block")
\t\t(at 101.6 101.6 0)
\t\t(unit 1)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(uuid "12345678-1234-4234-8234-123456789abc")
\t\t(property "Reference" "R1" (at 104.14 101.6 0))
\t\t(property "Value" "10k" (at 104.14 104.14 0))
\t\t(property "Footprint" "Resistor_SMD:R_0603_1608Metric" (at 101.6 101.6 0))
\t\t(property "MPN" "RC0603FR-0710KL" (at 101.6 101.6 0))
\t\t(property "Manufacturer" "Yageo" (at 101.6 101.6 0))
\t)
\t(wire (pts (xy 91.44 99.06) (xy 101.6 99.06)) (uuid "22222222-1234-4234-8234-123456789abc"))
\t(wire (pts (xy 91.44 104.14) (xy 101.6 104.14)) (uuid "33333333-1234-4234-8234-123456789abc"))
\t(hierarchical_label "VIN_SENSE"
\t\t(shape passive)
\t\t(at 91.44 99.06 180)
\t\t(uuid "44444444-1234-4234-8234-123456789abc")
\t)
\t(hierarchical_label "GND_REF"
\t\t(shape passive)
\t\t(at 91.44 104.14 180)
\t\t(uuid "55555555-1234-4234-8234-123456789abc")
\t)
)
"""


def _write_block_inputs(tmp_path: Path) -> tuple[Path, Path]:
    lib = tmp_path / "BlockParts.kicad_sym"
    sch = tmp_path / "sense_block.kicad_sch"
    lib.write_text(BLOCK_SYM_LIB, encoding="utf-8")
    sch.write_text(BLOCK_SCH, encoding="utf-8")
    return sch, lib


def test_create_export_import_and_insert_block_twice(tmp_path, fixtures_dir):
    db = Database()
    db.migrate()
    svc = CircuitBlockService(db)
    sch, lib = _write_block_inputs(tmp_path)

    block = svc.create_block_package(
        BlockManifest(
            slug="Sense_Pull",
            name="Sense Resistor Block",
            category="Signal",
            intended_application="3.3V sense line",
            input_voltage_range="0-5 V",
            output_limits="<= 1 mA",
            verified_status="symbol_checked",
        ),
        source_schematic=sch,
        symbol_libs=[lib],
        dest_parent=tmp_path / "exported_pkg",
    )
    assert block.external_connections == "VIN_SENSE, GND_REF"
    assert (Path(block.package_dir) / "documentation.md").is_file()
    assert (Path(block.package_dir) / "bom.csv").is_file()

    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)
    proj = load_project(proj_dir / "simple_project.kicad_pro")

    # First insertion keeps R1
    rep1 = svc.insert_into_project(block.id, proj, sheet_name="Channel A")
    assert rep1.backup_zip.is_file()
    assert rep1.renamed_references == {}
    assert "BlockParts" in rep1.registered_dependencies

    # Second insertion detects R1 conflict and renames to R2 automatically
    rep2 = svc.insert_into_project(block.id, proj, sheet_name="Channel B")
    assert rep2.renamed_references == {"R1": "R2"}

    all_refs = collect_project_references(proj.schematic_files())
    assert all_refs == {"R1", "R2"}
    root_info = inspect_schematic(proj.root_schematic)
    assert len(root_info.subsheets) == 2
    db.close()


@pytest.mark.kicad
def test_inserted_hierarchical_block_passes_real_kicad_erc(tmp_path, fixtures_dir):
    try:
        inst = detect_kicad()
    except KiCadNotFoundError:
        pytest.skip("KiCad not installed")

    ctx = ApplicationContext()
    ctx.kicad = inst
    svc = CircuitBlockService(ctx.db)
    sch, lib = _write_block_inputs(tmp_path)
    block = svc.create_block_package(
        BlockManifest(slug="ERC_Block", name="ERC Verified Block"),
        source_schematic=sch,
        symbol_libs=[lib],
    )

    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)
    proj = ctx.open_project(proj_dir / "simple_project.kicad_pro")

    cli = KiCadCLI(inst.cli_path)
    rep = svc.insert_into_project(block.id, proj, cli=cli)
    assert rep.erc_before is not None and rep.erc_before.error_count == 0
    # Immediately after insertion, only the two unconnected external sheet pins are flagged
    assert rep.erc_after is not None
    assert {v.type for v in rep.erc_after.violations if v.severity == "error"} == {"pin_not_connected"}
    assert rep.erc_after.error_count == 2

    # Connect the two hierarchical sheet pins on the root sheet (76.2, 45.72) -> (76.2, 48.26)
    # and re-run ERC: 0 errors!
    from integrations.kicad_schematic import parse_erc_json
    from integrations.sexpr import Quoted, parse_sexpr, serialize_sexpr

    root_tree = parse_sexpr(proj.root_schematic.read_text(encoding="utf-8"))
    root_tree.append(
        ["wire", ["pts", ["xy", "76.2", "45.72"], ["xy", "76.2", "48.26"]], ["uuid", Quoted("66666666-1234-4234-8234-123456789abc")]]
    )
    proj.root_schematic.write_text(serialize_sexpr(root_tree) + "\n", encoding="utf-8")
    wired_rep = tmp_path / "wired_erc.json"
    assert cli.run_erc(proj.root_schematic, wired_rep).ok
    assert parse_erc_json(wired_rep).error_count == 0
    ctx.shutdown()


def test_circuit_blocks_ui_page(qtbot, tmp_path):
    ctx = ApplicationContext()
    sch, lib = _write_block_inputs(tmp_path)
    CircuitBlockService(ctx.db).create_block_package(
        BlockManifest(slug="UI_Block", name="UI Block"), source_schematic=sch, symbol_libs=[lib]
    )
    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    win.open_module("Circuit Blocks")
    page = win._pages_by_name["Circuit Blocks"]
    assert isinstance(page, CircuitBlocksPage)
    assert page.table.rowCount() == 1
