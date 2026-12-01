"""CSV issue list & self-contained HTML engineering dependency report writers (§9)."""

from __future__ import annotations

import csv
import html
from pathlib import Path

from modules.project_dependency_manager.models import (
    AnalysisBundle,
    ExportConfig,
    PortabilityStatus,
    ValidationCheck,
)


def write_issues_csv(reports_dir: Path, bundle: AnalysisBundle) -> Path:
    reports_dir.mkdir(parents=True, exist_ok=True)
    out = reports_dir / "issues.csv"
    headers = [
        "ID",
        "Severity",
        "Category",
        "Status",
        "Blocks Export",
        "Component Ref",
        "Affected File",
        "Original Path",
        "Title",
        "Description",
        "Suggested Action",
    ]
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        for iss in bundle.issues:
            writer.writerow(
                [
                    iss.issue_id,
                    iss.severity.value,
                    iss.category.value,
                    iss.status,
                    "Yes" if iss.blocks_export else "No",
                    iss.component_ref,
                    iss.affected_file,
                    iss.original_path,
                    iss.title,
                    iss.description,
                    iss.suggested_action,
                ]
            )
    return out
