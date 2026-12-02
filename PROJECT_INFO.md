# KiCad Engineering Suite (KES) — Full Project Documentation

**Version:** `2.4.0` (`kes` package in [pyproject.toml](pyproject.toml))  
**Target Platform:** Windows 11 (desktop application)  
**Target CAD Integration:** KiCad 10 (`kicad-cli`, `.kicad_pro`, `.kicad_sch`, `.kicad_pcb`, `.kicad_sym`, `.kicad_mod`, `sym-lib-table`, `fp-lib-table`)  
**Tech Stack:** Python 3.11+, PySide6 (`6.12.1`), SQLAlchemy (`2.1.9`) + SQLite (schema v9), Pydantic (`2.14.4`), `requests`, `openpyxl`, `pypdf` (`pytest` + `pytest-qt` for automated UI/integration testing)  
**Original Master Specification:** [KiCad_Engineering_Suite_Full_Project_Document.md](KiCad_Engineering_Suite_Full_Project_Document.md)

---

## 1. Executive Overview

**KiCad Engineering Suite (KES)** is a modular desktop engineering application that complements **KiCad 10** without replacing its native schematic editor, PCB editor, ERC, or DRC engines. KES unifies library management, guided 3-step component onboarding (LCSC / EasyEDA, Universal ZIP, local libraries), self-contained project exporting, reusable hierarchical circuit blocks, schematic/PCB review, engineering calculators, BOM procurement, datasheet-grounded AI assistance, 3D mechanical checks, turnkey JLCPCB/PCBWay manufacturing exports, and timestamped backup/restore inside one workspace.

All core desktop workflows run offline on local KiCad files and SQLite, use S-expression parsing (`integrations/sexpr.py`) without regex corruption, create timestamped backups before modifying projects, and validate generated CAD assets via real `kicad-cli` invocations when KiCad 10 is installed.

---

## 2. Live Application Modules (17 Sidebar Pages in 5 Workflow Groups)

Organized inside collapsible workflow sections in [application/main_window.py](application/main_window.py) (`Setup`, `Libraries & Parts`, `Design & Review`, `Build & Release`, `Utilities`), paired with a persistent **Project Context Bar**, live workflow badges, and a **`Ctrl+K` Command Palette**:

| # | Group | Sidebar Name | Package / Directory | Core Capabilities |
|---|---|---|---|---|
| 1 | Setup | **Dashboard** | `modules/dashboard/` | Empty-project prompt, live **5-stage Workflow Strip** (`ERC/DRC/BOM/Export` status badges), KiCad status & recent projects |
| 2 | Setup | **Projects** | `modules/projects/` | Open existing KiCad projects, inspect structure, recent projects list, scaffold new KES projects |
| 3 | Libraries & Parts | **Add Component** | `modules/component_hub/` | Unified **3-step Guided Hub** (`Select Source` → `Preview & Name` → `Review & Install`) for LCSC parts, drag-and-drop ZIPs, & local libs, Duplicate Guard banner, Pin ↔ Pad Remapper, Unified History |
| 4 | Libraries & Parts | **Components** | `modules/component_manager/` | Central SQLite library index, fuzzy/exact search, SVG Symbol/Footprint preview (`SvgPreviewWidget`), verification states, `+ Add Component...` CTA |
| 5 | Libraries & Parts | **LCSC Importer** | `modules/lcsc_importer/` | Standalone EasyEDA/LCSC importer with isolated staging, interactive shaded/wireframe 3D + Z-rotation/offset controls, pin/pad validation, atomic install into unified `KES_Libraries/` |
| 6 | Libraries & Parts | **ZIP Importer** | `modules/universal_zip_importer/` | Standalone Universal Vendor ZIP importer (SnapEDA, Ultra Librarian, manufacturer CAD) with security checks, legacy `.lib`/`.mod` conversion, template naming, **Bulk ZIP**, and **Import History** tabs |
| 7 | Libraries & Parts | **Circuit Blocks** | `modules/circuit_blocks/` | Create, export, import, and insert reusable hierarchical KiCad sub-sheets with collision avoidance and ERC verification |
| 8 | Design & Review | **Schematic Assistant** | `modules/schematic_assistant/` | Project review helpers, safe annotation with Undo restore, symbol/pin inspector, grouped ERC diagnostics |
| 9 | Design & Review | **PCB Assistant** | `modules/pcb_assistant/` | Board dimension & stackup/layer inspection, unrouted net detection, DRC execution via `kicad-cli` |
| 10 | Design & Review | **3D / Mechanical** | `modules/mechanical/` | Mounting holes, connectors, VRML/STEP 3D coverage audit & board STEP export |
| 11 | Design & Review | **Engineering Calculator** | `modules/engineering_calculator/` | Offline hardware calculators (Voltage Divider, LED Resistor, LDO Thermal, MOSFET Loss, Buck Estimator, PCB Trace Width, RC/Battery) with saved history |
| 12 | Build & Release | **BOM Manager** | `modules/bom_manager/` | Grouped BOM extraction, missing-MPN checks, dated supplier quotes with tax/shipping flags, CSV/XLSX export |
| 13 | Build & Release | **Manufacturing** | `modules/manufacturing/` | Pre-flight ERC/DRC gate, Gerbers, drill files, centroid/positions, turnkey **JLCPCB/PCBWay `BOM_JLCPCB.csv` & `CPL_JLCPCB.csv`** (with package rotation offsets), STEP assembly & release ZIP |
| 14 | Build & Release | **Portable Exporter** | `modules/project_dependency_manager/` | 4-mode standalone KiCad exporter with `WorkflowStepper`, fast-path status banner, 7-tier resolver, sibling `.pretty` 3D auto-collection, **Include All** inventory, clean-env ERC/DRC validation |
| 15 | Utilities | **AI Assistant** | `modules/ai_assistant/` | PDF datasheet ingestion (`pypdf`), page-cited Q&A, low-confidence warnings, approval gates |
| 16 | Utilities | **Reports** | `modules/reports/` | History viewer for ERC, DRC, manufacturing, backup/restore & validation reports |
| 17 | Utilities | **Settings** | `modules/settings_page/` | Configure `kicad-cli`, `easyeda2kicad`, Dark/Light theme, custom library directories, **Guided Mode** toggle |

---

## 3. Repository & Architecture Layout

```text
KES/
├── main.py                                    # Desktop entrypoint
├── pyproject.toml                             # Project metadata (kes v2.4.0, pytest config, kicad marker)
├── requirements.txt                           # Pinned Python runtime & dev dependencies
├── README.md                                  # Quick-start guide and test commands
├── PROJECT_INFO.md                            # Complete project reference (this document)
├── KiCad_Engineering_Suite_Full_Project_Document.md  # Original v1.0 specification & roadmap
├── .github/workflows/ci.yml                   # Windows GitHub Actions headless CI (pytest -m "not kicad")
│
├── application/
│   ├── application_context.py                 # Shared app state (SettingsManager, Database, KiCad CLI, signals)
│   ├── main_window.py                         # Grouped collapsible sidebar (17 modules), ProjectContextBar & Ctrl+K Command Palette
│   ├── settings.py                            # JSON-backed AppSettings (theme, paths, show_advanced_by_default)
│   ├── theme.py                               # Dark / Light Qt stylesheets (Semantic StatusBadges, WorkflowStepper, AdvancedDrawer)
│   ├── ui_components.py                       # Reusable design system (WorkflowStepper, AdvancedDrawer, StatusBadge, EmptyStateCard, SidebarSection, ProjectContextBar, CommandPaletteDialog, CallableWorker)
│   └── ui_helpers.py                          # make_page_header, make_card, shared UI helpers
│
├── core/
│   ├── exceptions.py / logging_config.py / paths.py / models/
│   └── services/                              # Core business services (ai, bom, calculator, circuit_block, component, library_importer, manufacturing, mechanical, pcb, schematic)
│
├── integrations/                              # Isolated KiCad 10 & S-expression file-format layer:
│   ├── kicad_cli.py                           # ERC, DRC, SVG, STEP, Gerber, drill, pos, sym/fp upgrade
│   ├── kicad_library_parser.py                # ParsedSymbol, ParsedFootprint, property/pin/pad/model extractors
│   ├── kicad_pcb.py / kicad_schematic.py      # Board & hierarchical schematic inspection
│   ├── kicad_project.py                       # Non-destructive load, timestamped backup/restore, launch_in_kicad
│   ├── kicad_version.py / library_tables.py   # KiCad 10 discovery & sym-lib-table / fp-lib-table management
│   └── sexpr.py                               # Exact S-expression parser & serializer
│
├── database/
│   ├── database.py                            # SQLAlchemy engine & transactional session manager
│   ├── models.py                              # All ORM models through ZipImportRecord
│   └── migrations/__init__.py                 # Ordered schema migrations v1..v9
│
├── modules/                                   # All 17 UI/workflow modules (incl. component_hub/, lcsc_importer/, universal_zip_importer/, project_dependency_manager/)
├── docs/                                      # Architecture, developer, user, test plan & Portable Exporter guides
├── resources/                                 # App icons & assets
├── scripts/build_dist.ps1                     # Windows standalone distribution build script
└── tests/                                     # 7 integration + 30 unit test files (145 passing tests)
```

---

## 4. Key Capabilities Introduced in v2.x – v2.4

- **Unified `KES_Libraries/` Layout (`Symbols/`, `Footprints/`, `3D_Models/`, `Datasheets/`, `Manifests/`):** LCSC Importer and Universal ZIP Importer write into the exact same folder schema, letting users mix LCSC and vendor ZIP parts inside the same symbol & footprint libraries without `sym-lib-table` conflicts.
- **UI/UX Flow & Progressive Disclosure (`v2.3`):** Grouped 5-stage sidebar, `ProjectContextBar` (recent switcher, **Open in KiCad**, **Quick Backup**, Dark/Light toggle, live **Next Step →** cue computed from DB ERC/DRC/export state), `Ctrl+K` Command Palette, `AddComponentHubPage` 3-step onboarding, and collapsible `AdvancedDrawer` sections.
- **Interactive 3D Orientation & S-Expression Linking (`v2.4`):** Inline Z-rotation (`0°/90°/180°/270°`) and `X/Y/Z` mm offset adjusters in `Model3DPreviewWidget` preview rotation live and write exact `(offset ...)` / `(rotate ...)` nodes into `.kicad_mod`.
- **Duplicate Component Guard & Pin ↔ Pad Remapper (`v2.4`):** Non-blocking duplicate detection against MPN / LCSC ID / symbol name before install, plus an interactive Step-3 Pin ↔ Pad Remapper table (`remap_symbol_pins`) to fix mismatched vendor pins (e.g., `A/K` → `1/2`).
- **Portable Sibling 3D Collection & Non-Blocking Worker (`v2.4`):** `COMPLETE_PORTABLE` automatically bundles/rewrites 3D models referenced by unused sibling `.kicad_mod` files kept in full custom `.pretty` libraries, alongside `CallableWorker` async analysis support.
- **Turnkey JLCPCB / PCBWay Assembly Outputs (`v2.4`):** `export_turnkey_assembly_files` generates `BOM_JLCPCB.csv` (`Comment,Designator,Footprint,LCSC Part #`) and `CPL_JLCPCB.csv` (`Designator,Mid X,Mid Y,Layer,Rotation`) with configurable package rotation-offset rules (`ROTATION_OFFSET_RULES`).

---

## 5. SQLite Database Schema & Migrations (`v1`–`v9`)

| Migration | Introduced Tables / Columns | Milestone |
|---|---|---|
| `v1` | `application_settings`, `projects`, `validation_reports` | Foundation (`v0.1`) |
| `v2` | `import_history`, `symbol_libraries`, `footprint_libraries`, `models_3d`, `datasheets`, `suppliers`, `components`, `component_tags`, `component_suppliers` | Component Manager (`v0.2`) |
| `v3` | `circuit_blocks`, `block_dependencies` | Circuit Blocks (`v0.3`) |
| `v4` | `calculation_records` | Engineering Calculator (`v0.4`) |
| `v5` | `bom_records`, `component_suppliers.taxes_shipping_included` | BOM Manager (`v0.5`–`v0.6`) |
| `v6` | `datasheet_pages`, `datasheets.page_count`, `datasheets.low_confidence` | AI & Datasheet Assistant (`v0.8`) |
| `v7` | `portable_exports`, `dependency_resolution_audit` | Portable Exporter (`v1.4`–`v2.0`) |
| `v8` | `lcsc_imports` | LCSC Importer (`v2.1.0`) |
| `v9` | `zip_imports` | Universal ZIP Importer (`v2.2.0`) |

---

## 6. Setup, Packaging & Test Verification

```powershell
# Setup (Windows 11 PowerShell)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install easyeda2kicad   # optional: online LCSC retrieval
python main.py

# Build standalone distribution
.\scripts\build_dist.ps1

# Run full automated suite (headless Qt)
$env:QT_QPA_PLATFORM="offscreen"
.\.venv\Scripts\python.exe -m pytest -v

# CI / no-KiCad subset
.\.venv\Scripts\python.exe -m pytest -m "not kicad" -v
```

- **Latest verified full test run (`v2.4.0`):** **`145 passed in 120.71s`** across **37 test files** (7 integration + 30 unit tests) with KiCad 10 CLI installed.
- **CI Workflow:** [ci.yml](.github/workflows/ci.yml) runs `pytest -m "not kicad" -v` automatically on Windows GitHub Actions runners on every push and pull request.
