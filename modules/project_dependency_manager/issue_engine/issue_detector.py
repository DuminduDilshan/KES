"""13-category issue detector (§6) with strict false-positive avoidance."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from modules.project_dependency_manager.analyzers.pcb_analyzer import PCBAnalysis
from modules.project_dependency_manager.analyzers.schematic_analyzer import SchematicAnalysis
from modules.project_dependency_manager.models import (
    AvailableLibrary,
    DependencyIssue,
    DependencyItem,
    DependencyKind,
    DependencyState,
    DiscoveredProject,
    ExportMode,
    IssueCategory,
    IssueSeverity,
)
from modules.project_dependency_manager.resolvers.library_resolver import LibraryIndex


@dataclass
class RawDetectionInputs:
    discovered: DiscoveredProject
    schematic: SchematicAnalysis
    pcb: PCBAnalysis
    dependencies: list[DependencyItem]
    available_libraries: list[AvailableLibrary]
    index: LibraryIndex
    broken_env_vars: dict[str, list[str]]
    export_mode: ExportMode


def _looks_external_absolute(raw: str) -> bool:
    if raw.startswith(("${KIPRJMOD}", "$(KIPRJMOD)")):
        return False
    return bool(re.match(r"^[A-Za-z]:[/\\]|^/", raw))


def detect_raw_issues(inp: RawDetectionInputs) -> list[DependencyIssue]:
    issues: list[DependencyIssue] = []
    disc = inp.discovered

    # 1. Project structure & file integrity + 2. Schematic & hierarchical sheets
    for msg in disc.missing_context:
        cat = (
            IssueCategory.SCHEMATIC_SHEETS
            if "hierarchical sheet" in msg.lower()
            else IssueCategory.PROJECT_STRUCTURE
        )
        issues.append(
            DependencyIssue(
                issue_id="",
                category=cat,
                severity=IssueSeverity.HIGH if "hierarchical" in msg.lower() else IssueSeverity.MEDIUM,
                title="Incomplete project context",
                description=msg,
                affected_file=disc.input_path.name,
                suggested_action="Include the missing file or confirm standalone export mode.",
            )
        )

    for perr in disc.parse_errors:
        issues.append(
            DependencyIssue(
                issue_id="",
                category=IssueCategory.PROJECT_STRUCTURE,
                severity=IssueSeverity.CRITICAL,
                title="Corrupt or unreadable project file",
                description=perr,
                suggested_action="Repair or exclude the damaged file before exporting.",
            )
        )

    # 6. Broken library tables & 10. Duplicate library nicknames
    used_nicks = {
        (
            "sym" if d.kind == DependencyKind.SYMBOL else "fp",
            d.library_nickname,
        )
        for d in inp.dependencies
        if d.used and d.library_nickname and d.kind in (DependencyKind.SYMBOL, DependencyKind.FOOTPRINT)
    }
    used_nick_names = {nick for _kind, nick in used_nicks}
    proj_tables = {
        p.resolve()
        for p in (inp.discovered.symbol_table, inp.discovered.footprint_table)
        if p is not None
    }
    for brk in inp.index.broken_entries:
        is_proj_table = brk.table_path.resolve() in proj_tables
        if not is_proj_table and brk.nickname and brk.nickname not in used_nick_names:
            continue
        issues.append(
            DependencyIssue(
                issue_id="",
                category=IssueCategory.LIBRARY_TABLES,
                severity=IssueSeverity.HIGH,
                title=f"Broken library table entry '{brk.nickname or brk.table_path.name}'",
                description=f"{brk.table_path.name}: {brk.reason}",
                affected_file=brk.table_path.name,
                original_path=brk.raw_uri,
                suggested_action="Locate the missing library directory or remove the stale table entry.",
            )
        )

    for kind, nick, plist in inp.index.duplicate_nicknames:
        if (kind, nick) not in used_nicks:
            continue
        issues.append(
            DependencyIssue(
                issue_id="",
                category=IssueCategory.DUPLICATES,
                severity=IssueSeverity.MEDIUM,
                title=f"Duplicate {kind} library nickname '{nick}'",
                description="Multiple libraries share nickname "
                f"'{nick}': " + "; ".join(str(p) for p in plist),
                expected_resource=nick,
                suggested_action="Confirm which library source takes precedence or rename conflicting tables.",
            )
        )

    # 3, 4, 5, 7, 9: Per-dependency checks
    for dep in inp.dependencies:
        refs = ", ".join(dep.referencing_refs[:6])
        aff_file = dep.referencing_files[0] if dep.referencing_files else ""

        # 7. Unresolved environment variables
        if dep.key in inp.broken_env_vars:
            vars_txt = ", ".join(inp.broken_env_vars[dep.key])
            issues.append(
                DependencyIssue(
                    issue_id="",
                    category=IssueCategory.EXTERNAL_PATHS,
                    severity=IssueSeverity.HIGH,
                    title=f"Unresolved environment variable in '{dep.item_name}'",
                    description=f"Path '{dep.identifier}' uses undefined variable(s): {vars_txt}.",
                    affected_file=aff_file,
                    component_ref=refs,
                    dependency_key=dep.key,
                    original_path=dep.identifier,
                    suggested_action="Define the variable in Settings / KiCad or locate the target file.",
                )
            )

        if dep.kind == DependencyKind.SYMBOL:
            if dep.state == DependencyState.MISSING:
                # Note: Embedded symbols have state == EMBEDDED, never MISSING (avoids false positive!)
                issues.append(
                    DependencyIssue(
                        issue_id="",
                        category=IssueCategory.SYMBOLS,
                        severity=IssueSeverity.CRITICAL,
                        title=f"Symbol '{dep.identifier}' cannot be resolved",
                        description=f"Neither an external .kicad_sym nor an embedded definition was found for {dep.identifier}.",
                        affected_file=aff_file,
                        component_ref=refs,
                        dependency_key=dep.key,
                        expected_resource=dep.identifier,
                        suggested_action="Import or locate the symbol library.",
                    )
                )
            elif dep.state == DependencyState.EMBEDDED and not dep.external_resolved:
                issues.append(
                    DependencyIssue(
                        issue_id="",
                        category=IssueCategory.SYMBOLS,
                        severity=IssueSeverity.LOW,
                        title=f"Symbol '{dep.identifier}' is embedded only",
                        description=(
                            f"External library '{dep.library_nickname}' was not found; KES will reconstruct "
                            f"an editable .kicad_sym from the schematic's embedded definition."
                        ),
                        affected_file=aff_file,
                        component_ref=refs,
                        dependency_key=dep.key,
                        expected_resource=dep.identifier,
                        suggested_action="No action needed (will reconstruct), or locate original .kicad_sym.",
                    )
                )
            elif dep.state in (DependencyState.AMBIGUOUS, DependencyState.UNVERIFIED):
                issues.append(
                    DependencyIssue(
                        issue_id="",
                        category=IssueCategory.SYMBOLS,
                        severity=IssueSeverity.MEDIUM,
                        title=f"Symbol '{dep.identifier}' has unconfirmed candidate(s)",
                        description=f"{len(dep.candidate_paths)} candidate library file(s) found; explicit approval required.",
                        affected_file=aff_file,
                        component_ref=refs,
                        dependency_key=dep.key,
                        expected_resource=dep.identifier,
                        suggested_action="Review and approve the intended symbol library.",
                    )
                )

        elif dep.kind == DependencyKind.FOOTPRINT:
            if dep.state == DependencyState.MISSING:
                sev = IssueSeverity.LOW if dep.dnp_only else IssueSeverity.CRITICAL
                issues.append(
                    DependencyIssue(
                        issue_id="",
                        category=IssueCategory.FOOTPRINTS,
                        severity=sev,
                        title=f"Footprint '{dep.identifier}' cannot be resolved",
                        description=(
                            f"Footprint '{dep.identifier}' is missing"
                            + (" (DNP component only)." if dep.dnp_only else ".")
                        ),
                        affected_file=aff_file,
                        component_ref=refs,
                        dependency_key=dep.key,
                        expected_resource=dep.identifier,
                        suggested_action="Locate or import the exact .pretty/.kicad_mod footprint.",
                    )
                )
            elif dep.state == DependencyState.EMBEDDED and not dep.external_resolved:
                issues.append(
                    DependencyIssue(
                        issue_id="",
                        category=IssueCategory.FOOTPRINTS,
                        severity=IssueSeverity.LOW,
                        title=f"Footprint '{dep.identifier}' is embedded on PCB only",
                        description=(
                            f"Source '{dep.library_nickname}.pretty' was not found; KES will reconstruct "
                            f"an editable .kicad_mod from the PCB footprint."
                        ),
                        affected_file=aff_file,
                        component_ref=refs,
                        dependency_key=dep.key,
                        expected_resource=dep.identifier,
                        suggested_action="No action needed (will reconstruct), or locate original .pretty folder.",
                    )
                )
            elif dep.state in (DependencyState.AMBIGUOUS, DependencyState.UNVERIFIED):
                issues.append(
                    DependencyIssue(
                        issue_id="",
                        category=IssueCategory.FOOTPRINTS,
                        severity=IssueSeverity.HIGH,
                        title=f"Footprint '{dep.identifier}' requires candidate verification",
                        description=(
                            f"{len(dep.candidate_paths)} candidate footprint(s) found; compare pad count/numbers and approve."
                        ),
                        affected_file=aff_file,
                        component_ref=refs,
                        dependency_key=dep.key,
                        expected_resource=dep.identifier,
                        suggested_action="Inspect pad numbering/geometry and approve a replacement.",
                    )
                )

        elif dep.kind == DependencyKind.MODEL_3D:
            if dep.state in (DependencyState.MISSING, DependencyState.UNVERIFIED):
                cand_note = (
                    f" ({len(dep.candidate_paths)} unverified candidate(s) available)"
                    if dep.candidate_paths
                    else ""
                )
                issues.append(
                    DependencyIssue(
                        issue_id="",
                        category=IssueCategory.MODELS_3D,
                        severity=IssueSeverity.HIGH,
                        title=f"3D model '{dep.item_name}' is {dep.state.value.lower()}",
                        description=f"Referenced 3D model '{dep.identifier}' could not be verified{cand_note}.",
                        affected_file=aff_file,
                        component_ref=refs,
                        dependency_key=dep.key,
                        original_path=dep.identifier,
                        expected_resource=dep.item_name,
                        suggested_action="Locate or confirm the exact STEP/VRML 3D model.",
                    )
                )
            elif _looks_external_absolute(dep.identifier):
                issues.append(
                    DependencyIssue(
                        issue_id="",
                        category=IssueCategory.EXTERNAL_PATHS,
                        severity=IssueSeverity.MEDIUM,
                        title=f"External absolute 3D model path on '{dep.item_name}'",
                        description=f"'{dep.identifier}' points outside the project; KES will collect and rewrite to ${{KIPRJMOD}}.",
                        affected_file=aff_file,
                        component_ref=refs,
                        dependency_key=dep.key,
                        original_path=dep.identifier,
                        suggested_action="Export in Complete Portable mode to rewrite path to ${KIPRJMOD}.",
                    )
                )
            if dep.source_type == "legacy_env":
                issues.append(
                    DependencyIssue(
                        issue_id="",
                        category=IssueCategory.KICAD_VERSION,
                        severity=IssueSeverity.LOW,
                        title=f"Legacy KiCad environment variable in '{dep.item_name}'",
                        description=f"'{dep.identifier}' uses a pre-KiCad-10 environment variable; portable export will normalize it to ${{KIPRJMOD}}.",
                        affected_file=aff_file,
                        component_ref=refs,
                        dependency_key=dep.key,
                        original_path=dep.identifier,
                        suggested_action="Allow portable path rewrite during export.",
                    )
                )

        elif dep.kind in (DependencyKind.DATASHEET, DependencyKind.SUPPORT_FILE):
            if dep.state in (DependencyState.MISSING, DependencyState.UNVERIFIED):
                issues.append(
                    DependencyIssue(
                        issue_id="",
                        category=IssueCategory.DATASHEETS,
                        severity=IssueSeverity.MEDIUM,
                        title=f"Referenced document '{dep.item_name}' is missing",
                        description=f"Local file '{dep.identifier}' could not be resolved.",
                        affected_file=aff_file,
                        component_ref=refs,
                        dependency_key=dep.key,
                        original_path=dep.identifier,
                        suggested_action="Locate the PDF/support file or ignore with a reason.",
                    )
                )

    # 8. Symbol-to-footprint associations & 9. Empty datasheet fields (avoiding power/DNP noise)
    unassigned_refs: list[str] = []
    empty_ds_refs: list[str] = []
    for u in inp.schematic.uses:
        if u.reference.startswith("#") or not u.on_board:
            continue
        if not u.footprint and not u.dnp:
            unassigned_refs.append(u.reference)
        if not u.datasheet or u.datasheet == "~":
            empty_ds_refs.append(u.reference)

    if unassigned_refs:
        uniq = sorted(set(unassigned_refs))
        # Spec §6: Intentionally unassigned footprints are NOT automatically Critical errors!
        issues.append(
            DependencyIssue(
                issue_id="",
                category=IssueCategory.SYM_FP_ASSOC,
                severity=IssueSeverity.MEDIUM,
                title=f"{len(uniq)} symbol(s) have no assigned footprint",
                description="Components without Footprint field: " + ", ".join(uniq[:15]),
                component_ref=", ".join(uniq[:8]),
                suggested_action="Assign footprints in KiCad if board placement is intended, or ignore if intentional.",
            )
        )

    if empty_ds_refs:
        uniq_ds = sorted(set(empty_ds_refs))
        issues.append(
            DependencyIssue(
                issue_id="",
                category=IssueCategory.DATASHEETS,
                severity=IssueSeverity.LOW,
                title=f"Datasheet field empty on {len(uniq_ds)} component(s)",
                description="Components without Datasheet link/file: " + ", ".join(uniq_ds[:15]),
                component_ref=", ".join(uniq_ds[:8]),
                suggested_action="Optional: attach datasheet URLs or local PDFs.",
            )
        )

    # 11. Mixed KiCad generator versions across project files
    if len(disc.detected_file_versions) > 1:
        vers = ", ".join(sorted(disc.detected_file_versions))
        issues.append(
            DependencyIssue(
                issue_id="",
                category=IssueCategory.KICAD_VERSION,
                severity=IssueSeverity.LOW,
                title="Files saved by multiple KiCad format/generator versions",
                description=f"Detected file versions across sheets/PCB: {vers}.",
                suggested_action="Verify all files open cleanly in your target KiCad version.",
            )
        )

    # 12. PCB and schematic consistency (when both exist)
    if disc.root_schematic is not None and disc.board_file is not None:
        sch_refs = {
            u.reference: u.footprint
            for u in inp.schematic.uses
            if u.reference and not u.reference.startswith("#") and u.on_board and not u.dnp
        }
        pcb_refs = {
            f.reference: f.footprint_id for f in inp.pcb.footprints if f.reference and not f.dnp
        }
        missing_on_pcb = sorted(set(sch_refs) - set(pcb_refs))
        if missing_on_pcb and pcb_refs:
            issues.append(
                DependencyIssue(
                    issue_id="",
                    category=IssueCategory.PCB_SCH_PARITY,
                    severity=IssueSeverity.MEDIUM,
                    title=f"{len(missing_on_pcb)} schematic symbol(s) not yet placed on PCB",
                    description="References in schematic but absent from PCB: " + ", ".join(missing_on_pcb[:15]),
                    component_ref=", ".join(missing_on_pcb[:8]),
                    suggested_action="Run 'Update PCB from Schematic (F8)' in KiCad when ready.",
                )
            )
        mismatched = [
            f"{r} (sch={sch_refs[r]} vs pcb={pcb_refs[r]})"
            for r in sorted(set(sch_refs) & set(pcb_refs))
            if sch_refs[r] and pcb_refs[r] and sch_refs[r] != pcb_refs[r]
        ]
        if mismatched:
            issues.append(
                DependencyIssue(
                    issue_id="",
                    category=IssueCategory.PCB_SCH_PARITY,
                    severity=IssueSeverity.HIGH,
                    title="Footprint mismatch between schematic and PCB",
                    description="; ".join(mismatched[:10]),
                    suggested_action="Synchronize schematic and PCB in KiCad before release.",
                )
            )

    # 13. Export portability notices (Mode 3 warning + unused available library info)
    if inp.export_mode == ExportMode.PROJECT_FILES_ONLY:
        ext_deps = [
            d.identifier
            for d in inp.dependencies
            if d.resolved_path is not None and d.source_type not in ("project", "embedded")
        ]
        if ext_deps:
            issues.append(
                DependencyIssue(
                    issue_id="",
                    category=IssueCategory.EXPORT_PORTABILITY,
                    severity=IssueSeverity.HIGH,
                    title="Project-Files-Only mode leaves external dependencies unbundled",
                    description=f"{len(ext_deps)} external resource(s) will not be copied in Project Files Only mode.",
                    suggested_action="Switch to Complete Portable Project mode for full standalone editability.",
                )
            )

    for avail in inp.available_libraries:
        if avail.unused_count > 0:
            issues.append(
                DependencyIssue(
                    issue_id="",
                    category=IssueCategory.EXPORT_PORTABILITY,
                    severity=IssueSeverity.LOW,
                    title=f"Available {avail.kind} library '{avail.nickname}' has {avail.unused_count} unused item(s)",
                    description=(
                        f"{len(avail.used_item_names)} used, {avail.unused_count} unused in {avail.path.name}."
                    ),
                    original_path=str(avail.path),
                    suggested_action="Excluded by default in Mode A; select library in Mode B if you want unused items included.",
                )
            )

    return issues
