"""Integration tests that run the real KiCad CLI (skipped if not installed)."""

import json
import shutil

import pytest

from core.exceptions import KiCadNotFoundError
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_project import load_project
from integrations.kicad_version import detect_kicad

pytestmark = pytest.mark.kicad


@pytest.fixture(scope="module")
def kicad():
    try:
        return detect_kicad()
    except KiCadNotFoundError:
        pytest.skip("KiCad not installed")


@pytest.fixture
def project(tmp_path, fixtures_dir):
    dest = tmp_path / "simple_project"
    shutil.copytree(fixtures_dir / "simple_project", dest)
    return load_project(dest / "simple_project.kicad_pro")


def test_real_version(kicad):
    assert kicad.major == 10
    assert kicad.gui_path is not None


def test_real_erc(kicad, project, tmp_path):
    report = tmp_path / "erc.json"
    res = KiCadCLI(kicad.cli_path).run_erc(project.root_schematic, report)
    assert res.ok, res.stderr
    data = json.loads(report.read_text(encoding="utf-8"))
    assert "sheets" in data


def test_real_drc(kicad, project, tmp_path):
    report = tmp_path / "drc.json"
    res = KiCadCLI(kicad.cli_path).run_drc(project.board_file, report)
    assert res.ok, res.stderr
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["violations"] == []
    assert data["unconnected_items"] == []
