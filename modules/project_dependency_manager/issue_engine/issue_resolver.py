"""User-approved issue resolution actions with validation & SQLite audit trail (§7)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from core.exceptions import KESError
from database.database import Database
from database.models import DependencyResolutionAudit
from integrations.kicad_library_parser import parse_footprint_file, parse_symbol_library
from modules.project_dependency_manager.issue_engine.issue_classifier import classify_issues
from modules.project_dependency_manager.models import (
    AnalysisBundle,
    DependencyIssue,
    DependencyItem,
    DependencyKind,
    DependencyState,
    IssueSeverity,
    ResolutionRecord,
)
from modules.project_dependency_manager.resolvers.footprint_resolver import (
    FootprintComparison,
    compare_footprint_candidate,
)
from modules.project_dependency_manager.resolvers.path_resolver import sha256_of


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _find_issue_and_dep(
    bundle: AnalysisBundle, issue_id: str
) -> tuple[DependencyIssue, DependencyItem | None]:
    issue = next((i for i in bundle.issues if i.issue_id == issue_id), None)
    if issue is None:
        raise KESError(f"Issue '{issue_id}' not found")
    dep = (
        next((d for d in bundle.dependencies if d.key == issue.dependency_key), None)
        if issue.dependency_key
        else None
    )
    return issue, dep


def _record_audit(
    db: Database | None,
    project_name: str,
    issue: DependencyIssue,
    action: str,
    chosen_path: str,
    reason: str,
) -> None:
    issue.history.append(
        ResolutionRecord(action=action, chosen_path=chosen_path, reason=reason, timestamp=_now_iso())
    )
    if db is not None:
        with db.session() as s:
            s.add(
                DependencyResolutionAudit(
                    project_name=project_name,
                    issue_id=issue.issue_id,
                    dependency_key=issue.dependency_key,
                    action=action,
                    original_path=issue.original_path,
                    chosen_path=chosen_path,
                    reason=reason,
                )
            )


def _validate_target_for_dep(dep: DependencyItem, target: Path, allow_pad_mismatch: bool = False) -> FootprintComparison | None:
    if not target.is_file():
        raise KESError(f"Selected file does not exist: {target}")
    if dep.kind == DependencyKind.SYMBOL:
        if target.suffix.lower() != ".kicad_sym":
            raise KESError("Symbol dependency requires a valid .kicad_sym file")
        names = {s.name for s in parse_symbol_library(target)}
        if dep.item_name not in names:
            raise KESError(f"Symbol '{dep.item_name}' was not found inside {target.name}")
        return None
    if dep.kind == DependencyKind.FOOTPRINT:
        if target.suffix.lower() != ".kicad_mod":
            raise KESError("Footprint dependency requires a valid .kicad_mod file")
        cmp = compare_footprint_candidate(dep, target)
        if not cmp.geometry_compatible and not allow_pad_mismatch:
            raise KESError(
                f"Candidate footprint '{target.name}' pad numbering does not match "
                f"(missing={cmp.missing_pads}, extra={cmp.extra_pads}). Pass explicit override if intended."
            )
        return cmp
    if dep.kind == DependencyKind.MODEL_3D:
        if target.suffix.lower() not in (".step", ".stp", ".wrl"):
            raise KESError("3D model must be a .step, .stp or .wrl file")
        if target.stat().st_size == 0:
            raise KESError("Selected 3D model file is empty")
    return None


def approve_dependency_file(
    bundle: AnalysisBundle,
    issue_id: str,
    chosen_file: str | Path,
    reason: str = "User approved file",
    allow_pad_mismatch: bool = False,
    db: Database | None = None,
) -> FootprintComparison | None:
    """Resolve an issue by validating and approving ``chosen_file`` (locate or candidate selection)."""
    issue, dep = _find_issue_and_dep(bundle, issue_id)
    if dep is None:
        raise KESError(f"Issue '{issue_id}' is not linked to a single file dependency")
    target = Path(chosen_file).resolve()
    cmp = _validate_target_for_dep(dep, target, allow_pad_mismatch=allow_pad_mismatch)

    dep.resolved_path = target
    dep.external_resolved = True
    dep.state = DependencyState.RESOLVED
    dep.verification_status = "user_verified"
    dep.user_approved_replacement = True
    dep.resolution_method = "user_approved"
    dep.source_type = "user"
    dep.size_bytes = target.stat().st_size
    dep.sha256 = sha256_of(target)
    if dep.kind == DependencyKind.FOOTPRINT:
        parsed = parse_footprint_file(target)
        for mref in parsed.models:
            if mref not in dep.model_refs:
                dep.model_refs.append(mref)

    issue.status = "resolved"
    issue.severity = IssueSeverity.RESOLVED
    issue.blocks_export = False
    _record_audit(db, bundle.discovered.project_name, issue, "approve_file", str(target), reason)
    for other in bundle.issues:
        if other is not issue and other.dependency_key == dep.key and other.status == "open":
            other.status = "resolved"
            other.severity = IssueSeverity.RESOLVED
            other.blocks_export = False
            _record_audit(db, bundle.discovered.project_name, other, "approve_file_companion", str(target), reason)
    classify_issues(bundle.issues, bundle.export_mode, has_board=bundle.discovered.board_file is not None)
    return cmp


def ignore_issue_with_reason(
    bundle: AnalysisBundle,
    issue_id: str,
    reason: str,
    db: Database | None = None,
) -> None:
    if not reason or not reason.strip():
        raise KESError("A written engineering reason is required to ignore an issue")
    issue, dep = _find_issue_and_dep(bundle, issue_id)
    issue.status = "ignored"
    issue.blocks_export = False
    _record_audit(db, bundle.discovered.project_name, issue, "ignore", "", reason.strip())
    if dep is not None:
        for other in bundle.issues:
            if other is not issue and other.dependency_key == dep.key and other.status == "open":
                other.status = "ignored"
                other.blocks_export = False
                _record_audit(db, bundle.discovered.project_name, other, "ignore_companion", "", reason.strip())
    classify_issues(bundle.issues, bundle.export_mode, has_board=bundle.discovered.board_file is not None)


def mark_dependency_unused(
    bundle: AnalysisBundle,
    issue_id: str,
    reason: str = "Marked intentionally unused",
    db: Database | None = None,
) -> None:
    issue, dep = _find_issue_and_dep(bundle, issue_id)
    if dep is not None:
        dep.used = False
        dep.export_selected = False
        dep.required_for_mode = False
        dep.state = DependencyState.NOT_REQUIRED
    issue.status = "resolved"
    issue.severity = IssueSeverity.RESOLVED
    issue.blocks_export = False
    _record_audit(db, bundle.discovered.project_name, issue, "mark_unused", "", reason)
    if dep is not None:
        for other in bundle.issues:
            if other is not issue and other.dependency_key == dep.key and other.status == "open":
                other.status = "resolved"
                other.severity = IssueSeverity.RESOLVED
                other.blocks_export = False
                _record_audit(db, bundle.discovered.project_name, other, "mark_unused_companion", "", reason)
    classify_issues(bundle.issues, bundle.export_mode, has_board=bundle.discovered.board_file is not None)
