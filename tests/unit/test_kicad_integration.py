import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from core.exceptions import KiCadCommandError, KiCadNotFoundError, ProjectError
from integrations import kicad_version
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_project import (
    backup_project,
    collect_project_files,
    load_project,
    restore_backup,
)


@pytest.fixture
def project_copy(tmp_path, fixtures_dir) -> Path:
    dest = tmp_path / "simple_project"
    shutil.copytree(fixtures_dir / "simple_project", dest)
    return dest / "simple_project.kicad_pro"


def _hashes(directory: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}


# ---------------------------------------------------------------- KiCad CLI
def _fake_cli(tmp_path) -> Path:
    exe = tmp_path / "kicad-cli.exe"
    exe.write_text("fake")
    return exe


def test_cli_missing_raises(tmp_path):
    with pytest.raises(KiCadNotFoundError):
        KiCadCLI(tmp_path / "nope.exe")


def test_cli_version_success(tmp_path, monkeypatch):
    def fake_run(cmd, **kw):
        assert cmd[-1] == "version"
        assert kw["timeout"] == 15
        return subprocess.CompletedProcess(cmd, 0, "10.0.7\n", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert KiCadCLI(_fake_cli(tmp_path)).version() == "10.0.7"


def test_cli_failure_with_check(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 3, "", "bad"))
    cli = KiCadCLI(_fake_cli(tmp_path))
    assert not cli.run(["x"]).ok
    with pytest.raises(KiCadCommandError) as exc:
        cli.run(["x"], check=True)
    assert exc.value.returncode == 3


def test_cli_timeout(tmp_path, monkeypatch):
    def boom(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(subprocess, "run", boom)
    with pytest.raises(KiCadCommandError, match="timed out"):
        KiCadCLI(_fake_cli(tmp_path)).run(["x"], timeout=1)


def test_detect_prefers_configured(tmp_path, monkeypatch):
    exe = _fake_cli(tmp_path)
    monkeypatch.setattr(KiCadCLI, "version", lambda self: "10.0.7")
    inst = kicad_version.detect_kicad(exe)
    assert inst.cli_path == exe
    assert inst.major == 10 and inst.is_supported


def test_detect_nothing_found(tmp_path, monkeypatch):
    monkeypatch.setattr(kicad_version, "candidate_paths", lambda configured=None: [tmp_path / "x.exe"])
    with pytest.raises(KiCadNotFoundError):
        kicad_version.detect_kicad()


def test_unsupported_major_flagged(tmp_path):
    inst = kicad_version.KiCadInstallation(tmp_path / "kicad-cli.exe", "8.0.1")
    assert inst.major == 8 and not inst.is_supported


# ------------------------------------------------------------------ projects
def test_load_project_does_not_modify(project_copy):
    before = _hashes(project_copy.parent)
    project = load_project(project_copy)
    assert project.name == "simple_project"
    assert project.root_schematic.exists() and project.board_file.exists()
    assert project.is_valid
    assert _hashes(project_copy.parent) == before


def test_load_project_from_directory(project_copy):
    assert load_project(project_copy.parent).name == "simple_project"


@pytest.mark.parametrize("content", ["{broken", "[1, 2]"])
def test_load_invalid_project(tmp_path, content):
    p = tmp_path / "bad.kicad_pro"
    p.write_text(content)
    with pytest.raises(ProjectError):
        load_project(p)


def test_load_wrong_extension(tmp_path):
    p = tmp_path / "x.txt"
    p.write_text("{}")
    with pytest.raises(ProjectError):
        load_project(p)


def test_missing_pcb_is_warning(project_copy):
    project_copy.with_suffix(".kicad_pcb").unlink()
    project = load_project(project_copy)
    assert any(i.severity == "warning" and "PCB" in i.message for i in project.issues)


def test_backup_and_restore(project_copy, tmp_path):
    project = load_project(project_copy)
    zip_path = backup_project(project, label="test")
    assert zip_path.exists()
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
    assert {"simple_project.kicad_pro", "simple_project.kicad_sch", "simple_project.kicad_pcb"} <= names

    restored_dir = tmp_path / "restored"
    restore_backup(zip_path, restored_dir)
    assert _hashes(restored_dir) == _hashes(project_copy.parent)


def test_restore_rejects_nonempty_target(project_copy, tmp_path):
    zip_path = backup_project(load_project(project_copy))
    target = tmp_path / "t"
    target.mkdir()
    (target / "x").write_text("x")
    with pytest.raises(ProjectError):
        restore_backup(zip_path, target)


def test_restore_rejects_path_traversal(tmp_path):
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../escape.txt", "x")
    with pytest.raises(ProjectError):
        restore_backup(evil, tmp_path / "out")
    assert not (tmp_path / "escape.txt").exists()


def test_collect_skips_backup_dirs(project_copy):
    bdir = project_copy.parent / "simple_project-backups"
    bdir.mkdir()
    (bdir / "old.kicad_sch").write_text("x")
    files = collect_project_files(project_copy.parent)
    assert all("backups" not in str(f) for f in files)
