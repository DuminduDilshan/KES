# KiCad Engineering Suite (KES) — v2.2.0

Modular desktop engineering workspace that complements **KiCad 10** with unified library importing (**Universal ZIP** & **LCSC / EasyEDA**), a **100% editable Portable Exporter**, **Component Library Manager**, **Circuit Blocks**, **Schematic & PCB Assistants**, **Engineering Calculators**, **BOM Manager**, **AI Datasheet Assistant**, **3D/Mechanical checks**, **Manufacturing outputs**, and **Reports & Backup/Restore**.

- **Full Project Reference:** [PROJECT_INFO.md](PROJECT_INFO.md)
- **Original Project Specification:** [KiCad_Engineering_Suite_Full_Project_Document.md](KiCad_Engineering_Suite_Full_Project_Document.md)
- **Module Guides & Architecture Docs:** [docs/architecture.md](docs/architecture.md), [docs/user_guide.md](docs/user_guide.md), [docs/developer_guide.md](docs/developer_guide.md), [docs/test_plan.md](docs/test_plan.md), [docs/KES_Project_Dependency_Manager_Portable_Exporter.md](docs/KES_Project_Dependency_Manager_Portable_Exporter.md)

---

## Highlights (16 Live Modules)

- **Universal ZIP Component Importer (`v2.2.0`)** — Provider-independent component `.zip` importer (SnapEDA, Ultra Librarian, vendor CAD) with archive security checks (CRC, traversal, symlink, ZIP bomb), content-signature format detection, legacy KiCad `.lib`/`.mod` conversion via `kicad-cli`, 4-way compatibility reporting, multi-symbol/footprint/3D/datasheet selection & live SVG + 3D previews, template-based naming (`{orig}/{mpn}/{mfr}/{pkg}/{zip}/{prefix}`), atomic installation with rollback, JSON manifests, Bulk ZIP import, and Import History (`zip_imports`).
- **LCSC Component Importer (`v2.1.0`)** — Isolated `easyeda2kicad` retrieval by LCSC part number, interactive shaded/wireframe 3D preview + Symbol/Footprint SVG previews, editable naming presets, pin/pad parity checks, and atomic project-local (`KES_Libraries/`) or global (`${KES_3D_MODELS}`) installation.
- **Portable Exporter (`v2.0` / `v2.0.1`)** — Analyzes schematic, PCB, symbol, footprint, 3D model, and datasheet dependencies across 7 resolution tiers, supports **Include All** custom inventory packaging, rewrites `${KIPRJMOD}` links cleanly with preserved 3D transforms, validates exported projects in an isolated `KICAD_CONFIG_HOME` environment with `kicad-cli`, and builds deterministic standalone `.zip` bundles + HTML/JSON/CSV audit reports.
- **Complete Design & Manufacturing Workspace** — **Dashboard**, **Projects**, **Components** (`Import Library...`, `Import from LCSC...`, `Import from ZIP...`), **Circuit Blocks**, **Schematic Assistant**, **PCB Assistant**, **Engineering Calculator**, **BOM Manager** (with `.xlsx` export), **AI Assistant** (PDF datasheet citations & approval gates), **3D / Mechanical**, **Manufacturing** (pre-flight ERC/DRC + Gerbers/drill/pos release bundles), **Reports**, and **Settings**.

---

## Setup (Windows 11 PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
# Optional CLI for live online EasyEDA/LCSC retrieval:
pip install easyeda2kicad
python main.py
```

Build a standalone distribution:

```powershell
.\scripts\build_dist.ps1
```

---

## Running Tests

The test suite comprises **35 test files** (**6 integration** + **29 unit**, **136 tests** verified passing on `v2.2.0`):

```powershell
# Run the full suite headlessly on Windows:
$env:QT_QPA_PLATFORM="offscreen"
.\.venv\Scripts\python.exe -m pytest -v

# Skip tests requiring a local KiCad 10 installation:
.\.venv\Scripts\python.exe -m pytest -m "not kicad" -v
```

---

## Repository Layout

| Folder / File | Purpose |
|---|---|
| `main.py` | Desktop GUI application entry point |
| `application/` | `KESMainWindow` (16 modules), `ApplicationContext`, theme, settings & UI helpers |
| `core/` | Paths (`KES_HOME` / `%APPDATA%\KES`), logging, exceptions, models & 10 core domain services |
| `integrations/` | All KiCad 10 & S-expression logic (`kicad-cli`, parsers, schematics, PCBs, `sym/fp-lib-table`) |
| `database/` | SQLAlchemy ORM models & ordered SQLite schema migrations (`v1`–`v9`) |
| `modules/` | Feature UIs & pipelines, including `project_dependency_manager/`, `lcsc_importer/`, and `universal_zip_importer/` |
| `docs/` | Architecture, user, developer, test plan & Portable Exporter documentation |
| `scripts/` | Build/packaging script ([build_dist.ps1](scripts/build_dist.ps1)) |
| `tests/` | Unit & integration test suites + KiCad fixture projects |

---

## Safety Principles

- **Non-destructive inspection:** Opening a KiCad project never modifies its files.
- **Backups & atomic rollback:** Project edits create timestamped backups; LCSC & ZIP installers stage, validate, and roll back automatically on failure.
- **Verified CAD outputs:** KiCad CLI syntax checks, ERC, and DRC verify library upgrades, schematic edits, and standalone portable exports whenever KiCad 10 is present.
