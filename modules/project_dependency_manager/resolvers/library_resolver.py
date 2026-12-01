"""7-tier library index & Mode B available-library scanner (§4 & §5)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select

from core.exceptions import LibraryTableError
from database.database import Database
from database.models import FootprintLibrary, Model3D, SymbolLibrary
from integrations.kicad_library_parser import parse_symbol_library
from integrations.kicad_project import is_excluded_dir_part
from integrations.library_tables import FILE_NAME, global_kicad_config_dir, read_library_table
from modules.project_dependency_manager.models import (
    AvailableLibrary,
    DependencyItem,
    DependencyKind,
    DiscoveredProject,
)
from modules.project_dependency_manager.resolvers.path_resolver import PathResolutionContext


@dataclass
class IndexedLibrary:
    nickname: str
    kind: str  # "sym" | "fp"
    path: Path
    tier: int
    method: str
    source_type: str  # project | global | kicad_std | custom | kes | user
    exists: bool


@dataclass
class BrokenTableEntry:
    table_path: Path
    kind: str
    nickname: str
    raw_uri: str
    reason: str


@dataclass
class LibraryIndex:
    sym_libs: list[IndexedLibrary] = field(default_factory=list)
    fp_libs: list[IndexedLibrary] = field(default_factory=list)
    model_files: list[tuple[int, str, str, Path]] = field(default_factory=list)  # (tier, method, source_type, path)
    doc_files: list[tuple[int, str, str, Path]] = field(default_factory=list)
    broken_entries: list[BrokenTableEntry] = field(default_factory=list)
    duplicate_nicknames: list[tuple[str, str, list[Path]]] = field(default_factory=list)  # (kind, nick, paths)

    def sym_by_nickname(self, nick: str) -> list[IndexedLibrary]:
        return [l for l in self.sym_libs if l.exists and l.nickname == nick]

    def fp_by_nickname(self, nick: str) -> list[IndexedLibrary]:
        return [l for l in self.fp_libs if l.exists and l.nickname == nick]


def _is_under(path: Path, root: Path | None) -> bool:
    if root is None:
        return False
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _expand_table_entries(
    table_path: Path,
    kind: str,
    tier: int,
    method: str,
    default_source_type: str,
    path_ctx: PathResolutionContext,
    index: LibraryIndex,
    visited_tables: set[Path] | None = None,
) -> None:
    visited = visited_tables if visited_tables is not None else set()
    t_res = table_path.resolve()
    if t_res in visited or not table_path.is_file():
        return
    visited.add(t_res)

    try:
        _, entries = read_library_table(table_path, kind)  # type: ignore[arg-type]
    except LibraryTableError as exc:
        index.broken_entries.append(BrokenTableEntry(table_path, kind, "", "", str(exc)))
        return

    for entry in entries:
        resolved, unres_vars, _ = path_ctx.expand(entry.uri)
        if unres_vars or resolved is None:
            index.broken_entries.append(
                BrokenTableEntry(
                    table_path,
                    kind,
                    entry.name,
                    entry.uri,
                    f"Unresolved variable(s): {', '.join(unres_vars)}",
                )
            )
            continue

        if entry.lib_type.lower() == "table":
            _expand_table_entries(
                resolved, kind, tier, method, default_source_type, path_ctx, index, visited
            )
            continue

        exists = resolved.is_file() if kind == "sym" else resolved.is_dir()
        if not exists:
            index.broken_entries.append(
                BrokenTableEntry(table_path, kind, entry.name, entry.uri, f"Target missing: {resolved}")
            )

        stype = (
            "kicad_std"
            if default_source_type == "global" and _is_under(resolved, path_ctx.kicad_share_dir)
            else default_source_type
        )
        rec = IndexedLibrary(
            nickname=entry.name,
            kind=kind,
            path=resolved,
            tier=tier,
            method=method,
            source_type=stype,
            exists=exists,
        )
        (index.sym_libs if kind == "sym" else index.fp_libs).append(rec)


def _scan_directory_into_index(
    directory: Path,
    tier: int,
    method: str,
    source_type: str,
    index: LibraryIndex,
) -> None:
    if not directory.is_dir():
        return
    plain_fp_dirs: set[Path] = set()
    for p in sorted(directory.rglob("*")):
        rel_parts = p.relative_to(directory).parts
        if p.is_dir():
            if any(is_excluded_dir_part(part) for part in rel_parts):
                continue
            if p.suffix.lower() == ".pretty":
                index.fp_libs.append(
                    IndexedLibrary(p.stem, "fp", p.resolve(), tier, method, source_type, True)
                )
        elif p.is_file():
            if any(is_excluded_dir_part(part) for part in rel_parts[:-1]):
                continue
            ext = p.suffix.lower()
            if ext == ".kicad_sym":
                index.sym_libs.append(
                    IndexedLibrary(p.stem, "sym", p.resolve(), tier, method, source_type, True)
                )
            elif ext == ".kicad_mod" and p.parent.suffix.lower() != ".pretty":
                fp_dir = p.parent.resolve()
                if fp_dir not in plain_fp_dirs:
                    plain_fp_dirs.add(fp_dir)
                    index.fp_libs.append(
                        IndexedLibrary(p.parent.name, "fp", fp_dir, tier, method, source_type, True)
                    )
            elif ext in (".step", ".stp", ".wrl"):
                index.model_files.append((tier, method, source_type, p.resolve()))
            elif ext == ".pdf":
                index.doc_files.append((tier, method, source_type, p.resolve()))


def build_library_index(
    discovered: DiscoveredProject,
    path_ctx: PathResolutionContext,
    db: Database | None = None,
    custom_library_dirs: list[Path] | None = None,
    extra_search_dirs: list[Path] | None = None,
    kicad_config_dir: Path | None = None,
    enable_global_kicad: bool = True,
) -> LibraryIndex:
    """Build the 7-tier resolution index (§4)."""
    idx = LibraryIndex()

    # Tier 1: Project directory and subdirectories
    _scan_directory_into_index(discovered.root_dir, 1, "tier_1_project_dir", "project", idx)

    # Tier 2: Project-specific library tables
    if discovered.symbol_table:
        _expand_table_entries(
            discovered.symbol_table, "sym", 2, "tier_2_project_table", "project", path_ctx, idx
        )
    if discovered.footprint_table:
        _expand_table_entries(
            discovered.footprint_table, "fp", 2, "tier_2_project_table", "project", path_ctx, idx
        )

    # Tier 3: Configured KiCad global library tables
    if enable_global_kicad:
        gdir = kicad_config_dir if kicad_config_dir is not None else global_kicad_config_dir()
        if gdir and gdir.is_dir():
            gsym = gdir / FILE_NAME["sym"]
            gfp = gdir / FILE_NAME["fp"]
            if gsym.is_file():
                _expand_table_entries(gsym, "sym", 3, "tier_3_kicad_global", "global", path_ctx, idx)
            if gfp.is_file():
                _expand_table_entries(gfp, "fp", 3, "tier_3_kicad_global", "global", path_ctx, idx)
        # Fallback if global tables haven't been initialized yet by KiCad GUI
        if path_ctx.kicad_share_dir and not any(l.source_type == "kicad_std" for l in idx.sym_libs):
            tpl = path_ctx.kicad_share_dir / "template"
            if (tpl / FILE_NAME["sym"]).is_file():
                _expand_table_entries(
                    tpl / FILE_NAME["sym"], "sym", 3, "tier_3_kicad_global", "global", path_ctx, idx
                )
            if (tpl / FILE_NAME["fp"]).is_file():
                _expand_table_entries(
                    tpl / FILE_NAME["fp"], "fp", 3, "tier_3_kicad_global", "global", path_ctx, idx
                )

    # Tier 4: User-defined custom library directories
    for cdir in custom_library_dirs or []:
        _scan_directory_into_index(Path(cdir), 4, "tier_4_custom_dir", "custom", idx)

    # Tier 5: KES-managed imported libraries
    if db is not None:
        with db.session() as s:
            for sl in s.execute(select(SymbolLibrary)).scalars():
                sp = Path(sl.file_path)
                idx.sym_libs.append(
                    IndexedLibrary(sl.nickname, "sym", sp.resolve() if sp.exists() else sp, 5, "tier_5_kes_db", "kes", sp.is_file())
                )
            for fl in s.execute(select(FootprintLibrary)).scalars():
                fp = Path(fl.dir_path)
                idx.fp_libs.append(
                    IndexedLibrary(fl.nickname, "fp", fp.resolve() if fp.exists() else fp, 5, "tier_5_kes_db", "kes", fp.is_dir())
                )
            for m in s.execute(select(Model3D)).scalars():
                mp = Path(m.file_path)
                if mp.is_file():
                    idx.model_files.append((5, "tier_5_kes_db", "kes", mp.resolve()))

    # Tier 7: Additional user-selected directories for this run (Tier 6 env-var expansion runs directly in resolvers)
    for udir in extra_search_dirs or []:
        _scan_directory_into_index(Path(udir), 7, "tier_7_user_dir", "user", idx)

    # Detect duplicate nicknames pointing to DIFFERENT physical libraries
    for kind, coll in (("sym", idx.sym_libs), ("fp", idx.fp_libs)):
        by_nick: dict[str, list[Path]] = {}
        for lib in coll:
            if not lib.exists:
                continue
            by_nick.setdefault(lib.nickname, [])
            if lib.path not in by_nick[lib.nickname]:
                by_nick[lib.nickname].append(lib.path)
        for nick, paths_list in sorted(by_nick.items()):
            if len(paths_list) > 1:
                idx.duplicate_nicknames.append((kind, nick, paths_list))

    return idx


def scan_available_libraries(
    index: LibraryIndex, dependencies: list[DependencyItem]
) -> list[AvailableLibrary]:
    """Scan custom/project/KES libraries for Mode B without pulling in KiCad's standard install (§5)."""
    used_syms: dict[str, set[str]] = {}
    used_fps: dict[str, set[str]] = {}
    for d in dependencies:
        if d.kind == DependencyKind.SYMBOL and d.used:
            used_syms.setdefault(d.library_nickname, set()).add(d.item_name)
        elif d.kind == DependencyKind.FOOTPRINT and d.used:
            used_fps.setdefault(d.library_nickname, set()).add(d.item_name)

    seen: set[tuple[str, Path]] = set()
    seen_nicks: set[tuple[str, str]] = set()
    available: list[AvailableLibrary] = []

    for lib in sorted(index.sym_libs, key=lambda l: l.tier):
        if not lib.exists or lib.source_type == "kicad_std":
            continue
        key = ("sym", lib.path)
        nkey = ("sym", lib.nickname)
        if key in seen or nkey in seen_nicks:
            continue
        seen.add(key)
        seen_nicks.add(nkey)
        try:
            names = sorted(s.name for s in parse_symbol_library(lib.path))
        except Exception:  # noqa: BLE001
            names = []
        used = sorted(n for n in names if n in used_syms.get(lib.nickname, set()))
        available.append(
            AvailableLibrary(
                nickname=lib.nickname,
                kind="sym",
                path=lib.path,
                source_type=lib.source_type,
                item_names=names,
                used_item_names=used,
            )
        )

    for lib in sorted(index.fp_libs, key=lambda l: l.tier):
        if not lib.exists or lib.source_type == "kicad_std":
            continue
        key = ("fp", lib.path)
        nkey = ("fp", lib.nickname)
        if key in seen or nkey in seen_nicks:
            continue
        seen.add(key)
        seen_nicks.add(nkey)
        names = sorted(p.stem for p in lib.path.glob("*.kicad_mod"))
        used = sorted(n for n in names if n in used_fps.get(lib.nickname, set()))
        available.append(
            AvailableLibrary(
                nickname=lib.nickname,
                kind="fp",
                path=lib.path,
                source_type=lib.source_type,
                item_names=names,
                used_item_names=used,
            )
        )

    return available
