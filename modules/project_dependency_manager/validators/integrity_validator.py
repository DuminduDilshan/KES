"""Checksum, `${KIPRJMOD}` path-resolution & leaked-external-path validator (§14)."""

from __future__ import annotations

import re
from pathlib import Path

from integrations.sexpr import find_children, parse_sexpr, text_of
from modules.project_dependency_manager.analyzers.model_analyzer import is_local_file_reference
from modules.project_dependency_manager.models import (
    CheckState,
    DependencyItem,
    DependencyState,
    ExportMode,
    ValidationCheck,
)
from modules.project_dependency_manager.resolvers.path_resolver import sha256_of

_ABS_WIN_OR_POSIX = re.compile(r"^[A-Za-z]:[/\\]|^/(?:Users|home|mnt|opt|var|etc)/")
_VAR_REF = re.compile(r"\$\{([^}]+)\}|\$\(([^)]+)\)")


def validate_file_integrity(
    export_root: Path, dependencies: list[DependencyItem]
) -> ValidationCheck:
    collected = [d for d in dependencies if d.state == DependencyState.COLLECTED]
    mismatches: list[str] = []
    for dep in collected:
        if not dep.export_rel_path:
            mismatches.append(f"{dep.identifier}: empty export_rel_path")
            continue
        target = export_root / dep.export_rel_path
        if not target.is_file():
            mismatches.append(f"{dep.export_rel_path}: missing on disk")
            continue
        # Note: `.kicad_mod` / `.kicad_sym` may have been rewritten in Step 6 AFTER collection;
        # recalculate if modified, or check non-empty & match when untouched.
        actual_size = target.stat().st_size
        if actual_size == 0:
            mismatches.append(f"{dep.export_rel_path}: 0 bytes")
            continue
        actual_hash = sha256_of(target)
        # Keep dependency record synced with final post-rewrite file hash before manifest write
        if target.suffix.lower() in (".kicad_mod", ".kicad_sym"):
            dep.sha256 = actual_hash
            dep.size_bytes = actual_size
        elif dep.sha256 and actual_hash != dep.sha256:
            mismatches.append(f"{dep.export_rel_path}: SHA-256 mismatch")

    if mismatches:
        return ValidationCheck("Collected file sizes & SHA-256 checksums", CheckState.FAILED, "; ".join(mismatches[:8]))
    return ValidationCheck(
        "Collected file sizes & SHA-256 checksums",
        CheckState.PASSED,
        f"Verified {len(collected)} collected resource(s).",
    )


def _extract_path_strings_from_design_files(export_root: Path) -> list[tuple[str, str]]:
    """Return ``(rel_file, path_string)`` from exported tables, footprints, PCBs & schematics."""
    found: list[tuple[str, str]] = []

    for tbl_name in ("sym-lib-table", "fp-lib-table"):
        tbl = export_root / tbl_name
        if tbl.is_file():
            tree = parse_sexpr(tbl.read_text(encoding="utf-8"))
            for lib in find_children(tree, "lib"):
                for u in find_children(lib, "uri"):
                    if len(u) >= 2 and not isinstance(u[1], list):
                        found.append((tbl_name, text_of(u[1])))

    for pcb in sorted(export_root.glob("*.kicad_pcb")):
        rel = pcb.relative_to(export_root).as_posix()
        tree = parse_sexpr(pcb.read_text(encoding="utf-8"))
        for fp in find_children(tree, "footprint"):
            for m in find_children(fp, "model"):
                if len(m) >= 2 and not isinstance(m[1], list):
                    found.append((rel, text_of(m[1])))

    fp_dir = export_root / "Libraries" / "Footprints"
    if fp_dir.is_dir():
        for mod in sorted(fp_dir.rglob("*.kicad_mod")):
            rel = mod.relative_to(export_root).as_posix()
            tree = parse_sexpr(mod.read_text(encoding="utf-8"))
            for m in find_children(tree, "model"):
                if len(m) >= 2 and not isinstance(m[1], list):
                    found.append((rel, text_of(m[1])))

    for sch in sorted(export_root.rglob("*.kicad_sch")):
        rel = sch.relative_to(export_root).as_posix()
        tree = parse_sexpr(sch.read_text(encoding="utf-8"))
        for sym in find_children(tree, "symbol"):
            for prop in find_children(sym, "property"):
                if len(prop) >= 3 and not isinstance(prop[1], list) and not isinstance(prop[2], list):
                    k, v = text_of(prop[1]), text_of(prop[2]).strip()
                    if k in ("Datasheet", "Sim.Library", "Spice_Lib_File") and is_local_file_reference(v):
                        found.append((rel, v))

    return found


def validate_portable_paths(
    export_root: Path,
    mode: ExportMode,
    bundle_standard_libs: bool = True,
    allowed_uncollected_refs: set[str] | None = None,
) -> list[ValidationCheck]:
    if mode == ExportMode.PROJECT_FILES_ONLY:
        return [
            ValidationCheck(
                "Project-relative ${KIPRJMOD} path resolution",
                CheckState.WARNING,
                "Skipped in Project-Files-Only mode (external paths intentionally not rewritten).",
            ),
            ValidationCheck(
                "Absence of leaked external absolute paths",
                CheckState.WARNING,
                "Project-Files-Only mode may retain original external references.",
            ),
        ]

    refs = _extract_path_strings_from_design_files(export_root)
    allowed = allowed_uncollected_refs or set()
    broken_kiprj: list[str] = []
    leaked_external: list[str] = []
    user_waived: list[str] = []

    for rel_file, raw in refs:
        if raw.startswith("${KIPRJMOD}/"):
            sub = raw[len("${KIPRJMOD}/") :]
            target = (export_root / sub).resolve()
            try:
                target.relative_to(export_root.resolve())
            except ValueError:
                broken_kiprj.append(f"{rel_file}: escapes export dir ({raw})")
                continue
            if not target.exists():
                broken_kiprj.append(f"{rel_file}: missing target ({raw})")
        elif raw in allowed:
            user_waived.append(f"{rel_file}: {raw}")
        elif _ABS_WIN_OR_POSIX.match(raw):
            leaked_external.append(f"{rel_file}: {raw}")
        else:
            vars_used = [m.group(1) or m.group(2) for m in _VAR_REF.finditer(raw)]
            for v in vars_used:
                if v == "KIPRJMOD":
                    continue
                if not bundle_standard_libs and v and v.startswith("KICAD"):
                    continue
                leaked_external.append(f"{rel_file}: external variable ${{{v}}} in {raw}")

    chk_rel = (
        ValidationCheck("Project-relative ${KIPRJMOD} path resolution", CheckState.FAILED, "; ".join(broken_kiprj[:6]))
        if broken_kiprj
        else ValidationCheck(
            "Project-relative ${KIPRJMOD} path resolution",
            CheckState.PASSED,
            f"All {sum(1 for _, r in refs if r.startswith('${KIPRJMOD}/'))} ${{KIPRJMOD}} path(s) resolve inside package.",
        )
    )
    if leaked_external:
        chk_leak = ValidationCheck("Absence of leaked external absolute paths", CheckState.FAILED, "; ".join(leaked_external[:6]))
    elif user_waived:
        chk_leak = ValidationCheck(
            "Absence of leaked external absolute paths",
            CheckState.WARNING,
            f"{len(user_waived)} ignored/unselected reference(s) retained: " + "; ".join(user_waived[:4]),
        )
    else:
        chk_leak = ValidationCheck("Absence of leaked external absolute paths", CheckState.PASSED, "0 external paths found.")
    return [chk_rel, chk_leak]
