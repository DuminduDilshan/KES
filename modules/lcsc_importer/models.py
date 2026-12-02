"""Data models and enums for the KES LCSC Component Importer (v2.1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from integrations.kicad_library_parser import ParsedFootprint, ParsedSymbol


class NamingPreset(str, Enum):
    ORIGINAL = "Original EasyEDA names"
    LCSC_ID = "LCSC ID names"
    MPN = "Manufacturer part number"
    CUSTOM = "Custom names"


class ImportScope(str, Enum):
    PROJECT = "project"
    GLOBAL = "global"


class CollisionAction(str, Enum):
    ASK = "ask"
    RENAME = "rename"
    SKIP = "skip"
    OVERWRITE = "overwrite"


class ValidationLevel(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass
class BackendInfo:
    available: bool
    command: list[str]
    version: str
    executable_path: str
    error: str = ""


@dataclass
class BackendRunResult:
    lcsc_id: str
    ok: bool
    returncode: int
    stdout: str
    stderr: str
    duration_seconds: float
    command: list[str]
    generated_files: list[Path] = field(default_factory=list)
    error_message: str = ""


@dataclass
class StagedAssets:
    lcsc_id: str
    staging_dir: Path
    symbol_file: Path | None = None
    footprint_file: Path | None = None
    model_files: list[Path] = field(default_factory=list)
    svg_files: list[Path] = field(default_factory=list)
    parsed_symbol: ParsedSymbol | None = None
    parsed_footprint: ParsedFootprint | None = None
    original_symbol_name: str = ""
    original_footprint_name: str = ""
    original_model_names: list[str] = field(default_factory=list)
    manufacturer: str = ""
    mpn: str = ""
    datasheet_url: str = ""
    description: str = ""
    reference_prefix: str = "U"
    default_value: str = ""
    raw_logs: str = ""
    backend_version: str = ""


@dataclass
class NamingConfig:
    lcsc_id: str
    preset: NamingPreset
    library_nickname: str
    footprint_library_nickname: str
    symbol_name: str
    footprint_name: str
    model_base_name: str
    reference_prefix: str = "U"
    default_value: str = ""
    description: str = ""
    manufacturer: str = ""
    mpn: str = ""
    datasheet_url: str = ""


@dataclass
class ImportTarget:
    scope: ImportScope = ImportScope.PROJECT
    project_dir: Path | None = None
    global_root: Path | None = None
    register_tables: bool = True
    register_global_env_var: bool = True
    allow_without_3d: bool = False
    collision_action: CollisionAction = CollisionAction.ASK
    kicad_config_dir: Path | None = None


@dataclass
class ValidationIssue:
    code: str
    level: ValidationLevel
    field: str
    message: str
    detail: str = ""


@dataclass
class PinPadComparison:
    symbol_pins: list[str] = field(default_factory=list)
    footprint_pads: list[str] = field(default_factory=list)
    missing_pads_for_pins: list[str] = field(default_factory=list)
    extra_numbered_pads: list[str] = field(default_factory=list)
    exposed_or_thermal_pads: list[str] = field(default_factory=list)
    mechanical_or_unnumbered_pads: list[str] = field(default_factory=list)
    duplicate_pins: list[str] = field(default_factory=list)
    duplicate_pads: list[str] = field(default_factory=list)


@dataclass
class ValidationReport:
    can_import: bool
    issues: list[ValidationIssue] = field(default_factory=list)
    pin_pad: PinPadComparison | None = None
    manual_checks: list[str] = field(default_factory=list)
    has_collisions: bool = False
    missing_3d_requires_confirmation: bool = False
    planned_paths: dict[str, str] = field(default_factory=dict)


@dataclass
class ImportSummary:
    lcsc_id: str
    scope: ImportScope
    library_root: Path
    symbol_lib_path: Path
    symbol_identifier: str
    footprint_lib_dir: Path
    footprint_path: Path
    footprint_identifier: str
    model_paths: list[Path] = field(default_factory=list)
    model_refs: list[str] = field(default_factory=list)
    manifest_path: Path | None = None
    registered_tables: list[str] = field(default_factory=list)
    registered_env_var: str | None = None
    warnings: list[str] = field(default_factory=list)
    manual_checks: list[str] = field(default_factory=list)
