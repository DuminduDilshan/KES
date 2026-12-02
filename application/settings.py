"""Persistent application settings stored as validated JSON."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from core import paths
from core.logging_config import get_logger

log = get_logger("settings")

MAX_RECENT_PROJECTS = 10


class AppSettings(BaseModel):
    theme: Literal["dark", "light"] = "dark"
    kicad_cli_path: str | None = None
    recent_projects: list[str] = Field(default_factory=list)
    custom_library_dirs: list[str] = Field(default_factory=list)
    extra_env_vars: dict[str, str] = Field(default_factory=dict)
    window_geometry: str | None = None  # base64 Qt geometry
    last_open_dir: str | None = None
    easyeda2kicad_path: str | None = None
    kes_global_library_dir: str | None = None
    show_advanced_by_default: bool = False

    def add_recent_project(self, project_file: str | Path) -> None:
        p = str(Path(project_file))
        items = [x for x in self.recent_projects if Path(x) != Path(p)]
        items.insert(0, p)
        self.recent_projects = items[:MAX_RECENT_PROJECTS]


class SettingsManager:
    def __init__(self, path: Path | None = None):
        self.path = path or paths.settings_path()
        self.settings = self.load()

    def load(self) -> AppSettings:
        if not self.path.exists():
            return AppSettings()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return AppSettings.model_validate(data)
        except (OSError, json.JSONDecodeError, ValidationError) as exc:
            log.warning("Settings file invalid (%s); using defaults", exc)
            try:
                self.path.replace(self.path.with_suffix(".json.bad"))
            except OSError:
                pass
            return AppSettings()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(self.settings.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(self.path)  # atomic on same volume
        log.debug("Settings saved to %s", self.path)
