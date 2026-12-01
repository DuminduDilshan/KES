# KES Developer Guide (v1.0)

## Architectural Boundaries

- **`application/`** — Qt main window, stylesheet themes, Pydantic JSON settings (`settings.json`), `QThreadPool` workers and `ApplicationContext`.
- **`modules/<name>/page.py`** — Pure PySide6 UI widgets; delegate all logic to `core/services/` and `integrations/`.
- **`core/services/`** — Business workflows: `library_importer`, `component_service`, `circuit_block_service`, `schematic_service`, `calculator_service`, `pcb_service`, `bom_service`, `ai_service`, `mechanical_service`, `manufacturing_service`.
- **`integrations/`** — KiCad 10 adapters: `kicad_cli`, `kicad_version`, `kicad_project`, `sexpr` (exact S-expression AST), `kicad_library_parser`, `library_tables`, `kicad_schematic`, `kicad_pcb`.
- **`database/`** — SQLAlchemy 2.0 ORM (`models.py`) + versioned transactional migrations (`v1`–`v6` in `database/migrations/__init__.py`) with automatic SQLite backup prior to schema upgrades.

## Adding a Database Migration

Append `(next_version, migration_fn)` to `MIGRATIONS` in `database/migrations/__init__.py`. Never edit an already-tagged migration.

## Building a Standalone Windows Executable

```powershell
.\scripts\build_dist.ps1
```

## Running Tests

```powershell
# Full suite (unit + Qt headless + real KiCad 10 CLI integration)
$env:QT_QPA_PLATFORM="offscreen"
.\.venv\Scripts\python.exe -m pytest -v

# Unit tests only (no KiCad installation required)
.\.venv\Scripts\python.exe -m pytest -m "not kicad" -v
```
