# KiCad Engineering Suite (KES) — Full Project Documentation

**Version:** `2.2.0` (`kes` package in [pyproject.toml](pyproject.toml))  
**Target Platform:** Windows 11 (desktop application)  
**Target CAD Integration:** KiCad 10 (`kicad-cli`, `.kicad_pro`, `.kicad_sch`, `.kicad_pcb`, `.kicad_sym`, `.kicad_mod`, `sym-lib-table`, `fp-lib-table`)  
**Tech Stack:** Python 3.11+, PySide6 (`6.12.1`), SQLAlchemy (`2.1.9`) + SQLite (schema v9), Pydantic (`2.14.4`), `requests`, `openpyxl`, `pypdf` (`pytest` + `pytest-qt` for automated UI/integration testing)  
**Original Master Specification:** [KiCad_Engineering_Suite_Full_Project_Document.md](KiCad_Engineering_Suite_Full_Project_Document.md)

---

## 1. Executive Overview

**KiCad Engineering Suite (KES)** is a modular desktop engineering application that complements **KiCad 10** without replacing its native schematic editor, PCB editor, ERC, or DRC engines. KES unifies library management, provider-independent ZIP & LCSC component importing, self-contained project exporting, reusable hierarchical circuit blocks, schematic/PCB review, engineering calculators, BOM procurement, datasheet-grounded AI assistance, 3D mechanical checks, manufacturing export bundles, and timestamped backup/restore inside one workspace.

All core desktop workflows run offline on local KiCad files and SQLite, use S-expression parsing (`integrations/sexpr.py`) cleanly without blind regex corruption, create timestamped backups before modifying projects, and validate generated CAD assets via real `kicad-cli` invocations when KiCad 10 is installed.

---

## 2. Live Application Modules (16 Sidebar Pages)

All 16 modules are live (no placeholder pages) in [application/main_window.py](application/main_window.py):

| # | Sidebar Name | Package / Directory | Core Service(s) | Summary of Capabilities |
|---|---|---|---|---|
| 1 | **Dashboard** | `modules/dashboard/` | — | Active KiCad version status, active project overview, quick-launch cards across KES workflows |
| 2 | **Projects** | `modules/projects/` | `integrations/kicad_project.py` | Open existing KiCad projects, inspect structure, recent projects list, create new KES project scaffolds |
| 3 | **Portable Exporter** | `modules/project_dependency_manager/` | Self-contained pipeline | 4-mode standalone KiCad exporter with 7-tier dependency resolution, **Include All** inventory option, `${KIPRJMOD}` AST rewriting, isolated `KICAD_CONFIG_HOME` ERC/DRC validation, and deterministic ZIP output |
| 4 | **Components** | `modules/component_manager/` | `core/services/component_service.py`, `library_importer.py` | Central SQLite library index, fast search (`Exact` toggle), SVG Symbol/Footprint preview (`SvgPreviewWidget`), metadata/verification state editor, legacy import dialog, and quick navigation to **LCSC Importer** & **ZIP Importer** |
| 5 | **LCSC Importer** | `modules/lcsc_importer/` | Self-contained pipeline | Retrieve EasyEDA/LCSC components by C-number in isolation (`easyeda2kicad`), interactive shaded/wireframe 3D + SVG previews, editable naming presets, pin/pad parity validation, atomic install (`KES_Libraries/` or Global `${KES_3D_MODELS}`), JSON manifests & history |
| 6 | **ZIP Importer** | `modules/universal_zip_importer/` | Self-contained pipeline | Provider-independent ZIP component importer (SnapEDA, Ultra Librarian, vendor CAD): security checks, content-signature detection, legacy `.lib`/`.mod` CLI conversion, 4-way compatibility analysis, multi-asset selection/previews, template naming, atomic install, Bulk ZIP & History tabs |
| 7 | **Circuit Blocks** | `modules/circuit_blocks/` | `core/services/circuit_block_service.py` | Manage, export, import, and insert reusable hierarchical KiCad sub-sheets without colliding with existing designators/files; verified with `kicad-cli` ERC |
| 8 | **Schematic Assistant** | `modules/schematic_assistant/` | `core/services/schematic_service.py` | Schematic inspection, review helpers, safe annotation with Undo restore, and grouped ERC violation reporting |
| 9 | **PCB Assistant** | `modules/pcb_assistant/` | `core/services/pcb_service.py` | Board dimension & stackup/layer inspection, unrouted net detection, DRC integration via `kicad-cli` |
| 10 | **Engineering Calculator** | `modules/engineering_calculator/` | `core/services/calculator_service.py` | Offline hardware engineering calculators (Voltage Divider, LED Resistor + derating, LDO Thermal, MOSFET Loss, Buck Estimator, PCB Trace Width, RC & Battery Life) with visible assumptions & DB history |
| 11 | **BOM Manager** | `modules/bom_manager/` | `core/services/bom_service.py` | Component BOM extraction, grouping, pricing & tax/shipping flags, warning checks, and `.xlsx` export via `openpyxl` |
| 12 | **AI Assistant** | `modules/ai_assistant/` | `core/services/ai_service.py` | PDF datasheet ingestion (`pypdf`), page-cited engineering Q&A, missing/low-confidence flagging, and user-approval gates before any action |
| 13 | **3D / Mechanical** | `modules/mechanical/` | `core/services/mechanical_service.py` | Mechanical audit detecting mounting holes, connectors, VRML/STEP 3D coverage, component heights, and STEP export coordination |
| 14 | **Manufacturing** | `modules/manufacturing/` | `core/services/manufacturing_service.py` | Pre-flight ERC/DRC gate, Gerbers, drill files, centroid/position outputs, and manufacturing release archive builder |
| 15 | **Reports** | `modules/reports/` | `database/models.py` | History viewer for ERC, DRC, manufacturing, backup/restore, and validation reports |
| 16 | **Settings** | `modules/settings_page/` | `application/settings.py` | Configure `kicad-cli` path, theme persistence (dark/light), `KES_HOME` paths, and KiCad discovery |

---

## 3. Repository & Architecture Layout

```text
KES/
├── main.py                                    # Desktop entrypoint (ensures dirs, logging, ApplicationContext, KESMainWindow)
├── pyproject.toml                             # Project metadata (kes v2.2.0, pytest config, kicad marker)
├── requirements.txt                           # Pinned Python runtime & dev dependencies
├── README.md                                  # Quick-start overview and test commands
├── PROJECT_INFO.md                            # Complete project reference (this document)
├── KiCad_Engineering_Suite_Full_Project_Document.md  # Original v1.0 specification & roadmap
│
├── application/
│   ├── application_context.py                 # Shared app state (SettingsManager, Database, KiCad CLI, current_project, Qt signals)
│   ├── main_window.py                         # KESMainWindow with 16-module sidebar, filter, theme switcher & stacked pages
│   ├── settings.py                            # JSON-backed AppSettings & SettingsManager
│   ├── theme.py                               # Dark / Light Qt stylesheets
│   └── ui_helpers.py                          # make_page_header, make_card, shared UI helpers
│
├── core/
│   ├── exceptions.py                          # Typed exceptions (KESError, KiCadNotFoundError, ParseError, etc.)
│   ├── logging_config.py                      # Structured rotating logs under KES data dir
│   ├── paths.py                               # app_data_dir (KES_HOME or %APPDATA%\KES), library_dir, staging_dir, backup_dir
│   ├── models/                                # Shared Pydantic / domain models
│   └── services/                              # Core business logic services (10 modules):
│       ├── ai_service.py                      # PDF datasheet indexing & citation extraction
│       ├── bom_service.py                     # BOM parsing, pricing aggregation & XLSX export
│       ├── calculator_service.py              # Hardware formulas & calculation history persistence
│       ├── circuit_block_service.py           # Hierarchical block packaging & collision-free insertion
│       ├── component_service.py               # Indexed component search & verification state updates
│       ├── library_importer.py                # Legacy symbol/footprint/3D/datasheet import backend
│       ├── manufacturing_service.py           # Gerber/drill/pos export & release packaging
│       ├── mechanical_service.py              # Mounting holes, connectors & 3D mechanical checks
│       ├── pcb_service.py                     # PCB inspection & unrouted net diagnostics
│       └── schematic_service.py               # Schematic review, annotation & grouped ERC reports
│
├── integrations/                              # Isolated KiCad 10 & S-expression file-format layer:
│   ├── kicad_cli.py                           # Safe wrapper around kicad-cli (ERC, DRC, SVG, STEP, sym/fp upgrade)
│   ├── kicad_library_parser.py                # ParsedSymbol, ParsedFootprint, property/pin/pad/model extractors
│   ├── kicad_pcb.py                           # .kicad_pcb parser and AST helper
│   ├── kicad_project.py                       # Project loader & timestamped backup/restore helpers
│   ├── kicad_schematic.py                     # .kicad_sch hierarchical sheet & symbol instance helpers
│   ├── kicad_version.py                       # Auto-detection of KiCad 10 CLI executable on Windows
│   ├── library_tables.py                      # sym-lib-table / fp-lib-table S-expression registration & rollback
│   └── sexpr.py                               # Tokenizing S-expression parser & serializer preserving comments/transforms
│
├── database/
│   ├── database.py                            # SQLAlchemy engine & transactional session manager
│   ├── models.py                              # All ORM models through ZipImportRecord
│   └── migrations/
│       └── __init__.py                        # Ordered schema migrations v1..v9
│
├── modules/
│   ├── ai_assistant/                          # AI & Datasheet Assistant UI
│   ├── bom_manager/                           # BOM & Procurement UI
│   ├── circuit_blocks/                        # Circuit Block Manager UI
│   ├── component_manager/                     # Component Manager UI + SvgPreviewWidget + import dialog
│   ├── dashboard/                             # Dashboard UI
│   ├── engineering_calculator/                # Engineering Calculator UI
│   ├── lcsc_importer/                         # KES v2.1 LCSC / EasyEDA Component Importer
│   ├── manufacturing/                         # Manufacturing Center UI
│   ├── mechanical/                            # 3D / Mechanical Integration UI
│   ├── pcb_assistant/                         # PCB Assistant UI
│   ├── project_dependency_manager/            # KES v2.0 / v2.0.1 Project Dependency Manager & Portable Exporter
│   ├── projects/                              # Projects & Project Creation UI
│   ├── reports/                               # Reports & Backup Restore UI
│   ├── schematic_assistant/                   # Schematic Assistant UI
│   ├── settings_page/                         # Settings UI
│   └── universal_zip_importer/                # KES v2.2 Universal ZIP Component Importer
│
├── docs/                                      # Detailed module guides, architecture & developer docs
│   ├── architecture.md
│   ├── developer_guide.md
│   ├── KES_Project_Dependency_Manager_Portable_Exporter.md
│   ├── test_plan.md
│   └── user_guide.md
├── resources/                                 # App icons and bundled assets
├── scripts/
│   └── build_dist.ps1                         # Windows standalone distribution build script
└── tests/                                     # 6 integration + 29 unit test modules (136 tests)
```

---

## 4. Major v2.x Subsystems & Architecture Details

### 4.1 Project Dependency Manager & Portable Exporter (`modules/project_dependency_manager/`, v2.0 / v2.0.1)
Produces **100% editable, self-contained KiCad projects** that open cleanly on another computer with zero leaked absolute paths:
- **4 Export Modes:** Complete Portable Project (`COMPLETE_PORTABLE`), Portable + Bundled Standard KiCad Libraries, Project Files Only, and Custom Selective Export (plus an **Include All** inventory option in the UI so users can explicitly bundle unused project libraries/auxiliary files).
- **7-Tier Resolution & Pad Comparator:** Resolves symbols (`extends`, multi-unit, power/non-board flags), footprints (embedded ASTs and `.pretty` folders), 3D models (STEP/STP/WRL + transform preservation), datasheets, and support files; surfaces ambiguities in an audited Issue Engine.
- **Verified AST Rewriting:** Generates clean project `sym-lib-table` & `fp-lib-table` using `${KIPRJMOD}/Libraries/...`, verifies target existence and non-zero size before rewriting, and checks SHA-256 digests on every copied artifact.
- **Isolated Clean-Environment Validation:** Clones the exported project with `KICAD_CONFIG_HOME` isolated from host global libraries and executes `kicad-cli` library checks, ERC, and DRC before producing HTML, JSON, CSV reports, `README.md`, and an optional deterministic `.zip`.

### 4.2 LCSC Component Importer (`modules/lcsc_importer/`, v2.1.0)
Retrieves EasyEDA / LCSC parts by `C<digits>` ID in an isolated staging workspace and links them cleanly into KiCad:
- **Always-Visible Action Bar & Tabbed UI:** `Retrieve`, `Validate`, `Import`, `Cancel`, logs drawer, single-part workflow tab, and `Imported LCSC Parts` history tab.
- **Multi-Pane Live Previews:** Symbol SVG, Footprint SVG (preferring `kicad-cli` export with `--svg` fallback), and `Model3DPreviewWidget` interactive drag-to-rotate 3D preview supporting shaded + wireframe rendering across multi-shape `.wrl` meshes and `.step` geometry.
- **Configurable Naming & Scopes:** Supports **Project-local (`<project>/KES_Libraries/`)** with `${KIPRJMOD}` paths or **Global (`<library_root>`)** with `${KES_3D_MODELS}` synced into `kicad_common.json`, automatic rollback on failed validation/write, and per-part JSON manifests + DB history (`lcsc_imports`).

### 4.3 Universal ZIP Component Importer (`modules/universal_zip_importer/`, v2.2.0)
Imports KiCad component ZIP archives from any vendor (SnapEDA, Ultra Librarian, manufacturer CAD downloads, mixed legacy archives):
- **Archive Security (`zip_validator.py`, `zip_extractor.py`):** Rejects empty/corrupt archives, CRC mismatches, `..`/drive path traversal, symbolic links, and ZIP-bomb entry count / byte-size / compression-ratio excesses.
- **Content-Signature Detection & Legacy Conversion (`format_classifier.py`, `file_detector.py`, `conversion_manager.py`):** Inspects file headers/signatures rather than trusting extensions alone, detects SHA-256 duplicates, preserves original extracted files, and upgrades legacy `.lib`/`.mod` formats via `kicad-cli` (never falsely claiming unsupported proprietary Eagle `.lbr` or Altium binary `.SchLib`/`.PcbLib` converters).
- **4-Way Compatibility & Multi-Asset UI (`compatibility_analyzer.py`, `ui/`):** Classifies ZIPs into `Fully Compatible`, `Partially Compatible`, `Convertible`, or `Unsupported`; allows explicit selection across multiple symbols, footprints, multiple 3D models (`.step`/`.wrl`), and datasheets; provides side-by-side Original vs Customized editable naming (`{orig}`, `{mpn}`, `{mfr}`, `{pkg}`, `{zip}`, `{prefix}` templates + Restore Original); and supports **Import Another Component from This ZIP** with safe byte-identical SHA-256 reuse for shared 3D models and datasheets.
- **Bulk ZIP & History (`zip_import_dialog.py`):** Includes dedicated **Bulk ZIP Import** and **Import History** (`zip_imports` DB table + JSON manifests) tabs, plus an **Import from ZIP...** shortcut inside **Components**.

---

## 5. SQLite Database Schema & Migrations

All local metadata and audit logs live in `kes.db` managed by SQLAlchemy in `database/models.py` and ordered migrations in [database/migrations/__init__.py](database/migrations/__init__.py):

| Migration | Introduced Tables / Columns | Module Milestone |
|---|---|---|
| `v1` | `application_settings`, `projects`, `validation_reports` | Foundation (`v0.1`) |
| `v2` | `import_history`, `symbol_libraries`, `footprint_libraries`, `models_3d`, `datasheets`, `suppliers`, `components`, `component_tags`, `component_suppliers` | Component Manager (`v0.2`) |
| `v3` | `circuit_blocks`, `block_dependencies` | Circuit Blocks (`v0.3`) |
| `v4` | `calculation_records` | Engineering Calculator (`v0.4`) |
| `v5` | `bom_records`, `component_suppliers.taxes_shipping_included` | BOM Manager (`v0.5`–`v0.6`) |
| `v6` | `datasheet_pages`, `datasheets.page_count`, `datasheets.low_confidence` | AI & Datasheet Assistant (`v0.8`) |
| `v7` | `portable_exports`, `dependency_resolution_audit` | Portable Exporter (`v1.4`–`v2.0`) |
| `v8` | `lcsc_imports` | LCSC Component Importer (`v2.1.0`) |
| `v9` | `zip_imports` | Universal ZIP Component Importer (`v2.2.0`) |

---

## 6. Filesystem Locations, Environment Variables & Safety Principles

### App Data Directory (`core/paths.py`)
- Resolved from `KES_HOME` env var when set (used to isolate automated tests), otherwise `%APPDATA%\KES` on Windows (`~/.kes` elsewhere).
- Contains: `kes.db`, `settings.json`, `logs/`, `backups/`, `staging/`, and `libraries/` (default global root `libraries/KES_Global`).

### Key Environment Variables
- `KES_HOME` — Overrides the entire KES data/DB/settings root directory.
- `KES_3D_MODELS` — Managed in KiCad's `kicad_common.json` for global KES 3D model portability.
- `${KIPRJMOD}` — Used across portable exports and project-local (`KES_Libraries/`) symbol/footprint/3D library links.
- `KICAD_CONFIG_HOME` — Isolated by Portable Exporter validators during clean-environment verification.
- `QT_QPA_PLATFORM=offscreen` — Enables headless PySide6 UI testing.

### Engineering Safety Guarantees
1. **Opening a project is non-destructive:** Read-only project discovery never mutates schematics, boards, or project files.
2. **Pre-modification backups & atomic staging:** File modifications create timestamped backups under `backups/`; LCSC & ZIP installers use staging verification and automatic rollback on any write, parse, or registration failure.
3. **Transparent diagnostics:** Pin/pad mismatches, unsupported CAD formats, extension mismatches, missing datasheets, and ERC/DRC failures are surfaced explicitly — never silently ignored or fabricated.

---

## 7. Setup, Build & Test Verification

### Prerequisites & Setup (Windows 11 PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
# Optional for live online retrieval in LCSC Importer:
pip install easyeda2kicad
python main.py
```

### Packaging standalone distribution
```powershell
.\scripts\build_dist.ps1
```

### Automated Test Suite
The repository contains **35 test modules** (**6 integration** + **29 unit** tests) under `tests/`:
```powershell
# Run full suite (headless Qt on Windows CI/CLI):
$env:QT_QPA_PLATFORM="offscreen"
.\.venv\Scripts\python.exe -m pytest -v

# Skip tests requiring a local KiCad 10 CLI installation:
.\.venv\Scripts\python.exe -m pytest -m "not kicad" -v
```
Latest verified full run (KES `v2.2.0`): **`136 passed in 96.71s`** with KiCad 10 CLI installed.

---

## 8. Version & Release History

- **`v0.1` – `v1.0`**: Foundation UI shell, Project Management, Component Library Manager, Circuit Blocks, Schematic Assistant, Engineering Calculators, BOM Manager, PCB Assistant, AI Datasheet Assistant (`pypdf`), 3D/Mechanical Audit, Manufacturing Center, Reports & Backup Restore, `build_dist.ps1`.
- **`v1.1` – `v2.0.1`**: Full Project Dependency Manager & Portable Exporter (AST path rewriter, 7-tier resolution, 4 export modes, `KICAD_CONFIG_HOME` clean-env KiCad CLI validation, 15-case test matrix, **Include All** inventory support).
- **`v2.1.0`**: LCSC / EasyEDA Component Importer with isolated staging, shaded/wireframe 3D preview (`Model3DPreviewWidget`), editable naming & top-bar action ergonomics.
- **`v2.2.0`**: Universal ZIP Component Importer with archive security checks, recursive format/duplicate classification, `kicad-cli` legacy `.lib`/`.mod` upgrades, 4-way compatibility analysis, multi-asset selection/previews, naming templates, atomic project/global installation, Bulk ZIP & Import History tabs, and DB schema `v9`.
