# KES Test Plan (v1.0)

| Suite | File | What is verified |
|---|---|---|
| Settings & Paths | `tests/unit/test_settings.py` | `KES_HOME` isolation, atomic JSON save/load, corrupt JSON fallback, recent-project dedup |
| Database & Migrations | `tests/unit/test_database.py` | Migrations v1–v6 idempotency, transactional rollback, SQLite FK enforcement, pre-migration DB backup |
| KiCad CLI & Projects | `tests/unit/test_kicad_integration.py` | CLI error/timeout handling, version detection, read-only `.kicad_pro` load, ZIP backup & path-traversal-safe restore |
| Real KiCad 10 Smoke | `tests/integration/test_kicad_real.py` | Live `kicad-cli` v10 version, ERC and DRC |
| Foundation UI (v0.1) | `tests/unit/test_ui_v01.py` | All 13 module pages, sidebar filter, theme persistence, v0.1 completion workflow |
| Component Manager (v0.2) | `tests/unit/test_component_manager.py`, `tests/integration/test_esp32s3_v02.py` | S-expr round-trip, `(extends ...)` safe inheritance, KiCad 10 `(type "Table")` preservation, ZIP traversal/symlink/limit rejection, rollback on table conflict, real `ESP32-S3-WROOM-1` import + SVG preview + ERC/DRC |
| Circuit Blocks (v0.3) | `tests/unit/test_circuit_blocks.py` | Block packaging, double insertion with `R1 -> R2` conflict rename, real KiCad hierarchical ERC |
| Schematic Assistant (v0.4) | `tests/unit/test_schematic_assistant.py` | Missing-footprint & `R?` detection, backed-up annotation, byte-exact undo, grouped ERC |
| Calculators (v0.5) | `tests/unit/test_calculators.py` | Hand-calculated checks across all 8 calculators, invalid-input rejection, IPC-2221 layer comparison, saved history |
| PCB Assistant (v0.6) | `tests/unit/test_pcb_assistant.py` | `Edge.Cuts` dimensions, layer extraction, real DRC unrouted-net detection, byte-exact board preservation |
| BOM Manager (v0.7) | `tests/unit/test_bom_manager.py` | Natural ref grouping, DNP/power exclusion, MPN inconsistency warnings, dated pricing, CSV & XLSX readback |
| AI & Datasheets (v0.8) | `tests/unit/test_ai_assistant.py` | Multi-page PDF ingestion, exact `[p. N]` citations, scanned-PDF warning, consent & approval gates |
| 3D & Manufacturing (v0.9) | `tests/unit/test_manufacturing_v09.py` | Mounting-hole/connector/VRML audit, full Gerbers/drills/positions/BOM/STEP/ZIP generation, pre-flight DRC blocking |
| Integrated Release (v1.0) | `tests/integration/test_v10_release.py` | Zero placeholder pages, new-project creation, full end-to-end project lifecycle & backup restore |
