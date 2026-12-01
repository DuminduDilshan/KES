"""JSON manifest (`export_manifest.json`) & full `dependency_report.json` writers (§9)."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from modules.project_dependency_manager.models import (
    AnalysisBundle,
    CheckState,
    ExportConfig,
    IssueSeverity,
    PlannedPathRewrite,
    PortabilityStatus,
    ValidationCheck,
)


def build_manifest_dict(
    bundle: AnalysisBundle,
    config: ExportConfig,
    status: PortabilityStatus,
    checks: list[ValidationCheck],
) -> dict[str, Any]:
    open_issues = [i for i in bundle.issues if i.status == "open"]
    counts = {
        "critical": sum(1 for i in open_issues if i.severity == IssueSeverity.CRITICAL),
        "high": sum(1 for i in open_issues if i.severity == IssueSeverity.HIGH),
        "medium": sum(1 for i in open_issues if i.severity == IssueSeverity.MEDIUM),
        "low": sum(1 for i in open_issues if i.severity == IssueSeverity.LOW),
        "unresolved": len(open_issues),
    }

    deps_payload = []
    for d in bundle.dependencies:
        deps_payload.append(
            {
                "type": d.kind.value,
                "identifier": d.identifier,
                "library_nickname": d.library_nickname,
                "item_name": d.item_name,
                "source_path": str(d.resolved_path) if d.resolved_path else "",
                "export_path": d.export_rel_path,
                "referencing_components": d.referencing_refs,
                "referencing_files": d.referencing_files,
                "source_type": d.source_type,
                "used": d.used,
                "is_embedded": d.is_embedded,
                "status": d.state.value.lower(),
                "verification_status": d.verification_status,
                "file_size": d.size_bytes,
                "sha256": d.sha256,
            }
        )

    passed_overall = (
        status in (PortabilityStatus.PORTABLE, PortabilityStatus.PORTABLE_WITH_WARNINGS)
        and not any(c.state == CheckState.FAILED for c in checks)
        and not any(c.state == CheckState.NOT_TESTED for c in checks[:4])
    )

    return {
        "manifest_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "project": {
            "name": bundle.discovered.project_name,
            "kicad_version": bundle.kicad_version or "not_detected",
            "export_mode": config.mode.value,
            "portability_status": status.value,
        },
        "dependencies": deps_payload,
        "issues": counts,
        "validation": {
            "passed": passed_overall and status == PortabilityStatus.PORTABLE,
            "portability_status": status.value,
            "checks": [
                {"name": c.name, "state": c.state.value, "details": c.details} for c in checks
            ],
        },
    }


def write_json_reports(
    reports_dir: Path,
    bundle: AnalysisBundle,
    config: ExportConfig,
    status: PortabilityStatus,
    checks: list[ValidationCheck],
    rewrites: list[PlannedPathRewrite],
    write_detail_report: bool = True,
) -> tuple[Path, Path | None, dict[str, Any]]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    manifest = build_manifest_dict(bundle, config, status, checks)
    manifest_path = reports_dir / "export_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    detail_path: Path | None = None
    if write_detail_report:
        detail = {
            **manifest,
            "inventory": [
                {
                    "relative_path": it.relative_path,
                    "type": it.file_type,
                    "size_bytes": it.size_bytes,
                    "role": it.role.value,
                    "belongs_to_project": it.belongs_to_project,
                    "included_in_export": it.include_in_export,
                    "parse_status": it.parse_status,
                }
                for it in bundle.discovered.inventory
            ],
            "available_libraries": [
                {
                    "nickname": a.nickname,
                    "kind": a.kind,
                    "path": str(a.path),
                    "total_items": len(a.item_names),
                    "used_items": len(a.used_item_names),
                    "unused_items": a.unused_count,
                    "selected_for_export": a.nickname in config.selected_available_libraries,
                }
                for a in bundle.available_libraries
            ],
            "path_rewrites": [asdict(r) for r in rewrites],
            "issue_details": [
                {
                    "id": i.issue_id,
                    "severity": i.severity.value,
                    "category": i.category.value,
                    "status": i.status,
                    "blocks_export": i.blocks_export,
                    "title": i.title,
                    "description": i.description,
                    "component_ref": i.component_ref,
                    "affected_file": i.affected_file,
                    "original_path": i.original_path,
                    "suggested_action": i.suggested_action,
                    "history": [asdict(h) for h in i.history],
                }
                for i in bundle.issues
            ],
        }
        detail_path = reports_dir / "dependency_report.json"
        detail_path.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")

    return manifest_path, detail_path, manifest
