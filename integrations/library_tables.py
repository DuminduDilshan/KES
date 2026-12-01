"""Safe reading and updating of KiCad `sym-lib-table` and `fp-lib-table`.

Rules (spec §8.9):
- Preserve existing entries verbatim (including KiCad 10 `(type "Table")` rows).
- Detect duplicate nicknames and conflicting URIs.
- Always create a backup before modifying an existing table.
- Restore the backup automatically if writing fails.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from core import paths
from core.exceptions import LibraryTableError, ParseError
from core.logging_config import get_logger
from integrations.sexpr import Quoted, find_children, head, parse_sexpr, scalar_attr, serialize_sexpr

log = get_logger("library_tables")

TableKind = Literal["sym", "fp"]
ROOT_TAG = {"sym": "sym_lib_table", "fp": "fp_lib_table"}
FILE_NAME = {"sym": "sym-lib-table", "fp": "fp-lib-table"}


@dataclass
class LibraryEntry:
    name: str
    lib_type: str
    uri: str
    options: str = ""
    descr: str = ""
    raw_node: list | None = None

    def to_node(self) -> list:
        if self.raw_node is not None:
            return self.raw_node
        return [
            "lib",
            ["name", Quoted(self.name)],
            ["type", Quoted(self.lib_type)],
            ["uri", Quoted(self.uri)],
            ["options", Quoted(self.options)],
            ["descr", Quoted(self.descr)],
        ]


def global_kicad_config_dir(version: str = "10.0") -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "kicad" / version
    return Path.home() / ".config" / "kicad" / version


def read_library_table(table_path: Path, kind: TableKind) -> tuple[int, list[LibraryEntry]]:
    if not table_path.exists():
        return 7, []
    try:
        tree = parse_sexpr(table_path.read_text(encoding="utf-8"))
    except (OSError, ParseError) as exc:
        raise LibraryTableError(f"Invalid library table {table_path}: {exc}") from exc
    if head(tree) != ROOT_TAG[kind]:
        raise LibraryTableError(f"Expected {ROOT_TAG[kind]} in {table_path}, got {head(tree)}")
    ver_str = scalar_attr(tree, "version", "7")
    entries: list[LibraryEntry] = []
    for lib in find_children(tree, "lib"):
        entries.append(
            LibraryEntry(
                name=scalar_attr(lib, "name"),
                lib_type=scalar_attr(lib, "type", "KiCad"),
                uri=scalar_attr(lib, "uri"),
                options=scalar_attr(lib, "options"),
                descr=scalar_attr(lib, "descr"),
                raw_node=lib,
            )
        )
    return int(ver_str), entries


def backup_table(table_path: Path) -> Path | None:
    if not table_path.exists():
        return None
    dest_dir = paths.backup_dir() / "library_tables"
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    dest = dest_dir / f"{table_path.name}_{stamp}.bak"
    shutil.copy2(table_path, dest)
    return dest


def register_libraries(
    table_path: Path,
    kind: TableKind,
    new_entries: list[LibraryEntry],
    allow_same_uri: bool = True,
) -> tuple[list[LibraryEntry], Path | None]:
    """Append ``new_entries`` to ``table_path`` safely.

    Returns ``(actually_added, backup_path)``. Raises :class:`LibraryTableError`
    on conflicting nicknames without modifying the file.
    """
    version, existing = read_library_table(table_path, kind)
    by_name = {e.name: e for e in existing}
    to_add: list[LibraryEntry] = []
    for entry in new_entries:
        norm_uri = entry.uri.replace("\\", "/")
        entry = LibraryEntry(entry.name, entry.lib_type, norm_uri, entry.options, entry.descr)
        if entry.name in by_name:
            if allow_same_uri and by_name[entry.name].uri.replace("\\", "/") == norm_uri:
                continue
            raise LibraryTableError(
                f"Library nickname '{entry.name}' already exists in {table_path} "
                f"pointing to {by_name[entry.name].uri}"
            )
        by_name[entry.name] = entry
        to_add.append(entry)

    if not to_add and table_path.exists():
        return [], None

    backup = backup_table(table_path)
    root: list = [ROOT_TAG[kind], ["version", str(version)]]
    for e in [*existing, *to_add]:
        root.append(e.to_node())
    serialized = serialize_sexpr(root) + "\n"

    table_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = table_path.with_suffix(".tmp")
    try:
        tmp.write_text(serialized, encoding="utf-8")
        # Verify our own output parses cleanly before replacing the real file.
        parse_sexpr(serialized)
        tmp.replace(table_path)
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        if backup and backup.exists():
            shutil.copy2(backup, table_path)
        raise LibraryTableError(f"Failed to update {table_path}: {exc}") from exc

    log.info("Registered %d %s libraries in %s", len(to_add), kind, table_path)
    return to_add, backup


def restore_table_backup(backup_path: Path | None, table_path: Path) -> None:
    if backup_path is None:
        table_path.unlink(missing_ok=True)
    elif backup_path.exists():
        shutil.copy2(backup_path, table_path)


def uri_for_project(target: Path, project_dir: Path) -> str:
    """Use ``${KIPRJMOD}/...`` when ``target`` sits inside ``project_dir``."""
    try:
        rel = target.resolve().relative_to(project_dir.resolve())
        return "${KIPRJMOD}/" + rel.as_posix()
    except ValueError:
        return target.resolve().as_posix()
