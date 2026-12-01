# KiCad Engineering Suite (KES)

Modular desktop engineering application that complements KiCad 10.
See [the full project specification](KiCad_Engineering_Suite_Full_Project_Document.md).

## Setup (Windows 11)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

## Tests

```powershell
python -m pytest            # all tests
python -m pytest -m "not kicad"   # skip tests needing a KiCad install
```

## Layout

| Folder | Purpose |
|---|---|
| `application/` | Main window, theme, settings, app context |
| `modules/` | Feature modules (incl. `project_dependency_manager/` Portable Exporter in v2.0) |
| `core/` | Paths, logging, exceptions, shared models/services |
| `integrations/` | All KiCad-specific code (CLI, project, libraries) |
| `database/` | SQLite / SQLAlchemy models and migrations |
| `tests/` | Unit and integration tests + fixtures |

## Safety principles

- Opening a project never modifies it.
- Every automated modification is preceded by a timestamped backup.
- KiCad ERC/DRC are run after relevant changes.
