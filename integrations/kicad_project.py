"""Read-only KiCad project handling plus safe backups.

Opening a project with :func:`load_project` never modifies any file.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from core import paths
from core.exceptions import BackupError, ProjectError
from core.logging_config import get_logger

log = get_logger("kicad_project")

PROJECT_EXT = ".kicad_pro"
# Files that belong to a project and are included in backups.
PROJECT_FILE_PATTERNS = (
    "*.kicad_pro", "*.kicad_sch", "*.kicad_pcb", "*.kicad_prl", "*.kicad_dru",
    "*.kicad_sym", "*.kicad_mod", "*.kicad_wks", "sym-lib-table", "fp-lib-table",
    "*.step", "*.stp", "*.wrl", "*.kicad_jobset",
)
EXCLUDED_DIRS = {"backups", "-backups", "__pycache__", ".git", ".history", ".venv", ".pytest_cache"}


def is_excluded_dir_part(part: str) -> bool:
    low = part.lower()
    return (
        part in EXCLUDED_DIRS
        or part.startswith(".")
        or low.endswith(("-backups", "_backups"))
        or low.startswith(("_restore_backup", "backup_"))
    )


@dataclass
class ValidationIssue:
    severity: str  # "error" | "warning" | "info"
    message: str


@dataclass
class KiCadProject:
    project_file: Path
    data: dict
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.project_file.stem

    @property
    def directory(self) -> Path:
        return self.project_file.parent

    @property
    def root_schematic(self) -> Path:
        return self.directory / f"{self.name}.kicad_sch"

    @property
    def board_file(self) -> Path:
        return self.directory / f"{self.name}.kicad_pcb"

    @property
    def symbol_table(self) -> Path:
        return self.directory / "sym-lib-table"

    @property
    def footprint_table(self) -> Path:
        return self.directory / "fp-lib-table"

    def schematic_files(self) -> list[Path]:
        if self.root_schematic.is_file():
            from integrations.sexpr import find_children, parse_sexpr, text_of

            visited: set[Path] = set()
            ordered: list[Path] = []

            def _walk(sch: Path) -> None:
                res = sch.resolve()
                if res in visited or not sch.is_file():
                    return
                visited.add(res)
                ordered.append(sch)
                try:
                    tree = parse_sexpr(sch.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    return
                for sh in find_children(tree, "sheet"):
                    for prop in find_children(sh, "property"):
                        if len(prop) >= 3 and not isinstance(prop[1], list) and text_of(prop[1]) == "Sheetfile":
                            sub_rel = text_of(prop[2]).strip()
                            if sub_rel:
                                _walk(sch.parent / sub_rel)

            _walk(self.root_schematic)
            return ordered

        return [
            p
            for p in sorted(self.directory.rglob("*.kicad_sch"))
            if not any(is_excluded_dir_part(pt) for pt in p.relative_to(self.directory).parts[:-1])
        ]

    def related_files(self) -> list[Path]:
        return collect_project_files(self.directory)

    @property
    def is_valid(self) -> bool:
        return not any(i.severity == "error" for i in self.issues)


def collect_project_files(directory: Path) -> list[Path]:
    files: set[Path] = set()
    for pattern in PROJECT_FILE_PATTERNS:
        for p in directory.rglob(pattern):
            rel_parts = p.relative_to(directory).parts[:-1]
            if any(is_excluded_dir_part(part) for part in rel_parts):
                continue
            if p.is_file():
                files.add(p)
    return sorted(files)


def validate_project(project: KiCadProject) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if not project.root_schematic.exists():
        issues.append(ValidationIssue("warning", f"Root schematic missing: {project.root_schematic.name}"))
    if not project.board_file.exists():
        issues.append(ValidationIssue("warning", f"PCB file missing: {project.board_file.name}"))
    if not project.symbol_table.exists():
        issues.append(ValidationIssue("info", "No project-specific symbol library table"))
    if not project.footprint_table.exists():
        issues.append(ValidationIssue("info", "No project-specific footprint library table"))
    meta = project.data.get("meta", {})
    if "version" not in meta:
        issues.append(ValidationIssue("warning", "Project file has no meta.version field"))
    return issues


def load_project(project_file: str | Path) -> KiCadProject:
    """Load and validate a project without modifying anything."""
    path = Path(project_file)
    if path.is_dir():
        candidates = list(path.glob(f"*{PROJECT_EXT}"))
        if len(candidates) != 1:
            raise ProjectError(f"Expected exactly one {PROJECT_EXT} in {path}, found {len(candidates)}")
        path = candidates[0]
    if path.suffix != PROJECT_EXT:
        raise ProjectError(f"Not a KiCad project file: {path}")
    if not path.is_file():
        raise ProjectError(f"Project file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectError(f"Cannot read project file {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ProjectError(f"Project file is not a JSON object: {path}")
    project = KiCadProject(path.resolve(), data)
    project.issues = validate_project(project)
    log.info("Loaded project %s (%d issues)", project.name, len(project.issues))
    return project


def backup_project(project: KiCadProject, label: str = "manual", dest_dir: Path | None = None) -> Path:
    """Create a timestamped ZIP containing all project files."""
    dest_dir = dest_dir or paths.backup_dir() / "projects" / project.name
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    dest = dest_dir / f"{project.name}_{label}_{stamp}.zip"
    files = project.related_files()
    if not files:
        raise BackupError(f"No project files found in {project.directory}")
    try:
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for f in files:
                zf.write(f, f.relative_to(project.directory).as_posix())
        with zipfile.ZipFile(dest) as zf:
            bad = zf.testzip()
            if bad:
                raise BackupError(f"Backup verification failed at {bad}")
    except (OSError, zipfile.BadZipFile) as exc:
        dest.unlink(missing_ok=True)
        raise BackupError(f"Backup failed: {exc}") from exc
    log.info("Backed up %d files to %s", len(files), dest)
    return dest


def restore_backup(backup_zip: Path, target_dir: Path) -> list[Path]:
    """Extract a backup into ``target_dir`` (which must be empty or new)."""
    target_dir.mkdir(parents=True, exist_ok=True)
    if any(target_dir.iterdir()):
        raise ProjectError(f"Restore target is not empty: {target_dir}")
    restored = []
    root = target_dir.resolve()
    with zipfile.ZipFile(backup_zip) as zf:
        for info in zf.infolist():
            out = (target_dir / info.filename).resolve()
            if root not in out.parents:
                raise ProjectError(f"Unsafe path in backup: {info.filename}")
            zf.extract(info, target_dir)
            restored.append(out)
    return restored


def create_new_project(target_dir: str | Path, project_name: str) -> KiCadProject:
    """Create a minimal, valid KiCad project in ``target_dir`` without overwriting existing files."""
    import re
    import uuid

    clean = re.sub(r"[^A-Za-z0-9_-]+", "_", project_name.strip()).strip("_")
    if not clean:
        raise ProjectError("Project name must contain letters or digits")
    proj_dir = Path(target_dir) / clean
    if proj_dir.exists() and any(proj_dir.iterdir()):
        raise ProjectError(f"Project folder already exists and is non-empty: {proj_dir}")
    proj_dir.mkdir(parents=True, exist_ok=True)

    root_uuid = str(uuid.uuid4())
    pro_data = {
        "board": {"design_settings": {}},
        "meta": {"filename": f"{clean}.kicad_pro", "version": 3},
        "net_settings": {
            "classes": [{"name": "Default", "clearance": 0.2, "track_width": 0.25}],
            "meta": {"version": 4},
        },
        "schematic": {},
        "sheets": [[root_uuid, "Root"]],
        "text_variables": {},
    }
    pro_file = proj_dir / f"{clean}.kicad_pro"
    pro_file.write_text(json.dumps(pro_data, indent=2) + "\n", encoding="utf-8")

    (proj_dir / f"{clean}.kicad_sch").write_text(
        f'(kicad_sch\n\t(version 20231120)\n\t(generator "eeschema")\n\t(generator_version "10.0")\n'
        f'\t(uuid "{root_uuid}")\n\t(paper "A4")\n\t(lib_symbols)\n'
        f'\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")\n\t\t)\n\t)\n)\n',
        encoding="utf-8",
    )
    (proj_dir / f"{clean}.kicad_pcb").write_text(
        '(kicad_pcb\n\t(version 20240108)\n\t(generator "pcbnew")\n\t(generator_version "10.0")\n'
        '\t(general\n\t\t(thickness 1.6)\n\t\t(legacy_teardrops no)\n\t)\n\t(paper "A4")\n'
        '\t(layers\n\t\t(0 "F.Cu" signal)\n\t\t(31 "B.Cu" signal)\n'
        '\t\t(36 "B.SilkS" user "B.Silkscreen")\n\t\t(37 "F.SilkS" user "B.Silkscreen")\n'
        '\t\t(38 "B.Mask" user)\n\t\t(39 "F.Mask" user)\n\t\t(44 "Edge.Cuts" user)\n'
        '\t\t(46 "B.CrtYd" user "B.Courtyard")\n\t\t(47 "F.CrtYd" user "F.Courtyard")\n'
        '\t\t(48 "B.Fab" user)\n\t\t(49 "F.Fab" user)\n\t)\n'
        '\t(setup\n\t\t(pad_to_mask_clearance 0)\n\t)\n\t(net 0 "")\n)\n',
        encoding="utf-8",
    )
    return load_project(pro_file)


def open_in_kicad(project: KiCadProject, kicad_gui: Path | None) -> None:
    if kicad_gui and kicad_gui.exists():
        subprocess.Popen([str(kicad_gui), str(project.project_file)])
    elif os.name == "nt":
        os.startfile(project.project_file)  # type: ignore[attr-defined]
    else:
        raise ProjectError("KiCad executable not available")


def launch_in_kicad(project_file: Path, kicad_cli_path: Path | None = None) -> list[str]:
    """Launch ``project_file`` in the KiCad desktop application without blocking."""
    pf = Path(project_file)
    if not pf.is_file():
        raise ProjectError(f"KiCad project file not found: {pf}")

    gui_exe: Path | None = None
    if kicad_cli_path is not None:
        cli_p = Path(kicad_cli_path)
        for cand_name in ("kicad.exe", "kicad"):
            cand = cli_p.parent / cand_name
            if cand.is_file():
                gui_exe = cand
                break
    if gui_exe is None:
        found = shutil.which("kicad.exe") or shutil.which("kicad")
        if found:
            gui_exe = Path(found)

    if gui_exe is not None:
        cmd = [str(gui_exe), str(pf)]
        subprocess.Popen(cmd)
        return cmd
    if os.name == "nt":
        os.startfile(pf)  # type: ignore[attr-defined]
        return [str(pf)]
    raise ProjectError("KiCad executable not found beside kicad-cli or on PATH.")
