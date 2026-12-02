"""Native HTTP client for fetching EasyEDA / LCSC component CAD data."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import requests

from core.exceptions import KESError

EASYEDA_API_URL = "https://easyeda.com/api/products/{lcsc_id}/components?version=6.4.19.5"
EASYEDA_STEP_URL = "https://modules.easyeda.com/qAxj6KHrDKw4blvCG8QJPs7Y/{uuid}"
EASYEDA_OBJ_URL = "https://modules.easyeda.com/3dmodel/{uuid}"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Encoding": "gzip, deflate",
}

_INVALID_NAME_CHARS = re.compile(r'[<>:"/\\|?*\s]+')


def sanitize_kicad_name(name: str, fallback: str = "LCSC_PART") -> str:
    """Sanitize a symbol/footprint/3D filename for safe KiCad library usage."""
    cleaned = _INVALID_NAME_CHARS.sub("_", (name or "").strip())
    cleaned = cleaned.strip("._")
    return cleaned or fallback


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {}
    return {}


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clean_ref_prefix(raw_prefix: str) -> str:
    prefix = re.sub(r"[^A-Za-z0-9_]", "", (raw_prefix or "").replace("?", "").strip())
    return prefix or "U"


@dataclass
class EasyEDASubpart:
    """Single EasyEDA schematic subpart (for multi-unit symbols)."""

    title: str
    origin_x: float
    origin_y: float
    shapes: list[str] = field(default_factory=list)
    c_para: dict[str, Any] = field(default_factory=dict)


@dataclass
class EasyEDAComponentData:
    """Normalized EasyEDA component payload ready for symbol/footprint conversion."""

    lcsc_id: str
    title: str
    description: str = ""
    manufacturer: str = ""
    mpn: str = ""
    package_name: str = ""
    datasheet_url: str = ""
    ref_prefix: str = "U"
    symbol_origin_x: float = 0.0
    symbol_origin_y: float = 0.0
    symbol_shapes: list[str] = field(default_factory=list)
    subparts: list[EasyEDASubpart] = field(default_factory=list)
    fp_name: str = ""
    fp_origin_x: float = 0.0
    fp_origin_y: float = 0.0
    fp_shapes: list[str] = field(default_factory=list)
    c_para: dict[str, Any] = field(default_factory=dict)


def _parse_subpart(raw: dict[str, Any], default_title: str) -> EasyEDASubpart | None:
    ds = _as_dict(raw.get("dataStr", raw))
    shapes = ds.get("shape")
    if not isinstance(shapes, list):
        return None
    head = _as_dict(ds.get("head"))
    c_para = _as_dict(head.get("c_para"))
    return EasyEDASubpart(
        title=str(c_para.get("name") or raw.get("title") or default_title),
        origin_x=_to_float(head.get("x"), 0.0),
        origin_y=_to_float(head.get("y"), 0.0),
        shapes=[str(s) for s in shapes if isinstance(s, str)],
        c_para=c_para,
    )


def fetch_easyeda_component(lcsc_id: str, timeout: float = 30.0) -> EasyEDAComponentData:
    """Fetch component JSON from EasyEDA public API and normalize CAD structures."""
    cid = (lcsc_id or "").strip().upper()
    url = EASYEDA_API_URL.format(lcsc_id=cid)
    try:
        resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout)
    except requests.Timeout as exc:
        raise KESError(f"Timed out fetching EasyEDA data for {cid} after {timeout:.0f}s.") from exc
    except requests.RequestException as exc:
        raise KESError(f"Network error fetching EasyEDA data for {cid}: {exc}") from exc

    if resp.status_code == 404:
        raise KESError(f"LCSC part '{cid}' was not found in the EasyEDA catalog (HTTP 404).")
    if resp.status_code >= 400:
        raise KESError(f"EasyEDA API returned HTTP {resp.status_code} for '{cid}'.")

    try:
        payload = resp.json()
    except ValueError as exc:
        raise KESError(f"Invalid JSON returned by EasyEDA API for '{cid}'.") from exc

    if not isinstance(payload, dict):
        raise KESError(f"Unexpected EasyEDA API response format for '{cid}'.")

    result = payload.get("result")
    if isinstance(result, list):
        result = result[0] if result else None
    if not isinstance(result, dict):
        raise KESError(
            f"No CAD library entry exists on EasyEDA for LCSC part '{cid}'."
        )

    sym_ds = _as_dict(result.get("dataStr"))
    sym_head = _as_dict(sym_ds.get("head"))
    sym_c_para = _as_dict(sym_head.get("c_para"))
    sym_shapes_raw = sym_ds.get("shape")
    sym_shapes = (
        [str(s) for s in sym_shapes_raw if isinstance(s, str)]
        if isinstance(sym_shapes_raw, list)
        else []
    )

    subparts: list[EasyEDASubpart] = []
    raw_subparts = sym_ds.get("subparts") or result.get("subparts")
    if isinstance(raw_subparts, list):
        for item in raw_subparts:
            if isinstance(item, dict):
                sp = _parse_subpart(item, str(result.get("title") or cid))
                if sp and sp.shapes:
                    subparts.append(sp)

    pkg_detail = _as_dict(result.get("packageDetail"))
    fp_ds = _as_dict(pkg_detail.get("dataStr"))
    fp_head = _as_dict(fp_ds.get("head"))
    fp_c_para = _as_dict(fp_head.get("c_para"))
    fp_shapes_raw = fp_ds.get("shape")
    fp_shapes = (
        [str(s) for s in fp_shapes_raw if isinstance(s, str)]
        if isinstance(fp_shapes_raw, list)
        else []
    )

    if not sym_shapes and not subparts and not fp_shapes:
        raise KESError(
            f"EasyEDA returned component metadata for '{cid}', but it has no symbol or footprint shapes."
        )

    title = str(
        sym_c_para.get("name")
        or result.get("title")
        or sym_c_para.get("Manufacturer Part")
        or cid
    ).strip()

    lcsc_info = _as_dict(result.get("lcsc"))
    datasheet_url = str(
        fp_c_para.get("link")
        or sym_c_para.get("link")
        or lcsc_info.get("url")
        or ""
    ).strip()
    if datasheet_url.startswith("//"):
        datasheet_url = "https:" + datasheet_url

    manufacturer = str(
        sym_c_para.get("Manufacturer")
        or fp_c_para.get("Manufacturer")
        or ""
    ).strip()
    mpn = str(
        sym_c_para.get("Manufacturer Part")
        or fp_c_para.get("Manufacturer Part")
        or title
    ).strip()
    package_name = str(
        fp_c_para.get("package")
        or sym_c_para.get("package")
        or pkg_detail.get("title")
        or ""
    ).strip()
    fp_name = sanitize_kicad_name(package_name or f"{cid}_FP", fallback=f"{cid}_FP")

    ref_prefix = _clean_ref_prefix(
        str(sym_c_para.get("pre") or fp_c_para.get("pre") or "U?")
    )
    description = str(result.get("description") or "").strip()

    merged_c_para = dict(fp_c_para)
    merged_c_para.update(sym_c_para)

    return EasyEDAComponentData(
        lcsc_id=cid,
        title=title,
        description=description,
        manufacturer=manufacturer,
        mpn=mpn,
        package_name=package_name,
        datasheet_url=datasheet_url,
        ref_prefix=ref_prefix,
        symbol_origin_x=_to_float(sym_head.get("x"), 0.0),
        symbol_origin_y=_to_float(sym_head.get("y"), 0.0),
        symbol_shapes=sym_shapes,
        subparts=subparts,
        fp_name=fp_name,
        fp_origin_x=_to_float(fp_head.get("x"), 0.0),
        fp_origin_y=_to_float(fp_head.get("y"), 0.0),
        fp_shapes=fp_shapes,
        c_para=merged_c_para,
    )


def download_3d_step(uuid_3d: str, timeout: float = 60.0) -> bytes | None:
    """Download raw STEP AP214/AP203 payload for an EasyEDA 3D model UUID."""
    uid = (uuid_3d or "").strip()
    if not uid:
        return None
    url = EASYEDA_STEP_URL.format(uuid=uid)
    try:
        resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout)
    except requests.RequestException:
        return None
    if resp.status_code != 200 or not resp.content:
        return None
    if b"ISO-10303-21" not in resp.content[:256]:
        return None
    return resp.content


def download_3d_obj(uuid_3d: str, timeout: float = 60.0) -> str | None:
    """Download EasyEDA OBJ + MTL combined 3D mesh payload for VRML conversion."""
    uid = (uuid_3d or "").strip()
    if not uid:
        return None
    url = EASYEDA_OBJ_URL.format(uuid=uid)
    try:
        resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout)
    except requests.RequestException:
        return None
    if resp.status_code != 200 or not resp.text:
        return None
    text = resp.text
    if text.lstrip().startswith("<") or "v " not in text:
        return None
    return text
