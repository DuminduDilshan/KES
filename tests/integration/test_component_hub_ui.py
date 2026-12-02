"""Integration test for KES v2.3 unified AddComponentHubPage, Guided Mode & LCSC/ZIP flows."""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

from PySide6.QtWidgets import QMessageBox

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from integrations.kicad_library_parser import parse_footprint_file, parse_symbol_library
from modules.component_hub.page import AddComponentHubPage
from modules.lcsc_importer.asset_scanner import scan_staged_assets
from tests.unit.test_lcsc_backend import _write_sample_staged_files


def _make_sample_zip(zip_path: Path) -> Path:
    sym = (
        '(kicad_symbol_lib (version 20231120) (generator "kes_hub_test")\n'
        '\t(symbol "HUB_REG" (in_bom yes) (on_board yes)\n'
        '\t\t(property "Reference" "U" (at 0 2.54 0))\n'
        '\t\t(property "Value" "HUB_REG" (at 0 -2.54 0))\n'
        '\t\t(property "Footprint" "Vendor:HUB_FP" (at 0 0 0))\n'
        '\t\t(property "Manufacturer" "ApexSemi" (at 0 0 0))\n'
        '\t\t(property "MPN" "APX-1117" (at 0 0 0))\n'
        '\t\t(symbol "HUB_REG_1_1"\n'
        '\t\t\t(pin passive line (at -5.08 0 0) (length 2.54) (name "IN" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))\n'
        '\t\t\t(pin passive line (at 5.08 0 180) (length 2.54) (name "OUT" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))\n'
        '\t\t)\n'
        '\t)\n'
        ')\n'
    )
    fp = (
        '(footprint "HUB_FP"\n'
        '\t(layer "F.Cu")\n'
        '\t(pad "1" smd rect (at -1.0 0) (size 0.8 0.8) (layers "F.Cu" "F.Mask"))\n'
        '\t(pad "2" smd rect (at 1.0 0) (size 0.8 0.8) (layers "F.Cu" "F.Mask"))\n'
        '\t(model "OLD/model.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))\n'
        ')\n'
    )
    step = "ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1=CARTESIAN_POINT('',(0.0,0.0,0.0));\nENDSEC;\nEND-ISO-10303-21;\n"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("HUB_REG.kicad_sym", sym)
        zf.writestr("Vendor.pretty/HUB_FP.kicad_mod", fp)
        zf.writestr("HUB_FP.step", step)
    return zip_path


def test_add_component_hub_guided_zip_and_lcsc_flow(qtbot, tmp_path: Path, fixtures_dir: Path, monkeypatch):
    modal_errors: list[str] = []
    monkeypatch.setattr(QMessageBox, "critical", lambda _p, t, m, *a, **kw: modal_errors.append(f"CRITICAL {t}: {m}"))
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, t, m, *a, **kw: modal_errors.append(f"WARNING {t}: {m}"))

    proj_dir = tmp_path / "proj"
    shutil.copytree(fixtures_dir / "simple_project", proj_dir)

    ctx = ApplicationContext()
    ctx.refresh_kicad()
    ctx.open_project(proj_dir / "simple_project.kicad_pro")

    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    try:
        win.open_module("Add Component")
        hub = win._pages_by_name["Add Component"]
        assert isinstance(hub, AddComponentHubPage)

        # Guided Mode: AdvancedDrawer collapsed by default
        assert hub.advanced_drawer.is_expanded() is False
        assert hub.scope_proj_radio.isChecked() is True

        # Step 1 -> Analyze ZIP -> Step 2
        zp = _make_sample_zip(tmp_path / "hub_part.zip")
        hub.start_zip_analysis(zp)
        qtbot.waitUntil(lambda: hub._active_worker is None, timeout=15000)
        assert not modal_errors
        assert hub.stack.currentIndex() == 1
        assert hub.sym_name_edit.text() == "HUB_REG"

        # Expand AdvancedDrawer briefly to verify templates + custom lib edit
        hub.advanced_drawer.toggle_btn.click()
        assert hub.advanced_drawer.is_expanded() is True
        hub.sym_lib_edit.setText("KES_HubLib")
        hub.fp_lib_edit.setText("KES_HubPkg")
        hub.sym_name_edit.setText("HUB_REG_GUIDED")
        hub.mdl_name_edit.setText("HUB_REG_3D")
        hub.mdl_preview.rot_z_combo.setCurrentIndex(1)  # 90 deg Z rotation
        hub.mdl_preview.offset_z_spin.setValue(0.5)

        # Step 2 -> Step 3 auto-validate -> Install
        hub.validate_and_continue()
        assert hub.stack.currentIndex() == 2
        assert hub.install_btn.isEnabled() is True

        hub.start_install()
        qtbot.waitUntil(lambda: hub._active_worker is None, timeout=15000)
        assert not modal_errors
        assert not hub.post_install_card.isHidden()

        sym_lib = proj_dir / "KES_Libraries" / "Symbols" / "KES_HubLib.kicad_sym"
        fp_file = proj_dir / "KES_Libraries" / "Footprints" / "KES_HubPkg.pretty" / "HUB_FP.kicad_mod"
        assert sym_lib.is_file()
        assert fp_file.is_file()
        assert any(s.name == "HUB_REG_GUIDED" and s.footprint == "KES_HubPkg:HUB_FP" for s in parse_symbol_library(sym_lib))
        assert any("HUB_REG_3D.step" in m for m in parse_footprint_file(fp_file).models)
        fp_text = fp_file.read_text(encoding="utf-8")
        assert "(xyz 0 0 0.5)" in fp_text
        assert "(xyz 0 0 90)" in fp_text

        # Also test LCSC guided flow into the SAME library nicknames (unified KES_Libraries layout)
        hub.mdl_preview.reset_transform()
        stage_dir = tmp_path / "lcsc_stage"
        stage_dir.mkdir()
        _write_sample_staged_files(stage_dir, with_3d=True)
        assets = scan_staged_assets("C2040", stage_dir, backend_version="1.0.1", raw_logs="ok")
        hub.load_lcsc_assets(assets)
        assert hub.stack.currentIndex() == 1
        assert hub.dup_banner.isHidden() is True
        hub.sym_lib_edit.setText("KES_HubLib")
        hub.fp_lib_edit.setText("KES_HubPkg")
        hub.validate_and_continue()
        assert hub.install_btn.isEnabled() is True, hub.valid_details_lbl.text()
        hub.start_install()
        assert not modal_errors
        assert not hub.post_install_card.isHidden()

        # Reloading C2040 triggers Duplicate Component Guard notice
        hub.load_lcsc_assets(assets)
        assert hub.dup_banner.isHidden() is False
        assert "Already in library" in hub.dup_banner.text()

        # Both ZIP & LCSC symbols coexist inside the exact same .kicad_sym & .pretty!
        combined_syms = {s.name for s in parse_symbol_library(sym_lib)}
        assert {"HUB_REG_GUIDED", "TPS5430DDAR"} <= combined_syms
        assert (proj_dir / "KES_Libraries" / "Footprints" / "KES_HubPkg.pretty" / "SOIC-8_EP.kicad_mod").is_file()

        # Unified History lists both LCSC and ZIP imports
        hub.tabs.setCurrentIndex(1)
        hub.refresh_history()
        sources = [hub.history_table.item(r, 1).text() for r in range(hub.history_table.rowCount())]
        assert "ZIP" in sources and "LCSC" in sources
    finally:
        win.close()
    assert not modal_errors
