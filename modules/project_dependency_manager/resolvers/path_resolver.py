"""KiCad environment-variable and relative-path resolver (§3.3 & §4)."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from integrations.library_tables import global_kicad_config_dir

VAR_PATTERN = re.compile(r"\$\{([^}]+)\}|\$\(([^)]+)\)")


@dataclass
class PathResolutionContext:
    project_dir: Path
    env_vars: dict[str, str] = field(default_factory=dict)
    legacy_alias_vars: set[str] = field(default_factory=set)
    kicad_share_dir: Path | None = None

    def expand(self, raw: str) -> tuple[Path | None, list[str], bool]:
        """Expand variables in ``raw``.

        Returns ``(resolved_path, unresolved_var_names, used_legacy_alias)``.
        """
        if not raw or not raw.strip():
            return None, [], False
        unresolved: list[str] = []
        used_legacy = False

        def _repl(match: re.Match[str]) -> str:
            nonlocal used_legacy
            var = match.group(1) or match.group(2) or ""
            if var in self.env_vars and self.env_vars[var]:
                if var in self.legacy_alias_vars:
                    used_legacy = True
                return self.env_vars[var]
            unresolved.append(var)
            return match.group(0)

        expanded = VAR_PATTERN.sub(_repl, raw.strip()).replace("\\", "/")
        if unresolved:
            return None, unresolved, used_legacy
        p = Path(expanded)
        if not p.is_absolute():
            p = self.project_dir / p
        try:
            return p.resolve(), [], used_legacy
        except OSError:
            return p, [], used_legacy


def build_path_context(
    project_dir: Path,
    kicad_cli_path: Path | None = None,
    kicad_config_dir: Path | None = None,
    extra_env_vars: dict[str, str] | None = None,
    include_os_env: bool = True,
) -> PathResolutionContext:
    env: dict[str, str] = {}
    legacy_aliases: set[str] = set()
    if include_os_env:
        env.update({k: v for k, v in os.environ.items() if v})

    share_dir: Path | None = None
    if kicad_cli_path is not None:
        cand = Path(kicad_cli_path).resolve().parent.parent / "share" / "kicad"
        if cand.is_dir():
            share_dir = cand

    if share_dir is not None:
        std_map = {
            "SYMBOL_DIR": str(share_dir / "symbols"),
            "FOOTPRINT_DIR": str(share_dir / "footprints"),
            "3DMODEL_DIR": str(share_dir / "3dmodels"),
            "TEMPLATE_DIR": str(share_dir / "template"),
        }
        for suffix, target in std_map.items():
            env.setdefault(f"KICAD10_{suffix}", target)
            for old_ver in ("9", "8", "7", "6"):
                key = f"KICAD{old_ver}_{suffix}"
                if key not in env:
                    env[key] = target
                    legacy_aliases.add(key)
        if "KISYS3DMOD" not in env:
            env["KISYS3DMOD"] = std_map["3DMODEL_DIR"]
            legacy_aliases.add("KISYS3DMOD")
        if "KISYSMOD" not in env:
            env["KISYSMOD"] = std_map["FOOTPRINT_DIR"]
            legacy_aliases.add("KISYSMOD")

    cfg_dir = kicad_config_dir if kicad_config_dir is not None else global_kicad_config_dir()
    common_json = cfg_dir / "kicad_common.json" if cfg_dir else None
    if common_json and common_json.is_file():
        try:
            data = json.loads(common_json.read_text(encoding="utf-8"))
            user_vars = (data.get("environment") or {}).get("vars") or {}
            if isinstance(user_vars, dict):
                for k, v in user_vars.items():
                    if k and v:
                        env[str(k)] = str(v)
                        legacy_aliases.discard(str(k))
        except (OSError, json.JSONDecodeError):
            pass

    if extra_env_vars:
        for k, v in extra_env_vars.items():
            if k and v:
                env[k] = v
                legacy_aliases.discard(k)

    env["KIPRJMOD"] = str(project_dir.resolve())
    return PathResolutionContext(
        project_dir=project_dir.resolve(),
        env_vars=env,
        legacy_alias_vars=legacy_aliases,
        kicad_share_dir=share_dir,
    )


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()
