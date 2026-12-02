# KiCad Engineering Suite (KES) — v2.4.0

Modular desktop engineering workspace complementing **KiCad 10** across **17 workflow-grouped modules**: guided **Add Component Hub** (LCSC, Universal ZIP & local libraries), **Portable Exporter**, **Component Library Manager**, **Circuit Blocks**, **Schematic & PCB Assistants**, **Engineering Calculators**, **BOM Manager**, **Manufacturing** (with turnkey JLCPCB/PCBWay BOM + CPL CSVs), **3D / Mechanical**, **AI Datasheet Assistant**, **Reports**, and **Settings**.

- **Full Project Reference:** [PROJECT_INFO.md](PROJECT_INFO.md)
- **Original Project Specification:** [KiCad_Engineering_Suite_Full_Project_Document.md](KiCad_Engineering_Suite_Full_Project_Document.md)
- **Module Guides & Architecture Docs:** [docs/architecture.md](docs/architecture.md), [docs/user_guide.md](docs/user_guide.md), [docs/developer_guide.md](docs/developer_guide.md), [docs/test_plan.md](docs/test_plan.md), [docs/KES_Project_Dependency_Manager_Portable_Exporter.md](docs/KES_Project_Dependency_Manager_Portable_Exporter.md)

---

## Highlights (17 Live Modules)

- **Flow-Managed Workspace (`v2.3`–`v2.4`):** Collapsible 5-stage sidebar (`Setup`, `Libraries & Parts`, `Design & Review`, `Build & Release`, `Utilities`), persistent top **Project Context Bar** (switcher, **Open in KiCad**, **Quick Backup**, Dark/Light toggle, live **Next Step →** button powered by ERC/DRC/Export DB state), **`Ctrl+K` Command Palette**, and **Guided Mode** with collapsible `AdvancedDrawer` panels.
- **Unified Add Component Hub + LCSC & Universal ZIP Importers (`v2.1`–`v2.4`):**
  - 3-step guided onboarding (`Select Source` → `Preview & Name` → `Review & Install`) writing to a unified `KES_Libraries/{Symbols,Footprints,3D_Models,Datasheets,Manifests}` layout so LCSC & vendor ZIP components coexist cleanly in shared libraries.
  - Archive security checks (CRC, traversal, symlink, ZIP bomb), `kicad-cli` legacy `.lib`/`.mod` upgrades, interactive shaded/wireframe **3D Orientation controls** (Z-rotation & X/Y/Z mm offsets saved into `.kicad_mod`), **Duplicate Component Guard**, and **Pin ↔ Pad Remapper** for mismatched vendor pins.
- **Portable Exporter (`v2.0`–`v2.4`):** 7-tier dependency resolution, **Include All** inventory option, automatic 3D collection for sibling footprints in custom `.pretty` folders, verified `${KIPRJMOD}` AST rewriting, isolated `KICAD_CONFIG_HOME` ERC/DRC validation, HTML/JSON/CSV reports, and deterministic `.zip` packaging.
- **Turnkey Manufacturing & Design Tools:** Grouped BOM + XLSX export, pre-flight gated Gerbers/drill/positions + **JLCPCB `BOM_JLCPCB.csv` / `CPL_JLCPCB.csv`** (with standard package rotation offsets), reusable hierarchical circuit blocks, hardware calculators, and page-cited PDF datasheet assistant.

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

Build standalone distribution:

```powershell
.\scripts\build_dist.ps1
```

---

## Running Tests & CI

The suite contains **37 test files** (**145 tests** verified passing on `v2.4.0`):

```powershell
# Run full suite headlessly on Windows:
$env:QT_QPA_PLATFORM="offscreen"
.\.venv\Scripts\python.exe -m pytest -v

# Skip tests requiring a local KiCad 10 installation:
.\.venv\Scripts\python.exe -m pytest -m "not kicad" -v
```

Automated headless CI is configured in [.github/workflows/ci.yml](.github/workflows/ci.yml).

---

## Repository Layout

| Folder / File | Purpose |
|---|---|
| `main.py` | Desktop GUI application entry point |
| `application/` | `KESMainWindow`, `ui_components.py` design system, `ApplicationContext`, themes & settings |
| `core/` | Paths (`KES_HOME` / `%APPDATA%\KES`), logging, exceptions, models & 10 core domain services |
| `integrations/` | All KiCad 10 & S-expression logic (`kicad-cli`, parsers, schematics, PCBs, `sym/fp-lib-table`, KiCad launcher) |
| `database/` | SQLAlchemy ORM models & ordered SQLite schema migrations (`v1`–`v9`) |
| `modules/` | Feature modules including `component_hub/`, `lcsc_importer/`, `universal_zip_importer/`, `project_dependency_manager/` |
| `docs/` | Architecture, user, developer, test plan & Portable Exporter documentation |
| `scripts/` | Build/packaging script ([build_dist.ps1](scripts/build_dist.ps1)) |
| `.github/workflows/` | GitHub Actions CI ([ci.yml](.github/workflows/ci.yml)) |
| `tests/` | 7 integration + 30 unit test files + KiCad fixture projects |

---

## Safety Principles

- **Non-destructive inspection:** Opening a KiCad project never modifies its files.
- **Backups & atomic rollback:** Project edits create timestamped backups; LCSC & ZIP installers stage, validate, and roll back automatically on failure.
- **Verified CAD outputs:** KiCad CLI syntax checks, ERC, and DRC verify library upgrades, schematic edits, manufacturing outputs, and standalone portable exports whenever KiCad 10 is present.
