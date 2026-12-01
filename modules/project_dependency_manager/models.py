"""Structured data models for the KES Project Dependency Manager & Portable Exporter."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class ExportMode(str, Enum):
    COMPLETE_PORTABLE = "complete_portable_project"
    PROJECT_PLUS_AVAILABLE = "project_plus_selected_libraries"
    PROJECT_FILES_ONLY = "project_files_only"
    DEPENDENCY_LIBRARY_PACKAGE = "dependency_library_package"


class FileRole(str, Enum):
    REQUIRED = "Required"
    OPTIONAL = "Optional"
    UNRELATED = "Unrelated"


class DependencyState(str, Enum):
    RESOLVED = "Resolved"
    EMBEDDED = "Embedded"
    MISSING = "Missing"
    AMBIGUOUS = "Ambiguous"
    UNVERIFIED = "Unverified"
    NOT_REQUIRED = "Not required"
    COLLECTED = "Collected"


class DependencyKind(str, Enum):
    SYMBOL = "symbol"
    FOOTPRINT = "footprint"
    MODEL_3D = "model_3d"
    DATASHEET = "datasheet"
    SUPPORT_FILE = "support_file"


class IssueSeverity(str, Enum):
    CRITICAL = "Critical"
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"
    RESOLVED = "Resolved"


class IssueCategory(str, Enum):
    PROJECT_STRUCTURE = "Project structure and file integrity"
    SCHEMATIC_SHEETS = "Schematic and hierarchical sheets"
    SYMBOLS = "Symbols and symbol libraries"
    FOOTPRINTS = "Footprints and footprint libraries"
    MODELS_3D = "3D models"
    LIBRARY_TABLES = "Library tables and nicknames"
    EXTERNAL_PATHS = "External paths and environment variables"
    SYM_FP_ASSOC = "Symbol-to-footprint associations"
    DATASHEETS = "Datasheets and documentation"
    DUPLICATES = "Duplicate or conflicting dependencies"
    KICAD_VERSION = "KiCad version compatibility"
    PCB_SCH_PARITY = "PCB and schematic consistency"
    EXPORT_PORTABILITY = "Export portability"


class PortabilityStatus(str, Enum):
    PORTABLE = "Portable"
    PORTABLE_WITH_WARNINGS = "Portable with warnings"
    PARTIAL_EXPORT = "Partial export"
    EXPORT_BLOCKED = "Export blocked"


class CheckState(str, Enum):
    PASSED = "Passed"
    FAILED = "Failed"
    WARNING = "Warning"
    NOT_TESTED = "Not Tested"


@dataclass
class FileInventoryItem:
    name: str
    path: Path
    relative_path: str
    file_type: str  # project | schematic | pcb | sym_lib | fp_lib | model_3d | table | dru | wks | jobset | sim | doc | other
    size_bytes: int
    role: FileRole
    belongs_to_project: bool
    parse_status: str = "ok"  # ok | error | skipped
    integrity_problems: list[str] = field(default_factory=list)
    generator_version: str = ""
    include_in_export: bool = False


@dataclass
class DiscoveredProject:
    input_path: Path
    project_name: str
    root_dir: Path
    project_file: Path | None
    root_schematic: Path | None
    board_file: Path | None
    schematic_sheets: list[Path] = field(default_factory=list)
    symbol_table: Path | None = None
    footprint_table: Path | None = None
    inventory: list[FileInventoryItem] = field(default_factory=list)
    candidate_projects: list[Path] = field(default_factory=list)
    missing_context: list[str] = field(default_factory=list)
    parse_errors: list[str] = field(default_factory=list)
    detected_file_versions: set[str] = field(default_factory=set)
    staging_dir: Path | None = None
    owns_staging: bool = False

    def cleanup_staging(self) -> None:
        if self.owns_staging and self.staging_dir and self.staging_dir.exists():
            shutil.rmtree(self.staging_dir, ignore_errors=True)


@dataclass
class Transform3D:
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)
    rotate: tuple[float, float, float] = (0.0, 0.0, 0.0)


@dataclass
class DependencyItem:
    key: str
    kind: DependencyKind
    identifier: str  # e.g. Custom_MCU:ESP32-S3 or raw model ref
    library_nickname: str = ""
    item_name: str = ""
    used: bool = True
    required_for_mode: bool = True
    export_selected: bool = True

    # Traceability back to project elements
    referencing_refs: list[str] = field(default_factory=list)
    referencing_files: list[str] = field(default_factory=list)
    sheet_paths: list[str] = field(default_factory=list)
    dnp_only: bool = False

    # Embedded vs external status (tracked separately per §3.1 / §3.2)
    is_embedded: bool = False
    embedded_source_file: Path | None = None
    embedded_extends: list[str] = field(default_factory=list)  # parent symbol chain

    # Footprint / symbol specifics
    assigned_footprint: str = ""
    datasheet_ref: str = ""
    pad_count: int = 0
    pad_numbers: list[str] = field(default_factory=list)
    model_refs: list[str] = field(default_factory=list)

    # 3D specifics
    transform: Transform3D = field(default_factory=Transform3D)

    # Resolution fields (§4)
    state: DependencyState = DependencyState.MISSING
    external_resolved: bool = False
    resolved_path: Path | None = None
    resolution_method: str = ""  # tier_1_project_dir, tier_2_project_table, ...
    source_type: str = ""  # project | global | custom | kes | env | user | embedded
    candidate_paths: list[Path] = field(default_factory=list)
    verification_status: str = "unverified"
    user_approved_replacement: bool = False

    # Post-collection fields (§8 / §9)
    export_rel_path: str = ""
    size_bytes: int = 0
    sha256: str = ""


@dataclass
class AvailableLibrary:
    nickname: str
    kind: str  # "sym" | "fp"
    path: Path
    source_type: str  # project | custom | kes | global
    item_names: list[str] = field(default_factory=list)
    used_item_names: list[str] = field(default_factory=list)
    selected_for_export: bool = False

    @property
    def unused_count(self) -> int:
        return max(0, len(self.item_names) - len(set(self.used_item_names)))


@dataclass
class ResolutionRecord:
    action: str  # locate | approve_candidate | ignore | mark_unused | add_dir
    chosen_path: str = ""
    reason: str = ""
    timestamp: str = ""


@dataclass
class DependencyIssue:
    issue_id: str  # e.g. KES-001
    category: IssueCategory
    severity: IssueSeverity
    title: str
    description: str
    affected_file: str = ""
    component_ref: str = ""
    dependency_key: str = ""
    original_path: str = ""
    expected_resource: str = ""
    suggested_action: str = ""
    status: str = "open"  # open | resolved | ignored
    blocks_export: bool = False
    history: list[ResolutionRecord] = field(default_factory=list)


@dataclass
class PlannedPathRewrite:
    target_file: str
    dependency_key: str
    original_ref: str
    new_ref: str


@dataclass
class ExportPreview:
    mode: ExportMode
    included_files: list[str]
    excluded_files: list[str]
    planned_library_files: list[str]
    planned_rewrites: list[PlannedPathRewrite]
    estimated_size_bytes: int
    resolved_count: int
    embedded_reconstructed_count: int
    missing_count: int
    unverified_count: int
    blocking_issues: list[DependencyIssue]
    expected_status: PortabilityStatus


@dataclass
class ValidationCheck:
    name: str
    state: CheckState
    details: str = ""


@dataclass
class ExportConfig:
    mode: ExportMode = ExportMode.COMPLETE_PORTABLE
    destination_dir: Path | None = None
    create_zip: bool = True
    bundle_standard_kicad_libs: bool = True
    keep_full_custom_libraries: bool = True
    selected_available_libraries: list[str] = field(default_factory=list)  # nicknames
    generate_html_report: bool = True
    generate_json_report: bool = True
    generate_csv_issues: bool = True
    allow_partial_export: bool = False


@dataclass
class AnalysisBundle:
    discovered: DiscoveredProject
    dependencies: list[DependencyItem]
    available_libraries: list[AvailableLibrary]
    issues: list[DependencyIssue]
    export_mode: ExportMode
    kicad_version: str = ""
    extra_search_dirs: list[Path] = field(default_factory=list)


@dataclass
class ExportOutcome:
    export_dir: Path
    zip_path: Path | None
    manifest_path: Path
    html_report_path: Path | None
    json_report_path: Path | None
    csv_issues_path: Path | None
    readme_path: Path
    status: PortabilityStatus
    checks: list[ValidationCheck]
    manifest_data: dict[str, Any] = field(default_factory=dict)
