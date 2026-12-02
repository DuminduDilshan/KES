"""Content-signature and structural CAD format classifier (KES v2.2)."""

from __future__ import annotations

import json
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

from core.exceptions import ParseError
from integrations.sexpr import head, parse_sexpr
from modules.universal_zip_importer.models import FormatKind

EXPECTED_EXT_BY_FORMAT: dict[FormatKind, set[str]] = {
    FormatKind.KICAD_SYM: {".kicad_sym"},
    FormatKind.KICAD_MOD: {".kicad_mod"},
    FormatKind.MODEL_STEP: {".step", ".stp"},
    FormatKind.MODEL_WRL: {".wrl"},
    FormatKind.LEGACY_KICAD_LIB: {".lib"},
    FormatKind.LEGACY_KICAD_MOD: {".mod"},
    FormatKind.KICAD_SCH: {".kicad_sch"},
    FormatKind.KICAD_PCB: {".kicad_pcb"},
    FormatKind.EAGLE_LBR: {".lbr"},
    FormatKind.ALTIUM_LIB: {".schlib", ".pcblib"},
    FormatKind.MODEL_STL: {".stl"},
    FormatKind.DATASHEET_PDF: {".pdf"},
    FormatKind.METADATA_JSON: {".json"},
    FormatKind.METADATA_XML: {".xml"},
    FormatKind.METADATA_TXT: {".txt", ".md", ".csv", ".info"},
}

CAD_STRICT_EXTENSIONS = {".kicad_sym", ".kicad_mod", ".step", ".stp", ".wrl", ".lib", ".lbr", ".pdf"}


def _is_binary_stl(data: bytes) -> bool:
    if len(data) < 84:
        return False
    tri_count = struct.unpack_from("<I", data, 80)[0]
    return 84 + tri_count * 50 == len(data)


def classify_file_format(path: Path) -> tuple[FormatKind, bool, str]:
    """Identify true CAD/document format from magic bytes & file content.

    Returns ``(format_kind, extension_mismatch, detail)``.
    """
    ext = path.suffix.lower()
    if not path.is_file():
        return FormatKind.CORRUPT, False, "File is unreadable or missing"
    size = path.stat().st_size
    if size == 0:
        return FormatKind.CORRUPT, ext in CAD_STRICT_EXTENSIONS, "Empty 0-byte file"

    try:
        raw_head = path.read_bytes()[:8192]
    except OSError as exc:
        return FormatKind.CORRUPT, False, str(exc)

    # 1. Binary magic-byte signatures
    if raw_head.startswith(b"%PDF-"):
        return FormatKind.DATASHEET_PDF, ext != ".pdf", "PDF header detected"

    if raw_head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        mismatch = ext not in (".schlib", ".pcblib")
        return FormatKind.ALTIUM_LIB, mismatch, "OLE2 compound binary (Altium/proprietary CAD library)"

    if ext == ".stl" and _is_binary_stl(path.read_bytes() if size <= 50 * 1024 * 1024 else raw_head):
        return FormatKind.MODEL_STL, False, "Binary STL 3D mesh (geometry only)"

    # 2. Text-based structural signatures
    if b"\x00" in raw_head[:2048]:
        return FormatKind.UNKNOWN, ext in CAD_STRICT_EXTENSIONS, "Unrecognized binary file"

    head_txt = raw_head.decode("utf-8", errors="replace")
    stripped = head_txt.lstrip("\ufeff\r\n\t ")
    low_head = stripped[:1024].lower()

    if "iso-10303-21" in low_head:
        return FormatKind.MODEL_STEP, ext not in (".step", ".stp"), "STEP ISO-10303-21 CAD model"

    if low_head.startswith("#vrml v2.0") or "#vrml" in low_head[:64]:
        return FormatKind.MODEL_WRL, ext != ".wrl", "VRML 2.0 3D model"

    if stripped.startswith("EESchema-LIBRARY"):
        return FormatKind.LEGACY_KICAD_LIB, ext != ".lib", "Legacy KiCad EESchema symbol library"

    if stripped.startswith("PCBNEW-LibModule"):
        return FormatKind.LEGACY_KICAD_MOD, ext != ".mod", "Legacy KiCad footprint module"

    if low_head.startswith("solid ") and ("facet normal" in low_head or ext == ".stl"):
        return FormatKind.MODEL_STL, ext != ".stl", "ASCII STL 3D mesh (geometry only)"

    # S-expression files
    if stripped.startswith("("):
        try:
            full_text = path.read_text(encoding="utf-8", errors="replace")
            tree = parse_sexpr(full_text)
            tag = head(tree)
        except ParseError as exc:
            return FormatKind.CORRUPT, ext in (".kicad_sym", ".kicad_mod", ".kicad_sch", ".kicad_pcb"), f"Invalid KiCad S-expression: {exc}"

        sexpr_map = {
            "kicad_symbol_lib": FormatKind.KICAD_SYM,
            "footprint": FormatKind.KICAD_MOD,
            "module": FormatKind.KICAD_MOD,
            "kicad_sch": FormatKind.KICAD_SCH,
            "kicad_pcb": FormatKind.KICAD_PCB,
        }
        kind = sexpr_map.get(tag, FormatKind.UNKNOWN)
        expected = EXPECTED_EXT_BY_FORMAT.get(kind, set())
        mismatch = bool(expected) and ext not in expected
        return kind, mismatch, f"S-expression root ({tag})"

    # XML / Eagle
    if stripped.startswith("<"):
        if "<eagle" in low_head or "<!doctype eagle" in low_head:
            return FormatKind.EAGLE_LBR, ext != ".lbr", "Autodesk Eagle XML library"
        try:
            full_text = path.read_text(encoding="utf-8", errors="replace")
            ET.fromstring(full_text)
            return FormatKind.METADATA_XML, ext not in (".xml",), "XML document"
        except ET.ParseError:
            if "<html" in low_head or "<!doctype html" in low_head:
                return FormatKind.UNKNOWN, ext in CAD_STRICT_EXTENSIONS, "HTML webpage content"

    # JSON
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            json.loads(path.read_text(encoding="utf-8", errors="replace"))
            return FormatKind.METADATA_JSON, ext != ".json", "JSON metadata"
        except json.JSONDecodeError:
            pass

    # Plain text vs misnamed CAD file
    if ext in CAD_STRICT_EXTENSIONS:
        return FormatKind.CORRUPT, True, f"Content does not match expected '{ext}' CAD format"

    if ext in (".txt", ".md", ".csv", ".info", ".log"):
        return FormatKind.METADATA_TXT, False, "Plain text / metadata"

    return FormatKind.UNKNOWN, False, f"Unrecognized content ({ext or 'no extension'})"
