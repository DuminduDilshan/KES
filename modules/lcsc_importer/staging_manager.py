"""Temporary staging workspace lifecycle for safe LCSC component conversion."""

from __future__ import annotations

import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from core import paths
from core.logging_config import get_logger

log = get_logger("lcsc_staging")


@dataclass
class StagingWorkspace:
    lcsc_id: str
    root_dir: Path

    @property
    def raw_dir(self) -> Path:
        d = self.root_dir / "raw"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def prepared_dir(self) -> Path:
        d = self.root_dir / "prepared"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def preview_dir(self) -> Path:
        d = self.root_dir / "previews"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def cleanup(self) -> None:
        if self.root_dir.exists():
            shutil.rmtree(self.root_dir, ignore_errors=True)

    def __enter__(self) -> "StagingWorkspace":
        return self

    def __exit__(self, *_exc) -> None:
        self.cleanup()


def create_staging_workspace(lcsc_id: str) -> StagingWorkspace:
    """Create a fresh isolated staging workspace under KES staging directory."""
    safe_id = "".join(ch for ch in lcsc_id.upper() if ch.isalnum()) or "PART"
    root = paths.staging_dir() / f"lcsc_{safe_id}_{uuid.uuid4().hex[:8]}"
    root.mkdir(parents=True, exist_ok=True)
    return StagingWorkspace(lcsc_id=safe_id, root_dir=root)


def cleanup_stale_workspaces(max_age_hours: float = 24.0) -> int:
    """Remove leftover ``lcsc_*`` staging folders older than ``max_age_hours``."""
    base = paths.staging_dir()
    if not base.is_dir():
        return 0
    cutoff = time.time() - (max_age_hours * 3600.0)
    removed = 0
    for entry in base.glob("lcsc_*"):
        if not entry.is_dir():
            continue
        try:
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        except OSError as exc:
            log.debug("Could not prune staging dir %s: %s", entry, exc)
    return removed
