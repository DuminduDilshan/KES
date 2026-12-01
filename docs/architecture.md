# KES Architecture Notes (v0.2)

## Layers

1. **`application/`** — Qt main window, themes, validated JSON settings, background workers and `ApplicationContext` (signals/state). Contains no KiCad file parsing or SQL.
2. **`modules/`** — One package per sidebar module (`dashboard`, `projects`, `component_manager`, `settings_page`, plus placeholders for v0.3–v0.9).
3. **`core/`** — `paths`, rotating logging, exception hierarchy, and business services (`library_importer`, `component_service`).
4. **`integrations/`** — All KiCad-specific logic: `kicad_cli`, `kicad_version`, `kicad_project`, `sexpr`, `kicad_library_parser`, `library_tables`.
5. **`database/`** — SQLite + SQLAlchemy 2.0 ORM with `PRAGMA foreign_keys=ON` and transactional versioned migrations (`v1` foundation, `v2` component manager) that back up the database before schema upgrades.

## Safety invariants

- `load_project()` is strictly read-only.
- `backup_project()` writes and verifies a timestamped ZIP before returning.
- `scan_source()` stages ZIP archives with path-traversal, symlink, file-count and byte-count checks, and skips executable/script files.
- `commit_import()` backs up `sym-lib-table` and `fp-lib-table`, verifies libraries with `kicad-cli` when available, and rolls back files, library tables and DB rows if any step fails.
