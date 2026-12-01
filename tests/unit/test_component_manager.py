"""Unit tests for KES v0.2: S-expr, library parser, tables, importer & search."""

from __future__ import annotations

import stat
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import select

from core.exceptions import ImportSecurityError, LibraryTableError, ParseError
from core.services.component_service import ComponentFilter, ComponentService
from core.services.library_importer import commit_import, safe_extract_zip, scan_source
from database.database import Database
from database.models import ImportHistory
from integrations.kicad_library_parser import parse_footprint_file, parse_symbol_library
from integrations.library_tables import (
    LibraryEntry,
    read_library_table,
    register_libraries,
    uri_for_project,
)
from integrations.sexpr import parse_sexpr, serialize_sexpr

SAMPLE_SYM = """\
(kicad_symbol_lib
\t(version 20231120)
\t(generator "kicad_symbol_editor")
\t(symbol "ESP32-S3-MINI-1"
\t\t(property "Reference" "U" (at 0 0 0))
\t\t(property "Value" "ESP32-S3-MINI-1" (at 0 0 0))
\t\t(property "Footprint" "TestLib:ESP32-S3-MINI-1" (at 0 0 0))
\t\t(property "Datasheet" "https://www.espressif.com/esp32-s3-mini-1.pdf" (at 0 0 0))
\t\t(property "Description" "2.4 GHz Wi-Fi + BLE SoC module" (at 0 0 0))
\t\t(property "ki_keywords" "wifi ble espressif mcu" (at 0 0 0))
\t\t(property "Manufacturer" "Espressif" (at 0 0 0))
\t\t(property "MPN" "ESP32-S3-MINI-1-N8" (at 0 0 0))
\t\t(property "Supplier" "DigiKey" (at 0 0 0))
\t\t(property "Supplier Part Number" "1965-ESP32-S3-MINI-1-N8CT-ND" (at 0 0 0))
\t\t(symbol "ESP32-S3-MINI-1_1_1"
\t\t\t(pin power_in line (at 0 0 0) (length 2.54) (name "GND") (number "1"))
\t\t\t(pin power_in line (at 0 -2.54 0) (length 2.54) (name "3V3") (number "2"))
\t\t\t(pin bidirectional line (at 0 -5.08 0) (length 2.54) (name "IO0") (number "3"))
\t\t)
\t)
\t(symbol "ESP32-S3-MINI-1U"
\t\t(extends "ESP32-S3-MINI-1")
\t\t(property "Value" "ESP32-S3-MINI-1U" (at 0 0 0))
\t\t(property "MPN" "ESP32-S3-MINI-1U-N8" (at 0 0 0))
\t)
)
"""

SAMPLE_MOD = """\
(footprint "ESP32-S3-MINI-1"
\t(version 20240108)
\t(generator "pcbnew")
\t(layer "F.Cu")
\t(descr "Espressif ESP32-S3-MINI-1 module")
\t(tags "wifi ble module")
\t(property "Reference" "REF**" (at 0 0 0) (layer "F.SilkS"))
\t(property "Value" "ESP32-S3-MINI-1" (at 0 0 0) (layer "F.Fab"))
\t(pad "1" smd rect (at -5 0) (size 0.8 0.4) (layers "F.Cu" "F.Paste" "F.Mask"))
\t(pad "2" smd rect (at -5 1) (size 0.8 0.4) (layers "F.Cu" "F.Paste" "F.Mask"))
\t(pad "3" smd rect (at -5 2) (size 0.8 0.4) (layers "F.Cu" "F.Paste" "F.Mask"))
\t(model "${KIPRJMOD}/ESP32-S3-MINI-1.step"
\t\t(offset (xyz 0 0 0))
\t\t(scale (xyz 1 1 1))
\t\t(rotate (xyz 0 0 0))
\t)
)
"""


def _make_bundle_zip(tmp_path: Path, name: str = "esp_bundle.zip") -> Path:
    zpath = tmp_path / name
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("nested/TestLib.kicad_sym", SAMPLE_SYM)
        zf.writestr("nested/TestLib.pretty/ESP32-S3-MINI-1.kicad_mod", SAMPLE_MOD)
        zf.writestr("nested/3d/ESP32-S3-MINI-1.step", "ISO-10303-21;END-ISO-10303-21;")
        zf.writestr("docs/ESP32-S3-MINI-1-N8.pdf", "%PDF-1.4 fake")
    return zpath


# --------------------------------------------------------------- S-expression
def test_sexpr_roundtrip_and_escapes():
    src = '(root "a \\"quoted\\" line\\n2" (child 42))'
    tree = parse_sexpr(src)
    again = parse_sexpr(serialize_sexpr(tree))
    assert again == tree


@pytest.mark.parametrize("bad", ["(unclosed", "(extra))", '("unterminated)'])
def test_sexpr_invalid(bad):
    with pytest.raises(ParseError):
        parse_sexpr(bad)


# ------------------------------------------------------------ library parsers
def test_parse_symbol_and_extends(tmp_path):
    p = tmp_path / "TestLib.kicad_sym"
    p.write_text(SAMPLE_SYM, encoding="utf-8")
    syms = {s.name: s for s in parse_symbol_library(p)}
    base = syms["ESP32-S3-MINI-1"]
    derived = syms["ESP32-S3-MINI-1U"]
    assert base.manufacturer == "Espressif"
    assert base.part_number == "ESP32-S3-MINI-1-N8"
    assert len(base.pins) == 3
    # Derived symbol inherits pins & manufacturer via `(extends ...)`
    assert derived.manufacturer == "Espressif"
    assert derived.part_number == "ESP32-S3-MINI-1U-N8"
    assert len(derived.pins) == 3


def test_parse_footprint(tmp_path):
    p = tmp_path / "ESP32-S3-MINI-1.kicad_mod"
    p.write_text(SAMPLE_MOD, encoding="utf-8")
    fp = parse_footprint_file(p)
    assert fp.name == "ESP32-S3-MINI-1"
    assert fp.pad_numbers == ["1", "2", "3"]
    assert fp.models == ["${KIPRJMOD}/ESP32-S3-MINI-1.step"]


# ------------------------------------------------------------- library tables
def test_library_table_preserves_kicad10_table_entry_and_detects_conflict(tmp_path):
    tbl = tmp_path / "sym-lib-table"
    tbl.write_text(
        '(sym_lib_table\n  (version 7)\n'
        '  (lib (name "KiCad") (type "Table") (uri "C:/KiCad/sym-lib-table") (options "") (descr "Default"))\n)\n',
        encoding="utf-8",
    )
    added, backup = register_libraries(
        tbl, "sym", [LibraryEntry("Custom", "KiCad", "C:/libs/Custom.kicad_sym")]
    )
    assert len(added) == 1 and backup is not None and backup.exists()
    _, entries = read_library_table(tbl, "sym")
    assert [(e.name, e.lib_type) for e in entries] == [("KiCad", "Table"), ("Custom", "KiCad")]

    # Re-registering same URI is a safe no-op
    added2, _ = register_libraries(
        tbl, "sym", [LibraryEntry("Custom", "KiCad", "C:/libs/Custom.kicad_sym")]
    )
    assert added2 == []

    # Different URI with same nickname must fail without corrupting the table
    snapshot = tbl.read_text(encoding="utf-8")
    with pytest.raises(LibraryTableError):
        register_libraries(tbl, "sym", [LibraryEntry("Custom", "KiCad", "C:/other.kicad_sym")])
    assert tbl.read_text(encoding="utf-8") == snapshot


def test_uri_for_project_uses_kiprjmod(tmp_path):
    proj = tmp_path / "proj"
    lib = proj / "libraries" / "x" / "a.kicad_sym"
    lib.parent.mkdir(parents=True)
    lib.write_text("")
    assert uri_for_project(lib, proj) == "${KIPRJMOD}/libraries/x/a.kicad_sym"


# ---------------------------------------------------------------- ZIP safety
@pytest.mark.parametrize("bad_name", ["../escape.txt", "/abs/file.txt", "C:/win.txt", "a/../../b.txt"])
def test_zip_rejects_unsafe_paths(tmp_path, bad_name):
    z = tmp_path / "bad.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(bad_name, "evil")
    with pytest.raises(ImportSecurityError):
        safe_extract_zip(z, tmp_path / "out")


def test_zip_rejects_symlink(tmp_path):
    z = tmp_path / "sym.zip"
    info = zipfile.ZipInfo("link")
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(ImportSecurityError, match="Symbolic link"):
        safe_extract_zip(z, tmp_path / "out")


def test_zip_enforces_limits_and_skips_executables(tmp_path):
    z = tmp_path / "lim.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("run.exe", "MZ")
        zf.writestr("ok.txt", "hello")
    warnings = safe_extract_zip(z, tmp_path / "out")
    assert any("run.exe" in w for w in warnings)
    assert not (tmp_path / "out" / "run.exe").exists()

    with pytest.raises(ImportSecurityError, match="entries"):
        safe_extract_zip(z, tmp_path / "out2", max_files=1)
    with pytest.raises(ImportSecurityError, match="size"):
        safe_extract_zip(z, tmp_path / "out3", max_bytes=2)


# ---------------------------------------------------- full import + rollback
def test_import_workflow_search_and_duplicate_detection(tmp_path):
    db = Database()
    db.migrate()
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    archive = _make_bundle_zip(tmp_path)
    orig_bytes = archive.read_bytes()

    preview = scan_source(archive, db=db)
    assert len(preview.candidates) == 2
    assert preview.duplicates == []

    res = commit_import(preview, db=db, scope="project", project_dir=proj_dir)
    preview.cleanup()
    assert archive.read_bytes() == orig_bytes  # archive never modified
    assert res.imported_components == 2
    assert (proj_dir / "sym-lib-table").exists()
    assert (proj_dir / "fp-lib-table").exists()

    svc = ComponentService(db)
    assert len(svc.search(ComponentFilter(query="ESP32-S3-MINI-1-N8", exact=True))) == 1
    assert len(svc.search(ComponentFilter(query="espressif"))) == 2
    assert len(svc.search(ComponentFilter(query="1965-ESP32-S3-MINI-1-N8CT-ND", exact=True))) == 1
    assert len(svc.search(ComponentFilter(tag="ble"))) == 2

    comp = svc.search(ComponentFilter(query="ESP32-S3-MINI-1-N8", exact=True))[0]
    assert comp.verified_status == "imported"
    new_state, _ = svc.run_structural_checks(comp.id)
    assert new_state == "3d_checked"

    # Scanning the same archive again flags duplicates
    preview2 = scan_source(archive, db=db)
    assert len(preview2.duplicates) >= 2
    preview2.cleanup()
    db.close()


def test_failed_import_rolls_back_tables_and_files(tmp_path):
    db = Database()
    db.migrate()
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    # Pre-populate fp-lib-table with a conflicting nickname so step 5 fails AFTER
    # files were copied and sym-lib-table was already modified.
    sym_tbl = proj_dir / "sym-lib-table"
    fp_tbl = proj_dir / "fp-lib-table"
    sym_tbl.write_text('(sym_lib_table\n  (version 7)\n)\n', encoding="utf-8")
    fp_tbl.write_text(
        '(fp_lib_table\n  (version 7)\n'
        '  (lib (name "TestLib") (type "KiCad") (uri "C:/somewhere/else.pretty") (options "") (descr ""))\n)\n',
        encoding="utf-8",
    )
    sym_before = sym_tbl.read_text(encoding="utf-8")
    fp_before = fp_tbl.read_text(encoding="utf-8")

    archive = _make_bundle_zip(tmp_path)
    preview = scan_source(archive, db=db)
    with pytest.raises(LibraryTableError):
        commit_import(preview, db=db, scope="project", project_dir=proj_dir)
    preview.cleanup()

    # Previous library tables restored and destination cleaned up
    assert sym_tbl.read_text(encoding="utf-8") == sym_before
    assert fp_tbl.read_text(encoding="utf-8") == fp_before
    assert not (proj_dir / "libraries" / "esp_bundle").exists()
    with db.session() as s:
        hist = s.execute(select(ImportHistory)).scalar_one()
        assert hist.status == "rolled_back"
    db.close()
