"""Step 1 (v1.1) unit tests: project discovery, standalone inputs, ZIPs, multi-project & file roles."""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

import pytest

from modules.project_dependency_manager.analyzers.project_analyzer import (
    AmbiguousProjectError,
    discover_project,
)
from modules.project_dependency_manager.models import FileRole


def test_discover_full_project_with_hierarchical_sheet_and_unrelated_files(tmp_path, fixtures_dir):
    proj_dir = tmp_path / "board"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)

    # Add a hierarchical child sheet referenced from root + an unreferenced unrelated file
    sub = proj_dir / "power_sub.kicad_sch"
    sub.write_text(
        '(kicad_sch\n\t(version 20231120)\n\t(generator "eeschema")\n\t(generator_version "10.0")\n'
        '\t(uuid "99999999-1111-4222-8333-444444444444")\n\t(paper "A4")\n\t(lib_symbols)\n)\n',
        encoding="utf-8",
    )
    root_sch = proj_dir / "simple_project.kicad_sch"
    txt = root_sch.read_text(encoding="utf-8").rstrip()
    root_sch.write_text(
        txt[:-1]
        + '\n\t(sheet (at 50 50) (size 20 20) (uuid "88888888-1111-4222-8333-444444444444") '
        '(property "Sheetname" "Power" (at 50 49 0)) '
        '(property "Sheetfile" "power_sub.kicad_sch" (at 50 71 0)))\n)\n',
        encoding="utf-8",
    )
    (proj_dir / "simple_project.kicad_dru").write_text("(version 1)\n", encoding="utf-8")
    (proj_dir / "random_notes.bak").write_text("unrelated", encoding="utf-8")
    (proj_dir / "other_board.kicad_pcb").write_text("(kicad_pcb (version 20240108))", encoding="utf-8")

    before = {p.name: p.read_bytes() for p in proj_dir.iterdir() if p.is_file()}
    disc = discover_project(proj_dir / "simple_project.kicad_pro")
    assert {p.name: p.read_bytes() for p in proj_dir.iterdir() if p.is_file()} == before

    assert disc.project_name == "simple_project"
    assert len(disc.schematic_sheets) == 2
    by_rel = {it.relative_path: it for it in disc.inventory}
    assert by_rel["simple_project.kicad_pro"].role == FileRole.REQUIRED
    assert by_rel["power_sub.kicad_sch"].role == FileRole.REQUIRED
    assert by_rel["simple_project.kicad_dru"].role == FileRole.OPTIONAL
    assert by_rel["simple_project.kicad_dru"].include_in_export is True
    assert by_rel["random_notes.bak"].role == FileRole.UNRELATED
    assert by_rel["random_notes.bak"].include_in_export is False
    assert by_rel["other_board.kicad_pcb"].belongs_to_project is False


def test_discover_standalone_schematic_reports_missing_context(tmp_path):
    sch = tmp_path / "lone.kicad_sch"
    sch.write_text('(kicad_sch (version 20231120) (uuid "11111111-2222-4333-8444-555555555555"))', encoding="utf-8")
    disc = discover_project(sch)
    assert disc.project_file is None
    assert disc.root_schematic == sch.resolve()
    assert disc.board_file is None
    assert any(".kicad_pro" in m for m in disc.missing_context)
    assert any("PCB" in m for m in disc.missing_context)


def test_discover_multi_project_folder_raises_until_selected(tmp_path, fixtures_dir):
    for name in ("proj_a", "proj_b"):
        d = tmp_path / name
        shutil.copytree(fixtures_dir / "simple_project", d)
        for f in list(d.iterdir()):
            f.rename(d / f.name.replace("simple_project", name))

    with pytest.raises(AmbiguousProjectError) as exc:
        discover_project(tmp_path)
    assert len(exc.value.candidates) == 2

    chosen = discover_project(tmp_path, selected_project_file=exc.value.candidates[1])
    assert chosen.project_name == "proj_b"


def test_discover_zip_and_corrupt_file_detection(tmp_path, fixtures_dir):
    zpath = tmp_path / "bundle.zip"
    src_dir = fixtures_dir / "simple_project"
    with zipfile.ZipFile(zpath, "w") as zf:
        for f in src_dir.iterdir():
            zf.writestr(f"nested/{f.name}", f.read_bytes())
        zf.writestr("nested/broken.kicad_sym", "(unclosed_sexpr")

    disc = discover_project(zpath)
    try:
        assert disc.owns_staging is True
        assert disc.project_name == "simple_project"
        assert any("broken.kicad_sym" in e for e in disc.parse_errors)
    finally:
        disc.cleanup_staging()
