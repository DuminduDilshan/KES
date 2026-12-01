"""Filesystem locations used by KES.

All locations derive from a single application data directory. By default
this is ``%APPDATA%\\KES`` on Windows (``~/.kes`` elsewhere). It can be
overridden with the ``KES_HOME`` environment variable, which the test suite
uses to isolate runs.
"""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "KES"


def app_data_dir() -> Path:
    override = os.environ.get("KES_HOME")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / APP_NAME
    return Path.home() / ".kes"


def database_path() -> Path:
    return app_data_dir() / "kes.db"


def settings_path() -> Path:
    return app_data_dir() / "settings.json"


def log_dir() -> Path:
    return app_data_dir() / "logs"


def backup_dir() -> Path:
    return app_data_dir() / "backups"


def staging_dir() -> Path:
    """Temporary extraction area for library imports."""
    return app_data_dir() / "staging"


def library_dir() -> Path:
    """Default destination for libraries managed by KES."""
    return app_data_dir() / "libraries"


def resources_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "resources"


def ensure_app_dirs() -> None:
    for path in (app_data_dir(), log_dir(), backup_dir(), staging_dir(), library_dir()):
        path.mkdir(parents=True, exist_ok=True)
