"""Mode-aware issue severity & export-blocking classifier (§6)."""

from __future__ import annotations

from modules.project_dependency_manager.models import (
    DependencyIssue,
    ExportMode,
    IssueCategory,
    IssueSeverity,
)

SEVERITY_RANK = {
    IssueSeverity.CRITICAL: 0,
    IssueSeverity.HIGH: 1,
    IssueSeverity.MEDIUM: 2,
    IssueSeverity.LOW: 3,
    IssueSeverity.RESOLVED: 4,
}


def classify_issues(
    issues: list[DependencyIssue],
    export_mode: ExportMode,
    has_board: bool = True,
) -> list[DependencyIssue]:
    """Adjust severities & blocking flags for ``export_mode`` and assign deterministic ``KES-xxx`` IDs."""
    for issue in issues:
        if issue.status in ("resolved", "ignored"):
            issue.blocks_export = False
            if issue.status == "resolved":
                issue.severity = IssueSeverity.RESOLVED
            continue

        # Mode-dependent adjustments (§6: severity depends on selected export mode)
        if export_mode == ExportMode.PROJECT_FILES_ONLY:
            # In project-files-only mode, external libraries/models are intentionally not collected.
            if issue.category in (
                IssueCategory.SYMBOLS,
                IssueCategory.FOOTPRINTS,
                IssueCategory.MODELS_3D,
                IssueCategory.LIBRARY_TABLES,
            ):
                if issue.severity == IssueSeverity.CRITICAL:
                    issue.severity = IssueSeverity.MEDIUM
                elif issue.severity == IssueSeverity.HIGH:
                    issue.severity = IssueSeverity.LOW
            issue.blocks_export = (
                issue.category == IssueCategory.PROJECT_STRUCTURE
                and issue.severity == IssueSeverity.CRITICAL
            )
            continue

        # Missing 3D models do NOT block a schematic-only project (no PCB file present)
        if issue.category == IssueCategory.MODELS_3D and not has_board:
            if issue.severity in (IssueSeverity.CRITICAL, IssueSeverity.HIGH):
                issue.severity = IssueSeverity.LOW
            issue.blocks_export = False
            continue

        # In Complete Portable / Project+Available / Library Package modes:
        # Critical issues block complete portable export; High 3D/footprint candidate issues block
        # claiming "Fully Portable" unless resolved or partial export is explicitly allowed.
        if issue.severity == IssueSeverity.CRITICAL:
            issue.blocks_export = True
        elif issue.severity == IssueSeverity.HIGH and issue.category in (
            IssueCategory.FOOTPRINTS,
            IssueCategory.MODELS_3D,
            IssueCategory.SCHEMATIC_SHEETS,
            IssueCategory.EXTERNAL_PATHS,
        ):
            issue.blocks_export = True
        else:
            issue.blocks_export = False

    ordered = sorted(issues, key=lambda i: (SEVERITY_RANK.get(i.severity, 9), i.category.value, i.title))
    for idx, issue in enumerate(ordered, start=1):
        if not issue.issue_id:
            issue.issue_id = f"KES-{idx:03d}"
    return ordered
