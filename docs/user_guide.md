# KES User Guide (v2.0)

## Launching KES

```powershell
.\.venv\Scripts\Activate.ps1
python main.py
```

Keyboard shortcuts:
- `Ctrl+O` — Open a `.kicad_pro` project
- `Ctrl+K` — Filter sidebar modules

## Typical Engineering Workflow

1. **Dashboard / Projects** — Create a new KiCad project or open an existing `.kicad_pro` (strictly read-only on open). Create manual timestamped ZIP backups or launch KiCad directly.
1b. **Portable Exporter (KES v2.0)** — Open any `.kicad_pro`, standalone `.kicad_sch`/`.kicad_pcb`, folder or `.zip`; inspect all used symbols, footprints, 3D models, datasheets and available libraries; resolve missing/ambiguous items with pad-geometry checks; and export a **100% editable standalone KiCad project** (`Libraries/Symbols/*.kicad_sym`, `Libraries/Footprints/*.pretty`, `Libraries/3D_Models/`, `${KIPRJMOD}` `sym-lib-table` & `fp-lib-table`, HTML/JSON/CSV reports & `export_manifest.json`) verified inside an isolated clean KiCad environment.
2. **Components** — Click **Import Library...**, select a `.zip` or folder, review discovered symbols, footprints, 3D models, warnings and duplicates, choose project-portable (`${KIPRJMOD}/...`) or global registration, and confirm. Search by MPN, manufacturer, package, supplier PN or tags, preview symbol/footprint SVGs, and run structural verification checks.
3. **Circuit Blocks** — Package verified schematic sections with voltage/current limits and library dependencies, and insert them into any project as native KiCad hierarchical sheets with automatic reference-conflict resolution and before/after ERC comparison.
4. **Schematic Assistant** — Review missing footprints and unannotated references, auto-annotate (backed up with one-click Undo), inspect symbol pin electrical types, and run grouped ERC diagnostics.
5. **Engineering Calculator** — Run voltage divider (with worst-case resistor tolerances), LED resistor, LDO thermal, MOSFET loss/gate-drive, buck estimator, IPC-2221 external/internal trace width, RC timing and battery runtime calculations, and save results.
6. **PCB Assistant** — Inspect board dimensions, copper layers, footprints and functional groups, run KiCad DRC + unrouted-net checks without modifying the board, and walk through the layout checklist.
7. **BOM Manager** — Extract grouped multi-sheet BOMs, detect missing MPNs/footprints and inconsistent MPNs, attach source-dated supplier quotes, and export `.csv` and `.xlsx`.
8. **AI & Datasheet Assistant** — Ingest PDF datasheets offline with `[Title, p. N]` page citations and generate approval-gated circuit proposals grounded in imported symbols.
9. **3D / Mechanical & Manufacturing** — Audit 3D model coverage, mounting holes and connectors, export STEP, and run pre-flight ERC/DRC before generating verified Gerbers, Excellon drills, MM centroid positions, BOM, fabrication notes and a release ZIP.
10. **Reports** — Inspect every ERC, DRC, manufacturing export and backup record, and restore any backup ZIP into an empty folder.
