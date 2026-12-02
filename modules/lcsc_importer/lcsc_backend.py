"""Subprocess wrapper & detector for easyeda2kicad conversion backend (KES v2.1)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from core.exceptions import KESError
from core.logging_config import get_logger
from modules.lcsc_importer.models import BackendInfo, BackendRunResult

log = get_logger("lcsc_backend")

LCSC_ID_RE = re.compile(r"^C[1-9]\d{2,10}$")
VERSION_RE = re.compile(r"easyeda2kicad(?:\.py)?\s+v?([0-9]+\.[0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)
_CREATIONFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def validate_lcsc_id(raw: str) -> str:
    """Normalize and validate an LCSC part ID (e.g. ``C2040``)."""
    cleaned = (raw or "").strip().upper()
    if not cleaned:
        raise KESError("Please enter an LCSC part number (for example: C2040).")
    if not LCSC_ID_RE.match(cleaned):
        raise KESError(
            f"Invalid LCSC part number '{raw}'. Expected 'C' followed by 3 to 11 digits starting with 1-9 (for example: C2040)."
        )
    return cleaned


def _extract_version(text: str) -> str:
    m = VERSION_RE.search(text or "")
    return m.group(1) if m else ""


def _probe_command(cmd: list[str], timeout: float = 10.0) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=_CREATIONFLAGS,
        )
    except (OSError, subprocess.SubprocessError):
        return False, ""
    combined = f"{proc.stdout}\n{proc.stderr}"
    if proc.returncode != 0 and "--lcsc_id" not in combined:
        return False, ""
    return True, _extract_version(combined) or "detected"


def _candidate_commands(configured_path: str | None) -> list[list[str]]:
    cands: list[list[str]] = []
    if configured_path and configured_path.strip():
        cfg = configured_path.strip()
        p = Path(cfg)
        if p.stem.lower().startswith("python"):
            cands.append([cfg, "-m", "easyeda2kicad"])
        else:
            cands.append([cfg])
    cands.append([sys.executable, "-m", "easyeda2kicad"])
    which_exe = shutil.which("easyeda2kicad")
    if which_exe:
        cands.append([which_exe])
    # Deduplicate while preserving order
    seen: set[tuple[str, ...]] = set()
    unique: list[list[str]] = []
    for c in cands:
        key = tuple(c)
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique


def detect_backend(configured_path: str | None = None) -> BackendInfo:
    """Detect ``easyeda2kicad`` executable or Python module and report version."""
    for base_cmd in _candidate_commands(configured_path):
        ok, version = _probe_command([*base_cmd, "--help"])
        if ok:
            return BackendInfo(
                available=True,
                command=base_cmd,
                version=version,
                executable_path=base_cmd[0],
            )
    return BackendInfo(
        available=False,
        command=[],
        version="",
        executable_path="",
        error=(
            "easyeda2kicad backend not found. Install it with 'pip install easyeda2kicad' "
            "or set its executable / Python path in Settings -> LCSC Importer Backend."
        ),
    )


def _friendly_backend_error(lcsc_id: str, returncode: int, stdout: str, stderr: str) -> str:
    combined = f"{stdout}\n{stderr}".lower()
    if any(tok in combined for tok in ("getaddrinfo", "connectionerror", "timed out", "name or service not known", "ssl", "network", "max retries exceeded", "http error 5")):
        return f"Network error while fetching LCSC part {lcsc_id}. Check internet connectivity and retry."
    if any(tok in combined for tok in ("no component found", "component not found", "not found", "http error 404", "invalid lcsc")):
        return f"Component '{lcsc_id}' was not found on LCSC / EasyEDA."
    if any(tok in combined for tok in ("no symbol", "no cad", "not supported", "jsondecodeerror")):
        return f"No usable CAD data was returned by EasyEDA for '{lcsc_id}'."
    tail = (stderr or stdout).strip().splitlines()
    hint = tail[-1] if tail else f"exit code {returncode}"
    return f"easyeda2kicad conversion failed for {lcsc_id}: {hint}"


def run_conversion(
    lcsc_id: str,
    staging_dir: Path,
    backend: BackendInfo,
    include_svg: bool = False,
    timeout: float = 120.0,
) -> BackendRunResult:
    """Run ``easyeda2kicad`` into an isolated temporary ``staging_dir``."""
    norm_id = validate_lcsc_id(lcsc_id)
    if not backend.available or not backend.command:
        return BackendRunResult(
            lcsc_id=norm_id,
            ok=False,
            returncode=-1,
            stdout="",
            stderr="",
            duration_seconds=0.0,
            command=[],
            error_message=backend.error or "easyeda2kicad backend is unavailable.",
        )

    staging_dir.mkdir(parents=True, exist_ok=True)
    out_sym = staging_dir / "staged.kicad_sym"
    cmd = [
        *backend.command,
        "--full",
        "--overwrite",
        "--lcsc_id",
        norm_id,
        "--output",
        str(out_sym),
    ]
    if include_svg:
        cmd.append("--svg")

    start = time.monotonic()
    log.info("Running LCSC backend: %s", " ".join(cmd))
    try:
        env = dict(os.environ)
        env.setdefault("PYTHONIOENCODING", "utf-8")
        proc = subprocess.run(
            cmd,
            cwd=str(staging_dir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=_CREATIONFLAGS,
        )
    except subprocess.TimeoutExpired as exc:
        dur = time.monotonic() - start
        return BackendRunResult(
            lcsc_id=norm_id,
            ok=False,
            returncode=-1,
            stdout=exc.stdout or "" if isinstance(exc.stdout, str) else "",
            stderr=exc.stderr or "" if isinstance(exc.stderr, str) else "",
            duration_seconds=dur,
            command=cmd,
            error_message=f"Timed out after {timeout:.0f}s fetching '{norm_id}' from EasyEDA.",
        )
    except OSError as exc:
        dur = time.monotonic() - start
        return BackendRunResult(
            lcsc_id=norm_id,
            ok=False,
            returncode=-1,
            stdout="",
            stderr=str(exc),
            duration_seconds=dur,
            command=cmd,
            error_message=f"Failed to launch easyeda2kicad: {exc}",
        )

    dur = time.monotonic() - start
    generated = sorted(p for p in staging_dir.rglob("*") if p.is_file())
    if proc.returncode != 0:
        return BackendRunResult(
            lcsc_id=norm_id,
            ok=False,
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            duration_seconds=dur,
            command=cmd,
            generated_files=generated,
            error_message=_friendly_backend_error(norm_id, proc.returncode, proc.stdout, proc.stderr),
        )

    has_cad = any(p.suffix.lower() in (".kicad_sym", ".kicad_mod") for p in generated)
    if not has_cad:
        return BackendRunResult(
            lcsc_id=norm_id,
            ok=False,
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            duration_seconds=dur,
            command=cmd,
            generated_files=generated,
            error_message=f"Conversion completed for '{norm_id}', but no KiCad symbol or footprint files were generated.",
        )

    return BackendRunResult(
        lcsc_id=norm_id,
        ok=True,
        returncode=proc.returncode,
        stdout=proc.stdout,
        stderr=proc.stderr,
        duration_seconds=dur,
        command=cmd,
        generated_files=generated,
    )
