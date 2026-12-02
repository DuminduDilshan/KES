"""Safe KiCad `kicad_common.json` environment-variable manager for global 3D models."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

from core import paths
from core.exceptions import KESError
from integrations.library_tables import global_kicad_config_dir


def _norm(p: Path | str) -> str:
    return str(Path(p).resolve()).replace("\\", "/")


def ensure_kicad_env_var(
    var_name: str,
    target_dir: Path,
    kicad_config_dir: Path | None = None,
    allow_update_conflict: bool = False,
) -> tuple[bool, Path | None, Path, bool]:
    """Ensure ``var_name`` points to ``target_dir`` in ``kicad_common.json``.

    Returns ``(changed, backup_path, config_file_path, existed_before)``.
    """
    cfg_dir = (kicad_config_dir or global_kicad_config_dir()).resolve()
    cfg_file = cfg_dir / "kicad_common.json"
    existed_before = cfg_file.is_file()

    data: dict = {}
    if existed_before:
        try:
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise KESError(f"Expected JSON object in {cfg_file}")
            data = loaded
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise KESError(f"Cannot parse KiCad config file {cfg_file}: {exc}") from exc

    env_sec = data.setdefault("environment", {})
    if not isinstance(env_sec, dict):
        raise KESError(f"Invalid 'environment' section in {cfg_file}")
    vars_dict = env_sec.setdefault("vars", {})
    if vars_dict is None:
        vars_dict = {}
        env_sec["vars"] = vars_dict
    if not isinstance(vars_dict, dict):
        raise KESError(f"Invalid 'environment.vars' section in {cfg_file}")

    want_val = str(target_dir.resolve())
    cur_val = vars_dict.get(var_name)
    if isinstance(cur_val, str) and cur_val.strip():
        if _norm(cur_val) == _norm(want_val):
            return False, None, cfg_file, existed_before
        if not allow_update_conflict:
            raise KESError(
                f"KiCad environment variable '{var_name}' is already assigned to '{cur_val}', "
                f"which differs from '{want_val}'."
            )

    backup_path: Path | None = None
    if existed_before:
        bdir = paths.backup_dir() / "kicad_config"
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup_path = bdir / f"kicad_common_{stamp}.json.bak"
        shutil.copy2(cfg_file, backup_path)

    vars_dict[var_name] = want_val
    cfg_dir.mkdir(parents=True, exist_ok=True)
    tmp = cfg_file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(cfg_file)
    return True, backup_path, cfg_file, existed_before


def restore_kicad_common(config_file: Path, backup_path: Path | None, existed_before: bool) -> None:
    """Restore ``kicad_common.json`` from ``backup_path`` or remove if newly created."""
    if not existed_before:
        config_file.unlink(missing_ok=True)
    elif backup_path is not None and backup_path.exists():
        shutil.copy2(backup_path, config_file)
