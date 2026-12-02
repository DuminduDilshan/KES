"""Phase 1 tests: ZIP integrity, traversal/symlink/ZIP-bomb defense, extraction & file detection."""

from __future__ import annotations

import stat
import zipfile
from pathlib import Path

import pytest

from core.exceptions import ImportSecurityError, KESError
from modules.universal_zip_importer.file_detector import detect_files
from modules.universal_zip_importer.models import FormatKind
from modules.universal_zip_importer.zip_extractor import extract_zip_safely
from modules.universal_zip_importer.zip_validator import validate_zip_archive


def test_valid_nested_zip_extraction_and_duplicate_detection(tmp_path: Path):
    zp = tmp_path / "snapeda_part.zip"
    sym_txt = '(kicad_symbol_lib (version 20231120) (symbol "U1" (property "Reference" "U" (at 0 0 0))))'
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("KiCad/Part.kicad_sym", sym_txt)
        zf.writestr("KiCad/Copy/Part_dup.kicad_sym", sym_txt)
        zf.writestr("KiCad/Pkg.pretty/SOIC8.kicad_mod", '(footprint "SOIC8" (layer "F.Cu"))')
        zf.writestr("3D/model.step", "ISO-10303-21;\nHEADER;ENDSEC;\n")

    rep = validate_zip_archive(zp)
    assert rep.valid is True
    assert rep.entry_count == 4

    ext = extract_zip_safely(zp, rep)
    try:
        files = detect_files(ext)
        assert len(files) == 4
        by_rel = {f.relative_path: f for f in files}
        assert by_rel["KiCad/Pkg.pretty/SOIC8.kicad_mod"].in_pretty_dir == "Pkg.pretty"
        assert by_rel["KiCad/Copy/Part_dup.kicad_sym"].duplicate_of == "KiCad/Part.kicad_sym"
        assert by_rel["3D/model.step"].format_kind == FormatKind.MODEL_STEP
    finally:
        ext.cleanup()


def test_reject_empty_nonzip_and_corrupt_crc(tmp_path: Path):
    empty_z = tmp_path / "empty.zip"
    with zipfile.ZipFile(empty_z, "w"):
        pass
    assert validate_zip_archive(empty_z).valid is False
    with pytest.raises(KESError):
        extract_zip_safely(empty_z)

    fake_z = tmp_path / "not_a_zip.zip"
    fake_z.write_text("plain text not zip", encoding="utf-8")
    assert validate_zip_archive(fake_z).valid is False

    # Corrupt CRC by mutating payload bytes inside a valid ZIP
    bad_crc = tmp_path / "corrupt.zip"
    with zipfile.ZipFile(bad_crc, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("data.txt", "HELLO_WORLD_123456")
    raw = bytearray(bad_crc.read_bytes())
    idx = raw.index(b"HELLO_WORLD_123456")
    raw[idx] ^= 0xFF
    bad_crc.write_bytes(bytes(raw))
    rep = validate_zip_archive(bad_crc)
    assert rep.valid is False
    assert any("CRC" in e or "Corrupt" in e for e in rep.errors)


def test_reject_traversal_symlink_and_zip_bomb(tmp_path: Path):
    # Path traversal
    trav = tmp_path / "traversal.zip"
    with zipfile.ZipFile(trav, "w") as zf:
        zf.writestr("../../evil.txt", "boom")
    rep_t = validate_zip_archive(trav)
    assert rep_t.valid is False
    with pytest.raises(ImportSecurityError):
        extract_zip_safely(trav)

    # Absolute path
    abs_z = tmp_path / "abs.zip"
    with zipfile.ZipFile(abs_z, "w") as zf:
        zf.writestr("/etc/passwd", "x")
    assert validate_zip_archive(abs_z).valid is False

    # Unix symlink entry
    sym_z = tmp_path / "symlink.zip"
    with zipfile.ZipFile(sym_z, "w") as zf:
        zi = zipfile.ZipInfo("link.txt")
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(zi, "/etc/passwd")
    rep_s = validate_zip_archive(sym_z)
    assert rep_s.valid is False
    with pytest.raises(ImportSecurityError):
        extract_zip_safely(sym_z)

    # Streaming uncompressed size limit
    bomb = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.txt", "A" * 200_000)
    with pytest.raises((ImportSecurityError, KESError)):
        extract_zip_safely(bomb, max_uncompressed_bytes=50_000)
