"""Phase 1 tests: LCSC ID validation, easyeda2kicad detection/runner, staging & asset scanner."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.exceptions import KESError
from modules.lcsc_importer import lcsc_backend
from modules.lcsc_importer.asset_scanner import scan_staged_assets
from modules.lcsc_importer.models import BackendInfo
from modules.lcsc_importer.staging_manager import create_staging_workspace


def _write_sample_staged_files(staging_dir: Path, with_3d: bool = True) -> None:
    (staging_dir / "staged.kicad_sym").write_text(
        """(kicad_symbol_lib
\t(version 20231120)
\t(generator "easyeda2kicad")
\t(symbol "TPS5430DDAR"
\t\t(property "Reference" "U" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(property "Value" "TPS5430DDAR" (at 0 -2 0) (effects (font (size 1.27 1.27))))
\t\t(property "Footprint" "staged:SOIC-8_EP" (at 0 -4 0) (effects (font (size 1.27 1.27))))
\t\t(property "Datasheet" "https://www.ti.com/lit/ds/symlink/tps5430.pdf" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(property "Manufacturer" "Texas Instruments" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(property "MPN" "TPS5430DDAR" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(property "Description" "Step-Down Converter" (at 0 0 0) (effects (font (size 1.27 1.27))))
\t\t(symbol "TPS5430DDAR_0_1"
\t\t\t(rectangle (start -5 5) (end 5 -5) (stroke (width 0.254) (type default)) (fill (type background)))
\t\t)
\t\t(symbol "TPS5430DDAR_1_1"
\t\t\t(pin input line (at -7.62 2.54 0) (length 2.54) (name "BOOT") (number "1"))
\t\t\t(pin input line (at -7.62 -2.54 0) (length 2.54) (name "VIN") (number "2"))
\t\t)
\t)
)
""",
        encoding="utf-8",
    )
    fp_dir = staging_dir / "staged.pretty"
    fp_dir.mkdir(parents=True, exist_ok=True)
    model_line = (
        '\t(model "staged.3dshapes/SOIC-8_EP.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))\n'
        if with_3d
        else ""
    )
    (fp_dir / "SOIC-8_EP.kicad_mod").write_text(
        f"""(footprint "SOIC-8_EP"
\t(version 20240108)
\t(generator "easyeda2kicad")
\t(layer "F.Cu")
\t(property "Reference" "REF**" (at 0 -3 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))
\t(property "Value" "SOIC-8_EP" (at 0 3 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))
\t(pad "1" smd rect (at -2 1) (size 1.2 0.6) (layers "F.Cu" "F.Paste" "F.Mask"))
\t(pad "2" smd rect (at -2 -1) (size 1.2 0.6) (layers "F.Cu" "F.Paste" "F.Mask"))
{model_line})
""",
        encoding="utf-8",
    )
    if with_3d:
        m_dir = staging_dir / "staged.3dshapes"
        m_dir.mkdir(parents=True, exist_ok=True)
        (m_dir / "SOIC-8_EP.step").write_text("ISO-10303-21;HEADER;ENDSEC;DATA;ENDSEC;END-ISO-10303-21;\n", encoding="utf-8")
        (m_dir / "SOIC-8_EP.wrl").write_text("#VRML V2.0 utf8\nShape { geometry Box { size 5 4 1.5 } }\n", encoding="utf-8")


def test_validate_lcsc_id_formats():
    assert lcsc_backend.validate_lcsc_id(" c2040 ") == "C2040"
    assert lcsc_backend.validate_lcsc_id("C123456") == "C123456"
    for bad in ("", "2040", "C0", "C12", "D2040", "C2040_ABC", "C12-34"):
        with pytest.raises(KESError):
            lcsc_backend.validate_lcsc_id(bad)


def test_detect_backend_variants(monkeypatch):
    # Configured executable detected cleanly
    def fake_probe_exe(cmd, timeout=10.0):
        if cmd == ["C:/tools/easyeda2kicad.exe", "--help"]:
            return True, "1.0.1"
        return False, ""

    monkeypatch.setattr(lcsc_backend, "_probe_command", fake_probe_exe)
    monkeypatch.setattr(lcsc_backend.shutil, "which", lambda _name: None)
    info = lcsc_backend.detect_backend("C:/tools/easyeda2kicad.exe")
    assert info.available is True
    assert info.command == ["C:/tools/easyeda2kicad.exe"]
    assert info.version == "1.0.1"

    # Configured Python interpreter uses `-m easyeda2kicad`
    def fake_probe_py(cmd, timeout=10.0):
        if cmd == ["C:/py/python.exe", "-m", "easyeda2kicad", "--help"]:
            return True, "1.0.1"
        return False, ""

    monkeypatch.setattr(lcsc_backend, "_probe_command", fake_probe_py)
    info_py = lcsc_backend.detect_backend("C:/py/python.exe")
    assert info_py.available is True
    assert info_py.command == ["C:/py/python.exe", "-m", "easyeda2kicad"]

    # Missing backend gives actionable error
    monkeypatch.setattr(lcsc_backend, "_probe_command", lambda *_a, **_kw: (False, ""))
    missing = lcsc_backend.detect_backend(None)
    assert missing.available is False
    assert "pip install easyeda2kicad" in missing.error


def test_run_conversion_and_asset_scanner(tmp_path: Path, monkeypatch):
    backend = BackendInfo(
        available=True,
        command=["easyeda2kicad"],
        version="1.0.1",
        executable_path="easyeda2kicad",
    )

    def fake_run_ok(cmd, **_kwargs):
        out_sym = Path(cmd[cmd.index("--output") + 1])
        _write_sample_staged_files(out_sym.parent, with_3d=True)
        return SimpleNamespace(returncode=0, stdout="Created component TPS5430DDAR", stderr="")

    monkeypatch.setattr(lcsc_backend.subprocess, "run", fake_run_ok)
    with create_staging_workspace("C2040") as ws:
        res = lcsc_backend.run_conversion("c2040", ws.raw_dir, backend)
        assert res.ok is True
        assets = scan_staged_assets("C2040", ws.raw_dir, backend_version=backend.version, raw_logs=res.stdout)
        assert assets.original_symbol_name == "TPS5430DDAR"
        assert assets.original_footprint_name == "SOIC-8_EP"
        assert assets.manufacturer == "Texas Instruments"
        assert assets.mpn == "TPS5430DDAR"
        assert assets.reference_prefix == "U"
        assert len(assets.model_files) == 2

    # Missing 3D model still scans cleanly
    no3d_dir = tmp_path / "no3d"
    no3d_dir.mkdir()
    _write_sample_staged_files(no3d_dir, with_3d=False)
    assets_no3d = scan_staged_assets("C9999", no3d_dir)
    assert assets_no3d.model_files == []
    assert assets_no3d.parsed_symbol is not None
    assert assets_no3d.parsed_footprint is not None

    # Network error and timeout translate into user-friendly error messages
    def fake_run_net_err(*_a, **_kw):
        return SimpleNamespace(returncode=1, stdout="", stderr="ConnectionError: Max retries exceeded")

    monkeypatch.setattr(lcsc_backend.subprocess, "run", fake_run_net_err)
    res_net = lcsc_backend.run_conversion("C2040", tmp_path / "fail_net", backend)
    assert res_net.ok is False
    assert "Network error" in res_net.error_message

    def fake_run_timeout(*_a, **_kw):
        raise subprocess.TimeoutExpired(cmd="easyeda2kicad", timeout=5)

    monkeypatch.setattr(lcsc_backend.subprocess, "run", fake_run_timeout)
    res_to = lcsc_backend.run_conversion("C2040", tmp_path / "fail_to", backend, timeout=5)
    assert res_to.ok is False
    assert "Timed out" in res_to.error_message
