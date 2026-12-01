"""Footprint dependency resolver & pad-geometry comparator (§3.2 & §4)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from core.exceptions import ParseError
from integrations.kicad_library_parser import parse_footprint_file
from modules.project_dependency_manager.models import (
    DependencyItem,
    DependencyKind,
    DependencyState,
)
from modules.project_dependency_manager.resolvers.library_resolver import IndexedLibrary, LibraryIndex


@dataclass
class FootprintComparison:
    candidate_path: Path
    exact_name_match: bool
    pad_count_match: bool
    pad_numbers_match: bool
    candidate_pad_count: int
    missing_pads: list[str]
    extra_pads: list[str]

    @property
    def geometry_compatible(self) -> bool:
        return self.pad_count_match and self.pad_numbers_match


def compare_footprint_candidate(dep: DependencyItem, candidate_mod: Path) -> FootprintComparison:
    parsed = parse_footprint_file(candidate_mod)
    exp = set(dep.pad_numbers)
    got = set(parsed.pad_numbers)
    if not dep.pad_numbers:
        return FootprintComparison(
            candidate_path=candidate_mod,
            exact_name_match=(parsed.name == dep.item_name),
            pad_count_match=True,
            pad_numbers_match=True,
            candidate_pad_count=len(parsed.pad_numbers),
            missing_pads=[],
            extra_pads=[],
        )
    return FootprintComparison(
        candidate_path=candidate_mod,
        exact_name_match=(parsed.name == dep.item_name),
        pad_count_match=(len(parsed.pad_numbers) == dep.pad_count),
        pad_numbers_match=(exp == got),
        candidate_pad_count=len(parsed.pad_numbers),
        missing_pads=sorted(exp - got),
        extra_pads=sorted(got - exp),
    )


def resolve_footprints(dependencies: list[DependencyItem], index: LibraryIndex) -> None:
    for dep in dependencies:
        if dep.kind != DependencyKind.FOOTPRINT:
            continue

        matches: list[tuple[IndexedLibrary, Path]] = []
        if dep.library_nickname:
            for lib in sorted(index.fp_by_nickname(dep.library_nickname), key=lambda l: l.tier):
                mod_file = lib.path / f"{dep.item_name}.kicad_mod"
                if mod_file.is_file():
                    try:
                        parse_footprint_file(mod_file)
                    except ParseError:
                        continue
                    matches.append((lib, mod_file.resolve()))

        unique: list[tuple[IndexedLibrary, Path]] = []
        seen: set[Path] = set()
        for lib, mf in matches:
            if mf not in seen:
                seen.add(mf)
                unique.append((lib, mf))

        if unique:
            best_tier = unique[0][0].tier
            same_tier = [(l, mf) for l, mf in unique if l.tier == best_tier]
            if len(same_tier) > 1:
                dep.candidate_paths = [mf for _, mf in unique]
                dep.external_resolved = False
                dep.state = DependencyState.EMBEDDED if dep.is_embedded else DependencyState.AMBIGUOUS
                continue

            lib, mf = same_tier[0]
            dep.resolved_path = mf
            dep.external_resolved = True
            dep.resolution_method = lib.method
            dep.source_type = lib.source_type
            dep.verification_status = "verified"
            dep.state = DependencyState.RESOLVED
            dep.candidate_paths = [m for _, m in unique[1:]]
            # Populate pad details & 3D model refs from external footprint if not already on board
            parsed = parse_footprint_file(mf)
            if not dep.pad_numbers:
                dep.pad_numbers = parsed.pad_numbers
                dep.pad_count = len(parsed.pad_numbers)
            for mref in parsed.models:
                if mref and mref not in dep.model_refs:
                    dep.model_refs.append(mref)
            continue

        # Never match footprints by similar names automatically (§3.2): record exact-filename
        # hits in other non-standard libraries ONLY as unverified candidates requiring approval!
        candidates: list[Path] = []
        for lib in sorted(index.fp_libs, key=lambda l: l.tier):
            if not lib.exists or lib.source_type == "kicad_std":
                continue
            cand = lib.path / f"{dep.item_name}.kicad_mod"
            if cand.is_file() and cand.resolve() not in candidates:
                candidates.append(cand.resolve())

        dep.candidate_paths = candidates
        dep.external_resolved = False
        if dep.is_embedded:
            dep.state = DependencyState.EMBEDDED
            dep.source_type = "embedded"
            dep.resolution_method = "embedded_in_pcb"
        elif candidates:
            dep.state = DependencyState.UNVERIFIED
        else:
            dep.state = DependencyState.MISSING
