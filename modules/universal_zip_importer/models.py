"""Data models and enums for the KES Universal ZIP Component Importer (v2.2)."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from integrations.kicad_library_parser import ParsedFootprint, ParsedSymbol
from modules.lcsc_importer.models import PinPadComparison


class FormatKind(str, Enum):
    KICAD_SYM = "kicad_sym"
    KICAD_MOD = "kicad_mod"
    MODEL_STEP = "step"
    MODEL_WRL = "wrl"
    LEGACY_KICAD_LIB = "legacy_kicad_lib"
    LEGACY_KICAD_MOD = "legacy_kicad_mod"
    KICAD_SCH = "kicad_sch"
    KICAD_PCB = "kicad_pcb"
    EAGLE_LBR = "eagle_lbr"
    ALTIUM_LIB = "altium_lib"
    MODEL_STL = "stl"
    DATASHEET_PDF = "pdf"
    METADATA_JSON = "json"
    METADATA_XML = "xml"
    METADATA_TXT = "txt"
    UNKNOWN = "unknown"
    CORRUPT = "corrupt"


class CompatibilityClass(str, Enum):
    FULLY_COMPATIBLE = "Fully Compatible"
    PARTIALLY_COMPATIBLE = "Partially Compatible"
    CONVERTIBLE = "Convertible"
    UNSUPPORTED = "Unsupported"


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
class ArchiveValidationReport:
    zip_path: Path
    valid: bool
    archive_sha256: str = ""
    compressed_bytes: int = 0
    uncompressed_bytes: int = 0
    entry_count: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ExtractedArchive:
    zip_path: Path
    archive_sha256: str
    workspace_dir: Path
    extracted_files: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def cleanup(self) -> None:
        if self.workspace_dir.exists():
            shutil.rmtree(self.workspace_dir, ignore_errors=True)


@dataclass
class DetectedFile:
    path: Path
    relative_path: str
    extension: str
    size_bytes: int
    sha256: str
    format_kind: FormatKind
    extension_mismatch: bool = False
    detail: str = ""
    in_pretty_dir: str = ""
    duplicate_of: str = ""


@dataclass
class ConversionAction:
    source_file: Path
    source_format: FormatKind
    target_format: FormatKind
    converter_name: str
    converter_version: str
    output_files: list[Path] = field(default_factory=list)
    ok: bool = False
    error: str = ""


@dataclass
class CompatibilityReport:
    classification: CompatibilityClass
    summary: str
    has_symbol: bool = False
    has_footprint: bool = False
    has_model_3d: bool = False
    has_datasheet: bool = False
    missing_resources: list[str] = field(default_factory=list)
    available_conversions: list[ConversionAction] = field(default_factory=list)
    unsupported_reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ParsedComponentCatalog:
    symbols: list[ParsedSymbol] = field(default_factory=list)
    footprints: list[ParsedFootprint] = field(default_factory=list)
    models_3d: list[Path] = field(default_factory=list)
    datasheets: list[Path] = field(default_factory=list)
    metadata_files: list[Path] = field(default_factory=list)
    inferred_manufacturer: str = ""
    inferred_mpn: str = ""
    inferred_description: str = ""
    parse_warnings: list[str] = field(default_factory=list)


@dataclass
class ComponentSelection:
    symbol: ParsedSymbol | None = None
    footprint: ParsedFootprint | None = None
    models_3d: list[Path] = field(default_factory=list)
    datasheet: Path | None = None


@dataclass
class ZipNamingConfig:
    symbol_library: str
    symbol_name: str
    footprint_library: str
    footprint_name: str
    model_base_name: str
    datasheet_name: str = ""
    reference_prefix: str = "U"
    default_value: str = ""
    description: str = ""
    manufacturer: str = ""
    mpn: str = ""
    datasheet_url: str = ""
    template_name: str = "original"


@dataclass
class ZipImportTarget:
    scope: ImportScope = ImportScope.PROJECT
    project_dir: Path | None = None
    global_root: Path | None = None
    register_tables: bool = True
    register_global_env_var: bool = True
    allow_partial_import: bool = True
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
class ZipValidationReport:
    can_import: bool
    issues: list[ValidationIssue] = field(default_factory=list)
    pin_pad: PinPadComparison | None = None
    has_collisions: bool = False
    manual_checks: list[str] = field(default_factory=list)
    planned_paths: dict[str, str] = field(default_factory=dict)
    symbol_valid: bool = False
    footprint_valid: bool = False
    model_valid: bool = False


@dataclass
class ZipImportSummary:
    source_zip: Path
    archive_sha256: str
    scope: ImportScope
    library_root: Path
    symbol_lib_path: Path | None
    symbol_identifier: str
    footprint_lib_dir: Path | None
    footprint_path: Path | None
    footprint_identifier: str
    model_paths: list[Path] = field(default_factory=list)
    model_refs: list[str] = field(default_factory=list)
    datasheet_path: Path | None = None
    manifest_path: Path | None = None
    registered_tables: list[str] = field(default_factory=list)
    registered_env_var: str | None = None
    warnings: list[str] = field(default_factory=list)
    manual_checks: list[str] = field(default_factory=list)
