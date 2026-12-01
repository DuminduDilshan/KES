"""Locate the KiCad installation and determine its version."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from core.exceptions import KESError, KiCadNotFoundError
from core.logging_config import get_logger
from integrations.kicad_cli import KiCadCLI

log = get_logger("kicad_version")

CLI_NAME = "kicad-cli.exe" if os.name == "nt" else "kicad-cli"
GUI_NAME = "kicad.exe" if os.name == "nt" else "kicad"
SUPPORTED_MAJOR = 10


@dataclass
class KiCadInstallation:
    cli_path: Path
    version: str

    @property
    def bin_dir(self) -> Path:
        return self.cli_path.parent

    @property
    def gui_path(self) -> Path | None:
        p = self.bin_dir / GUI_NAME
        return p if p.exists() else None

    @property
    def major(self) -> int | None:
        m = re.match(r"(\d+)", self.version)
        return int(m.group(1)) if m else None

    @property
    def is_supported(self) -> bool:
        return self.major == SUPPORTED_MAJOR


def _version_key(path: Path) -> tuple:
    # "C:/Program Files/KiCad/10.0/bin/kicad-cli.exe" -> (10, 0)
    parts = re.findall(r"\d+", path.parent.parent.name)
    return tuple(int(p) for p in parts)


def candidate_paths(configured: str | Path | None = None) -> list[Path]:
    """Ordered list of places to look for kicad-cli."""
    found: list[Path] = []
    if configured:
        found.append(Path(configured))
    on_path = shutil.which(CLI_NAME)
    if on_path:
        found.append(Path(on_path))
    roots = []
    for env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA"):
        val = os.environ.get(env)
        if val:
            roots.append(Path(val) / "KiCad")
            roots.append(Path(val) / "Programs" / "KiCad")
    for root in roots:
        if root.is_dir():
            found.extend(sorted(root.glob(f"*/bin/{CLI_NAME}"), key=_version_key, reverse=True))
    # de-duplicate while preserving order
    unique: list[Path] = []
    for p in found:
        if p not in unique:
            unique.append(p)
    return unique


def detect_kicad(configured: str | Path | None = None) -> KiCadInstallation:
    """Return the first working KiCad CLI, preferring the configured path."""
    errors = []
    for path in candidate_paths(configured):
        if not path.is_file():
            errors.append(f"{path}: not found")
            continue
        try:
            version = KiCadCLI(path).version()
        except KESError as exc:
            errors.append(f"{path}: {exc}")
            continue
        inst = KiCadInstallation(path, version)
        log.info("Detected KiCad %s at %s", version, path)
        if not inst.is_supported:
            log.warning("KiCad %s is not the targeted major version %d", version, SUPPORTED_MAJOR)
        return inst
    raise KiCadNotFoundError("KiCad CLI could not be found. " + "; ".join(errors))
