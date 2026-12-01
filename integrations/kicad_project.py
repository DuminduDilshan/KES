"""Read-only KiCad project handling plus safe backups.

Opening a project with :func:`load_project` never modifies any file.
"""

from __future__ import annotations

import json
import os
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
EXCLUDED_DIRS = {"backups", "-backups", "__pycache__", ".git", ".history"}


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
        return sorted(self.directory.rglob("*.kicad_sch"))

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
            if any(part in EXCLUDED_DIRS or part.endswith("-backups") for part in rel_parts):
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


def open_in_kicad(project: KiCadProject, kicad_gui: Path | None) -> None:
    if kicad_gui and kicad_gui.exists():
        subprocess.Popen([str(kicad_gui), str(project.project_file)])
    elif os.name == "nt":
        os.startfile(project.project_file)  # type: ignore[attr-defined]
    else:
        raise ProjectError("KiCad executable not available")
