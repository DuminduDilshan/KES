"""Symbol dependency resolver (§3.1 & §4)."""

from __future__ import annotations

from pathlib import Path

from core.exceptions import ParseError
from integrations.kicad_library_parser import parse_symbol_library
from modules.project_dependency_manager.models import (
    DependencyItem,
    DependencyKind,
    DependencyState,
)
from modules.project_dependency_manager.resolvers.library_resolver import IndexedLibrary, LibraryIndex


class _SymCache:
    def __init__(self) -> None:
        self._cache: dict[Path, set[str]] = {}

    def contains(self, lib_path: Path, symbol_name: str) -> bool:
        if lib_path not in self._cache:
            try:
                self._cache[lib_path] = {s.name for s in parse_symbol_library(lib_path)}
            except ParseError:
                self._cache[lib_path] = set()
        return symbol_name in self._cache[lib_path]


def resolve_symbols(dependencies: list[DependencyItem], index: LibraryIndex) -> None:
    cache = _SymCache()
    for dep in dependencies:
        if dep.kind != DependencyKind.SYMBOL:
            continue

        # Search matching nickname libraries first in strict tier order
        nick_matches: list[IndexedLibrary] = []
        if dep.library_nickname:
            for lib in sorted(index.sym_by_nickname(dep.library_nickname), key=lambda l: l.tier):
                if cache.contains(lib.path, dep.item_name):
                    nick_matches.append(lib)

        unique_paths: list[IndexedLibrary] = []
        seen_paths: set[Path] = set()
        for m in nick_matches:
            if m.path not in seen_paths:
                seen_paths.add(m.path)
                unique_paths.append(m)

        if unique_paths:
            best_tier = unique_paths[0].tier
            same_tier = [m for m in unique_paths if m.tier == best_tier]
            if len(same_tier) > 1:
                dep.candidate_paths = [m.path for m in unique_paths]
                dep.external_resolved = False
                dep.state = DependencyState.EMBEDDED if dep.is_embedded else DependencyState.AMBIGUOUS
                dep.resolution_method = same_tier[0].method
                dep.source_type = same_tier[0].source_type
                continue

            chosen = same_tier[0]
            dep.resolved_path = chosen.path
            dep.external_resolved = True
            dep.resolution_method = chosen.method
            dep.source_type = chosen.source_type
            dep.verification_status = "verified"
            dep.state = DependencyState.RESOLVED
            dep.candidate_paths = [m.path for m in unique_paths[1:]]
            continue

        # Fallback scan for candidate libraries containing the same symbol name under a DIFFERENT nickname
        alt_candidates: list[Path] = []
        for lib in sorted(index.sym_libs, key=lambda l: l.tier):
            if not lib.exists or lib.source_type == "kicad_std":
                continue
            if cache.contains(lib.path, dep.item_name) and lib.path not in alt_candidates:
                alt_candidates.append(lib.path)

        dep.candidate_paths = alt_candidates
        dep.external_resolved = False
        if dep.is_embedded:
            # Spec §3.1: Do not report an embedded symbol as missing merely because its external library cannot be found!
            dep.state = DependencyState.EMBEDDED
            dep.source_type = "embedded"
            dep.resolution_method = "embedded_in_schematic"
        elif alt_candidates:
            dep.state = DependencyState.UNVERIFIED
        else:
            dep.state = DependencyState.MISSING
