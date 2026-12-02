"""Verified-only S-expression portable path rewriter & library-table generator (§8 & §18).

Rules:
- Operates exclusively inside ``export_root`` (never touches source project files).
- Rewrites a path ONLY after verifying the `${KIPRJMOD}/...` target file exists and is non-empty.
- Preserves all 3D `(offset ...)`, `(scale ...)`, `(rotate ...)` transform nodes verbatim.
- Updates both `.kicad_pcb` and `.pretty/*.kicad_mod` (and both `.kicad_sch` and `.kicad_sym`)
  so `Update PCB from Schematic (F8)` and Footprint/Symbol Editors stay 100% portable.
"""

from __future__ import annotations

from pathlib import Path

from core.exceptions import KESError
from integrations.library_tables import LibraryEntry
from integrations.sexpr import Quoted, find_children, head, parse_sexpr, serialize_sexpr, text_of
from modules.project_dependency_manager.models import PlannedPathRewrite


def _destination_verified(export_root: Path, portable_ref: str) -> bool:
    prefix = "${KIPRJMOD}/"
    if not portable_ref.startswith(prefix):
        return False
    rel = portable_ref[len(prefix) :]
    target = (export_root / rel).resolve()
    try:
        target.relative_to(export_root.resolve())
    except ValueError:
        return False
    return target.is_file() and target.stat().st_size > 0


def _rewrite_models_in_fp_node(
    fp_node: list,
    export_root: Path,
    model_map: dict[str, str],
    rel_file: str,
    applied: list[PlannedPathRewrite],
    unused_model_refs: set[str] | None = None,
) -> bool:
    changed = False
    unused = unused_model_refs or set()
    kept: list = []
    for item in fp_node:
        if isinstance(item, list) and head(item) == "model" and len(item) >= 2 and not isinstance(item[1], list):
            cur = text_of(item[1]).strip()
            if cur in unused:
                applied.append(
                    PlannedPathRewrite(
                        target_file=rel_file,
                        dependency_key=f"model_3d:{cur}",
                        original_ref=cur,
                        new_ref="(removed: marked unused)",
                    )
                )
                changed = True
                continue
            new_ref = model_map.get(cur)
            if new_ref and new_ref != cur and _destination_verified(export_root, new_ref):
                item[1] = Quoted(new_ref)
                applied.append(
                    PlannedPathRewrite(
                        target_file=rel_file,
                        dependency_key=f"model_3d:{cur}",
                        original_ref=cur,
                        new_ref=new_ref,
                    )
                )
                changed = True
        kept.append(item)
    if changed:
        fp_node[:] = kept
    return changed


def _rewrite_doc_props_in_sym_node(
    sym_node: list,
    export_root: Path,
    doc_map: dict[str, str],
    rel_file: str,
    applied: list[PlannedPathRewrite],
) -> bool:
    changed = False
    for prop in find_children(sym_node, "property"):
        if len(prop) < 3 or isinstance(prop[1], list) or isinstance(prop[2], list):
            continue
        key = text_of(prop[1])
        if key not in ("Datasheet", "Sim.Library", "Spice_Lib_File"):
            continue
        cur = text_of(prop[2]).strip()
        new_ref = doc_map.get(cur)
        if new_ref and new_ref != cur and _destination_verified(export_root, new_ref):
            prop[2] = Quoted(new_ref)
            dep_prefix = "datasheet" if key == "Datasheet" else "support"
            applied.append(
                PlannedPathRewrite(
                    target_file=rel_file,
                    dependency_key=f"{dep_prefix}:{cur}",
                    original_ref=cur,
                    new_ref=new_ref,
                )
            )
            changed = True
    return changed


def rewrite_portable_paths(
    export_root: Path,
    model_rewrites: dict[str, str],
    doc_rewrites: dict[str, str],
    unused_model_refs: set[str] | None = None,
) -> list[PlannedPathRewrite]:
    """Apply verified-only `${KIPRJMOD}` rewrites across staged schematics, PCBs & collected libraries."""
    applied: list[PlannedPathRewrite] = []

    # 1. Rewrite 3D model paths in staged `.kicad_pcb` files
    for pcb_file in sorted(export_root.glob("*.kicad_pcb")):
        tree = parse_sexpr(pcb_file.read_text(encoding="utf-8"))
        if head(tree) != "kicad_pcb":
            continue
        rel = pcb_file.relative_to(export_root).as_posix()
        dirty = False
        for fp in find_children(tree, "footprint"):
            if _rewrite_models_in_fp_node(fp, export_root, model_rewrites, rel, applied, unused_model_refs):
                dirty = True
        if dirty:
            pcb_file.write_text(serialize_sexpr(tree) + "\n", encoding="utf-8")

    # 2. Rewrite 3D model paths in collected `.pretty/*.kicad_mod` & any extra staged `.kicad_mod` files
    fp_lib_root = export_root / "Libraries" / "Footprints"
    for mod_file in sorted(export_root.rglob("*.kicad_mod")):
        in_collected_fp = fp_lib_root in mod_file.parents
        try:
            tree = parse_sexpr(mod_file.read_text(encoding="utf-8"))
        except (KESError, OSError, UnicodeDecodeError):
            if in_collected_fp:
                raise
            continue
        if head(tree) not in ("footprint", "module"):
            continue
        rel = mod_file.relative_to(export_root).as_posix()
        if _rewrite_models_in_fp_node(tree, export_root, model_rewrites, rel, applied, unused_model_refs):
            mod_file.write_text(serialize_sexpr(tree) + "\n", encoding="utf-8")

    # 3. Rewrite verified local datasheet/Spice paths in staged `.kicad_sch` & `.kicad_sym` files
    if doc_rewrites:
        for sch_file in sorted(export_root.rglob("*.kicad_sch")):
            tree = parse_sexpr(sch_file.read_text(encoding="utf-8"))
            if head(tree) != "kicad_sch":
                continue
            rel = sch_file.relative_to(export_root).as_posix()
            dirty = False
            for sym in find_children(tree, "symbol"):
                if _rewrite_doc_props_in_sym_node(sym, export_root, doc_rewrites, rel, applied):
                    dirty = True
            for lib_syms in find_children(tree, "lib_symbols"):
                for esym in find_children(lib_syms, "symbol"):
                    if _rewrite_doc_props_in_sym_node(esym, export_root, doc_rewrites, rel, applied):
                        dirty = True
            if dirty:
                sch_file.write_text(serialize_sexpr(tree) + "\n", encoding="utf-8")

        sym_lib_root = export_root / "Libraries" / "Symbols"
        for sym_file in sorted(export_root.rglob("*.kicad_sym")):
            in_collected_sym = sym_lib_root in sym_file.parents
            try:
                tree = parse_sexpr(sym_file.read_text(encoding="utf-8"))
            except (KESError, OSError, UnicodeDecodeError):
                if in_collected_sym:
                    raise
                continue
            if head(tree) != "kicad_symbol_lib":
                continue
            rel = sym_file.relative_to(export_root).as_posix()
            dirty = False
            for snode in find_children(tree, "symbol"):
                if _rewrite_doc_props_in_sym_node(snode, export_root, doc_rewrites, rel, applied):
                    dirty = True
            if dirty:
                sym_file.write_text(serialize_sexpr(tree) + "\n", encoding="utf-8")

    return applied


def write_portable_library_tables(
    export_root: Path,
    collected_sym_libs: dict[str, Path],
    collected_fp_dirs: dict[str, Path],
) -> tuple[Path, Path]:
    """Generate clean, self-contained `sym-lib-table` and `fp-lib-table` using `${KIPRJMOD}`."""
    sym_root: list = ["sym_lib_table", ["version", "7"]]
    for nick, path in sorted(collected_sym_libs.items()):
        if not path.is_file():
            raise KESError(f"Cannot register missing symbol library in portable table: {path}")
        rel = path.relative_to(export_root).as_posix()
        entry = LibraryEntry(
            name=nick,
            lib_type="KiCad",
            uri=f"${{KIPRJMOD}}/{rel}",
            descr=f"Portable project-local symbol library ({nick})",
        )
        sym_root.append(entry.to_node())

    fp_root: list = ["fp_lib_table", ["version", "7"]]
    for nick, path in sorted(collected_fp_dirs.items()):
        if not path.is_dir():
            raise KESError(f"Cannot register missing footprint library in portable table: {path}")
        rel = path.relative_to(export_root).as_posix()
        entry = LibraryEntry(
            name=nick,
            lib_type="KiCad",
            uri=f"${{KIPRJMOD}}/{rel}",
            descr=f"Portable project-local footprint library ({nick})",
        )
        fp_root.append(entry.to_node())

    sym_table_path = export_root / "sym-lib-table"
    fp_table_path = export_root / "fp-lib-table"

    sym_txt = serialize_sexpr(sym_root) + "\n"
    fp_txt = serialize_sexpr(fp_root) + "\n"
    # Parse-verify before writing
    parse_sexpr(sym_txt)
    parse_sexpr(fp_txt)
    sym_table_path.write_text(sym_txt, encoding="utf-8")
    fp_table_path.write_text(fp_txt, encoding="utf-8")
    return sym_table_path, fp_table_path
