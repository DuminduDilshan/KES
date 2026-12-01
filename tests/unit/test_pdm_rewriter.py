"""Step 6 (v1.6) unit tests: verified AST path rewriting, transform preservation & refusal on missing targets."""

from __future__ import annotations

from integrations.library_tables import read_library_table
from modules.project_dependency_manager.analyzers.pcb_analyzer import analyze_pcb
from modules.project_dependency_manager.analyzers.project_analyzer import discover_project
from modules.project_dependency_manager.exporters.portable_path_rewriter import (
    rewrite_portable_paths,
    write_portable_library_tables,
)


def test_rewrites_only_verified_targets_and_preserves_3d_transforms(tmp_path):
    exp = tmp_path / "portable"
    (exp / "Libraries" / "3D_Models").mkdir(parents=True)
    (exp / "Libraries" / "Footprints" / "Custom.pretty").mkdir(parents=True)
    (exp / "Libraries" / "Symbols").mkdir(parents=True)
    (exp / "Datasheets").mkdir(parents=True)

    # Real collected 3D model + datasheet exist; "C:/Missing/nope.step" does NOT exist!
    (exp / "Libraries" / "3D_Models" / "ESP32.step").write_text("ISO-10303-21;", encoding="utf-8")
    (exp / "Datasheets" / "esp32.pdf").write_bytes(b"%PDF-1.4")
    sym_lib = exp / "Libraries" / "Symbols" / "Custom.kicad_sym"
    sym_lib.write_text('(kicad_symbol_lib (version 20231120) (generator "kes"))\n', encoding="utf-8")

    mod_file = exp / "Libraries" / "Footprints" / "Custom.pretty" / "ESP32.kicad_mod"
    mod_file.write_text(
        """(footprint "ESP32"
\t(layer "F.Cu")
\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))
\t(model "C:/OldMachine/ESP32.step"
\t\t(offset (xyz 1.25 -3.5 0.4))
\t\t(scale (xyz 1 1 1))
\t\t(rotate (xyz 0 0 180))
\t)
)
""",
        encoding="utf-8",
    )

    (exp / "board.kicad_pro").write_text('{"meta": {"version": 3}}\n', encoding="utf-8")
    (exp / "board.kicad_sch").write_text(
        """(kicad_sch
\t(version 20231120)
\t(uuid "11111111-1111-4111-8111-111111111111")
\t(symbol
\t\t(lib_id "Custom:ESP32")
\t\t(at 100 100 0)
\t\t(property "Reference" "U1" (at 0 0 0))
\t\t(property "Datasheet" "C:/OldDocs/esp32.pdf" (at 0 0 0))
\t)
)
""",
        encoding="utf-8",
    )
    (exp / "board.kicad_pcb").write_text(
        """(kicad_pcb
\t(version 20240108)
\t(footprint "Custom:ESP32"
\t\t(layer "F.Cu")
\t\t(at 100 100)
\t\t(property "Reference" "U1" (at 0 0 0) (layer "F.SilkS"))
\t\t(model "C:/OldMachine/ESP32.step"
\t\t\t(offset (xyz 1.25 -3.5 0.4))
\t\t\t(scale (xyz 1 1 1))
\t\t\t(rotate (xyz 0 0 180))
\t\t)
\t\t(model "C:/Missing/nope.step"
\t\t\t(offset (xyz 0 0 0))
\t\t\t(scale (xyz 1 1 1))
\t\t\t(rotate (xyz 0 0 0))
\t\t)
\t)
)
""",
        encoding="utf-8",
    )

    rewrites = rewrite_portable_paths(
        exp,
        model_rewrites={
            "C:/OldMachine/ESP32.step": "${KIPRJMOD}/Libraries/3D_Models/ESP32.step",
            "C:/Missing/nope.step": "${KIPRJMOD}/Libraries/3D_Models/nope.step",  # target missing -> MUST NOT rewrite!
        },
        doc_rewrites={"C:/OldDocs/esp32.pdf": "${KIPRJMOD}/Datasheets/esp32.pdf"},
    )

    assert len(rewrites) == 3  # pcb model + .kicad_mod model + sch datasheet (missing model refused!)
    pcb_after = analyze_pcb(discover_project(exp / "board.kicad_pro"))
    models = pcb_after.footprints[0].models
    assert models[0].path == "${KIPRJMOD}/Libraries/3D_Models/ESP32.step"
    assert models[0].transform.offset == (1.25, -3.5, 0.4)
    assert models[0].transform.rotate == (0.0, 0.0, 180.0)
    assert models[1].path == "C:/Missing/nope.step"  # untouched because destination did not exist!
    assert "${KIPRJMOD}/Libraries/3D_Models/ESP32.step" in mod_file.read_text(encoding="utf-8")

    sym_tbl, fp_tbl = write_portable_library_tables(
        exp, {"Custom": sym_lib}, {"Custom": mod_file.parent}
    )
    _, s_entries = read_library_table(sym_tbl, "sym")
    _, f_entries = read_library_table(fp_tbl, "fp")
    assert s_entries[0].uri == "${KIPRJMOD}/Libraries/Symbols/Custom.kicad_sym"
    assert f_entries[0].uri == "${KIPRJMOD}/Libraries/Footprints/Custom.pretty"
