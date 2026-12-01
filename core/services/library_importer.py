"""Safe component library import workflow (spec §8.3, §8.4, §8.9, §8.11).

Two-stage design:
1. :func:`scan_source` validates and stages a ZIP or folder, scans files,
   parses metadata, associates symbol/footprint/3D/datasheet and detects
   duplicates — without touching the destination, database or library tables.
2. :func:`commit_import` copies files, updates library tables (after backup),
   verifies with KiCad CLI when available, and commits database records. Any
   failure rolls back copied files, library tables and database changes.
"""

from __future__ import annotations

import re
import shutil
import stat
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

from sqlalchemy import select

from core import paths
from core.exceptions import ImportSecurityError, KESError, ParseError
from core.logging_config import get_logger
from database.database import Database
from database.models import (
    Component,
    ComponentSupplier,
    ComponentTag,
    Datasheet,
    FootprintLibrary,
    ImportHistory,
    Model3D,
    Supplier,
    SymbolLibrary,
)
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_library_parser import (
    ParsedFootprint,
    ParsedSymbol,
    parse_footprint_file,
    parse_symbol_library,
)
from integrations.library_tables import (
    FILE_NAME,
    LibraryEntry,
    global_kicad_config_dir,
    register_libraries,
    restore_table_backup,
    uri_for_project,
)

log = get_logger("library_importer")

MAX_ARCHIVE_FILES = 5_000
MAX_ARCHIVE_BYTES = 500 * 1024 * 1024  # 500 MB
DANGEROUS_EXTS = {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".dll", ".scr", ".py"}
MODEL_EXTS = {".step", ".stp", ".wrl"}

ImportScope = Literal["project", "global"]


@dataclass
class CandidateComponent:
    part_number: str
    manufacturer: str
    description: str
    package: str
    symbol_lib_nickname: str
    symbol: ParsedSymbol | None
    footprint_lib_nickname: str
    footprint: ParsedFootprint | None
    model_file: Path | None
    datasheet_file: Path | None
    datasheet_url: str
    supplier: str = ""
    supplier_part_number: str = ""
    tags: list[str] = field(default_factory=list)
    duplicate_in_db: bool = False


@dataclass
class ImportPreview:
    source: Path
    bundle_name: str
    staging_root: Path  # cleaned up by cleanup_staging() when source was a ZIP
    owns_staging: bool
    symbol_libs: dict[str, Path] = field(default_factory=dict)  # nickname -> .kicad_sym
    footprint_dirs: dict[str, Path] = field(default_factory=dict)  # nickname -> dir with .kicad_mod
    loose_footprints: list[Path] = field(default_factory=list)
    models_3d: list[Path] = field(default_factory=list)
    datasheets: list[Path] = field(default_factory=list)
    candidates: list[CandidateComponent] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)

    def cleanup(self) -> None:
        if self.owns_staging and self.staging_root.exists():
            shutil.rmtree(self.staging_root, ignore_errors=True)


@dataclass
class ImportResult:
    destination: Path
    imported_components: int
    registered_sym_libs: list[str]
    registered_fp_libs: list[str]
    warnings: list[str]


def _sanitize_name(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw.strip()).strip("._")
    return cleaned or "imported_lib"


def _is_safe_member_name(name: str) -> bool:
    if not name or "\\" in name.replace("\\", "/") and ":" in name:
        return False
    norm = name.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        return False
    parts = PurePosixPath(norm).parts
    return ".." not in parts


def safe_extract_zip(
    archive: Path,
    dest_dir: Path,
    max_files: int = MAX_ARCHIVE_FILES,
    max_bytes: int = MAX_ARCHIVE_BYTES,
) -> list[str]:
    """Validate and extract ``archive`` into ``dest_dir``. Never executes anything."""
    warnings: list[str] = []
    if not zipfile.is_zipfile(archive):
        raise ImportSecurityError(f"Not a valid ZIP archive: {archive}")

    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    total_written = 0

    with zipfile.ZipFile(archive, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise ImportSecurityError(
                f"Archive contains {len(infos)} entries, exceeding limit of {max_files}"
            )
        declared = sum(max(i.file_size, 0) for i in infos)
        if declared > max_bytes:
            raise ImportSecurityError(
                f"Archive uncompressed size ({declared} B) exceeds limit of {max_bytes} B"
            )

        for info in infos:
            if not _is_safe_member_name(info.filename):
                raise ImportSecurityError(f"Unsafe path in archive: {info.filename!r}")
            # Reject POSIX symlinks stored in ZIP external attributes.
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ImportSecurityError(f"Symbolic link rejected in archive: {info.filename!r}")

            rel = Path(*PurePosixPath(info.filename.replace("\\", "/")).parts)
            target = (dest_root / rel).resolve()
            if dest_root != target and dest_root not in target.parents:
                raise ImportSecurityError(f"Path escapes staging area: {info.filename!r}")

            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue

            if target.suffix.lower() in DANGEROUS_EXTS:
                warnings.append(f"Skipped executable/script file in archive: {info.filename}")
                continue

            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as out:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    total_written += len(chunk)
                    if total_written > max_bytes:
                        raise ImportSecurityError("Archive exceeded maximum extracted byte limit")
                    out.write(chunk)
    return warnings


def _associate(
    bundle: str,
    sym_libs: dict[str, list[ParsedSymbol]],
    fp_by_lib: dict[str, list[ParsedFootprint]],
    models: list[Path],
    datasheets: list[Path],
) -> tuple[list[CandidateComponent], list[str]]:
    warnings: list[str] = []
    all_fps: list[tuple[str, ParsedFootprint]] = [
        (lib, fp) for lib, fps in fp_by_lib.items() for fp in fps
    ]
    fp_exact = {(lib.lower(), fp.name.lower()): (lib, fp) for lib, fp in all_fps}
    fp_by_name: dict[str, list[tuple[str, ParsedFootprint]]] = {}
    for lib, fp in all_fps:
        fp_by_name.setdefault(fp.name.lower(), []).append((lib, fp))

    models_by_name = {m.name.lower(): m for m in models}
    models_by_stem = {m.stem.lower(): m for m in models}
    pdfs_by_stem = {d.stem.lower(): d for d in datasheets}

    def match_model(fp: ParsedFootprint | None, fallback_stem: str) -> Path | None:
        if fp:
            for ref in fp.models:
                base = Path(ref.replace("\\", "/")).name.lower()
                if base in models_by_name:
                    return models_by_name[base]
                stem = Path(base).stem.lower()
                if stem in models_by_stem:
                    return models_by_stem[stem]
            if fp.name.lower() in models_by_stem:
                return models_by_stem[fp.name.lower()]
        if fallback_stem.lower() in models_by_stem:
            return models_by_stem[fallback_stem.lower()]
        if len(models) == 1 and sum(len(v) for v in sym_libs.values()) <= 1 and len(all_fps) <= 1:
            return models[0]
        return None

    def match_datasheet(sym: ParsedSymbol | None, stem: str) -> Path | None:
        if sym and sym.datasheet and not sym.datasheet.lower().startswith(("http://", "https://")):
            ds_name = Path(sym.datasheet.replace("\\", "/")).stem.lower()
            if ds_name in pdfs_by_stem:
                return pdfs_by_stem[ds_name]
        if stem.lower() in pdfs_by_stem:
            return pdfs_by_stem[stem.lower()]
        if len(datasheets) == 1:
            return datasheets[0]
        return None

    used_fps: set[Path] = set()
    candidates: list[CandidateComponent] = []

    for sym_nick, symbols in sym_libs.items():
        for sym in symbols:
            matched_fp_lib = ""
            matched_fp: ParsedFootprint | None = None
            fp_ref = sym.footprint.strip()
            if ":" in fp_ref:
                want_lib, want_fp = fp_ref.split(":", 1)
                hit = fp_exact.get((want_lib.lower(), want_fp.lower()))
                if hit:
                    matched_fp_lib, matched_fp = hit
                elif want_fp.lower() in fp_by_name:
                    matched_fp_lib, matched_fp = fp_by_name[want_fp.lower()][0]
            elif fp_ref and fp_ref.lower() in fp_by_name:
                matched_fp_lib, matched_fp = fp_by_name[fp_ref.lower()][0]
            elif sym.name.lower() in fp_by_name:
                matched_fp_lib, matched_fp = fp_by_name[sym.name.lower()][0]
            elif len(all_fps) == 1 and sum(len(v) for v in sym_libs.values()) == 1:
                matched_fp_lib, matched_fp = all_fps[0]

            if matched_fp:
                used_fps.add(matched_fp.file_path)
            elif fp_ref:
                warnings.append(f"Symbol '{sym.name}' references footprint '{fp_ref}' (not in bundle)")
            else:
                warnings.append(f"Symbol '{sym.name}' has no footprint assigned")

            mdl = match_model(matched_fp, sym.name)
            ds_file = match_datasheet(sym, sym.part_number or sym.name)
            ds_url = sym.datasheet if sym.datasheet.lower().startswith(("http://", "https://")) else ""
            tags = [t for t in re.split(r"[\s,;]+", sym.keywords) if t]

            candidates.append(
                CandidateComponent(
                    part_number=sym.part_number or sym.name,
                    manufacturer=sym.manufacturer,
                    description=sym.description or (matched_fp.description if matched_fp else ""),
                    package=sym.package or (matched_fp.name if matched_fp else ""),
                    symbol_lib_nickname=sym_nick,
                    symbol=sym,
                    footprint_lib_nickname=matched_fp_lib,
                    footprint=matched_fp,
                    model_file=mdl,
                    datasheet_file=ds_file,
                    datasheet_url=ds_url,
                    supplier=sym.supplier,
                    supplier_part_number=sym.supplier_part_number,
                    tags=tags,
                )
            )

    # Footprint-only imports (e.g. mechanical parts / connectors without a symbol)
    for fp_nick, fp in all_fps:
        if fp.file_path in used_fps:
            continue
        mdl = match_model(fp, fp.name)
        ds_file = match_datasheet(None, fp.name)
        tags = [t for t in re.split(r"[\s,;]+", fp.tags) if t]
        candidates.append(
            CandidateComponent(
                part_number=fp.properties.get("Value") or fp.name,
                manufacturer="",
                description=fp.description,
                package=fp.name,
                symbol_lib_nickname="",
                symbol=None,
                footprint_lib_nickname=fp_nick,
                footprint=fp,
                model_file=mdl,
                datasheet_file=ds_file,
                datasheet_url="",
                tags=tags,
            )
        )

    return candidates, warnings


def scan_source(source: str | Path, db: Database | None = None) -> ImportPreview:
    src = Path(source)
    if not src.exists():
        raise ImportSecurityError(f"Import source does not exist: {src}")

    bundle = _sanitize_name(src.stem if src.is_file() else src.name)
    if src.is_file():
        if src.suffix.lower() != ".zip":
            raise ImportSecurityError(f"Unsupported archive format (expected .zip or folder): {src}")
        staging = paths.staging_dir() / f"{bundle}_{uuid.uuid4().hex[:8]}"
        try:
            warnings = safe_extract_zip(src, staging)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        owns = True
    else:
        staging = src
        warnings = []
        owns = False

    preview = ImportPreview(
        source=src.resolve(),
        bundle_name=bundle,
        staging_root=staging,
        owns_staging=owns,
        warnings=warnings,
    )

    parsed_syms: dict[str, list[ParsedSymbol]] = {}
    parsed_fps: dict[str, list[ParsedFootprint]] = {}

    for f in sorted(staging.rglob("*")):
        if not f.is_file():
            continue
        ext = f.suffix.lower()
        if ext in DANGEROUS_EXTS:
            preview.warnings.append(f"Ignored executable/script file: {f.name}")
        elif ext == ".kicad_sym":
            nick = _sanitize_name(f.stem)
            base = nick
            idx = 2
            while nick in preview.symbol_libs:
                nick = f"{base}_{idx}"
                idx += 1
            try:
                syms = parse_symbol_library(f)
            except ParseError as exc:
                preview.warnings.append(str(exc))
                continue
            preview.symbol_libs[nick] = f
            parsed_syms[nick] = syms
        elif ext == ".kicad_mod":
            try:
                fp = parse_footprint_file(f)
            except ParseError as exc:
                preview.warnings.append(str(exc))
                continue
            if f.parent.suffix.lower() == ".pretty":
                nick = _sanitize_name(f.parent.stem)
                preview.footprint_dirs.setdefault(nick, f.parent)
            else:
                nick = bundle
                preview.loose_footprints.append(f)
            parsed_fps.setdefault(nick, []).append(fp)
        elif ext in MODEL_EXTS:
            preview.models_3d.append(f)
        elif ext == ".pdf":
            preview.datasheets.append(f)

    if not preview.symbol_libs and not parsed_fps and not preview.models_3d:
        preview.warnings.append("No KiCad symbols, footprints or 3D models were found.")

    cands, assoc_warnings = _associate(
        bundle, parsed_syms, parsed_fps, preview.models_3d, preview.datasheets
    )
    preview.candidates = cands
    preview.warnings.extend(assoc_warnings)

    if db is not None:
        with db.session() as s:
            existing_pns = set(s.execute(select(Component.part_number)).scalars().all())
            existing_sym = set(s.execute(select(SymbolLibrary.nickname)).scalars().all())
            existing_fp = set(s.execute(select(FootprintLibrary.nickname)).scalars().all())
        for c in preview.candidates:
            if c.part_number in existing_pns:
                c.duplicate_in_db = True
                preview.duplicates.append(f"Component part number already in database: {c.part_number}")
        for n in preview.symbol_libs:
            if n in existing_sym:
                preview.duplicates.append(f"Symbol library nickname already registered: {n}")
        for n in set(parsed_fps.keys()):
            if n in existing_fp:
                preview.duplicates.append(f"Footprint library nickname already registered: {n}")

    return preview


def commit_import(
    preview: ImportPreview,
    db: Database,
    scope: ImportScope = "global",
    project_dir: Path | None = None,
    dest_root: Path | None = None,
    cli: KiCadCLI | None = None,
    kicad_config_dir: Path | None = None,
    skip_duplicate_components: bool = True,
) -> ImportResult:
    """Copy staged libraries, register tables and record components atomically."""
    if scope == "project" and project_dir is None:
        raise KESError("project_dir is required for project-scoped library registration")

    if dest_root is None:
        base = (project_dir / "libraries") if scope == "project" and project_dir else paths.library_dir()
        dest_root = base / preview.bundle_name

    if dest_root.exists() and any(dest_root.iterdir()):
        raise KESError(
            f"Destination library folder already exists and is non-empty: {dest_root}. "
            "Choose another destination or rename the bundle."
        )

    table_dir = project_dir if scope == "project" and project_dir else (kicad_config_dir or global_kicad_config_dir())
    sym_table = table_dir / FILE_NAME["sym"]
    fp_table = table_dir / FILE_NAME["fp"]

    sym_backup: Path | None = None
    fp_backup: Path | None = None
    sym_touched = False
    fp_touched = False
    created_dest = not dest_root.exists()
    warnings = list(preview.warnings)

    try:
        dest_root.mkdir(parents=True, exist_ok=True)

        # 1. Copy symbol libraries
        copied_sym: dict[str, Path] = {}
        for nick, src_file in preview.symbol_libs.items():
            out = dest_root / "symbols" / f"{nick}.kicad_sym"
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, out)
            copied_sym[nick] = out

        # 2. Copy footprint libraries (.pretty directories + loose .kicad_mod)
        copied_fp: dict[str, Path] = {}
        for nick, src_dir in preview.footprint_dirs.items():
            out_dir = dest_root / "footprints" / f"{nick}.pretty"
            shutil.copytree(src_dir, out_dir)
            copied_fp[nick] = out_dir
        if preview.loose_footprints:
            out_dir = dest_root / "footprints" / f"{preview.bundle_name}.pretty"
            out_dir.mkdir(parents=True, exist_ok=True)
            for mod in preview.loose_footprints:
                shutil.copy2(mod, out_dir / mod.name)
            copied_fp[preview.bundle_name] = out_dir

        # 3. Copy 3D models & datasheets
        copied_models: dict[Path, Path] = {}
        if preview.models_3d:
            mdir = dest_root / "3dmodels"
            mdir.mkdir(parents=True, exist_ok=True)
            for m in preview.models_3d:
                out = mdir / m.name
                shutil.copy2(m, out)
                copied_models[m] = out

        copied_pdfs: dict[Path, Path] = {}
        if preview.datasheets:
            ddir = dest_root / "datasheets"
            ddir.mkdir(parents=True, exist_ok=True)
            for d in preview.datasheets:
                out = ddir / d.name
                shutil.copy2(d, out)
                copied_pdfs[d] = out

        # 4. Verify copied libraries with KiCad CLI when available
        if cli is not None:
            verify_dir = paths.staging_dir() / f"verify_{uuid.uuid4().hex[:8]}"
            try:
                for nick, lib_file in copied_sym.items():
                    res = cli.export_symbol_svg(lib_file, verify_dir / f"s_{nick}")
                    if not res.ok:
                        raise KESError(f"KiCad rejected symbol library '{nick}': {res.stderr.strip()}")
                for nick, fp_dir in copied_fp.items():
                    res = cli.export_footprint_svg(fp_dir, verify_dir / f"f_{nick}")
                    if not res.ok:
                        raise KESError(f"KiCad rejected footprint library '{nick}': {res.stderr.strip()}")
            finally:
                shutil.rmtree(verify_dir, ignore_errors=True)

        # 5. Register in KiCad library tables
        def _uri(target: Path) -> str:
            if scope == "project" and project_dir:
                return uri_for_project(target, project_dir)
            return target.resolve().as_posix()

        added_sym: list[LibraryEntry] = []
        if copied_sym:
            entries = [
                LibraryEntry(nick, "KiCad", _uri(p), descr=f"Imported by KES from {preview.source.name}")
                for nick, p in copied_sym.items()
            ]
            added_sym, sym_backup = register_libraries(sym_table, "sym", entries)
            sym_touched = True

        added_fp: list[LibraryEntry] = []
        if copied_fp:
            entries = [
                LibraryEntry(nick, "KiCad", _uri(p), descr=f"Imported by KES from {preview.source.name}")
                for nick, p in copied_fp.items()
            ]
            added_fp, fp_backup = register_libraries(fp_table, "fp", entries)
            fp_touched = True

        # 6. Persist metadata in a single DB transaction
        imported_count = 0
        with db.session() as s:
            hist = ImportHistory(
                source_path=str(preview.source),
                destination_path=str(dest_root),
                scope=scope,
                status="ok",
                summary=f"{len(preview.candidates)} candidate(s)",
            )
            s.add(hist)
            s.flush()

            sym_rows: dict[str, SymbolLibrary] = {}
            for nick, p in copied_sym.items():
                cnt = sum(1 for c in preview.candidates if c.symbol_lib_nickname == nick)
                row = SymbolLibrary(nickname=nick, file_path=str(p), scope=scope, symbol_count=cnt)
                s.add(row)
                s.flush()
                sym_rows[nick] = row

            fp_rows: dict[str, FootprintLibrary] = {}
            for nick, p in copied_fp.items():
                cnt = len(list(p.glob("*.kicad_mod")))
                row = FootprintLibrary(nickname=nick, dir_path=str(p), scope=scope, footprint_count=cnt)
                s.add(row)
                s.flush()
                fp_rows[nick] = row

            model_rows: dict[Path, Model3D] = {}
            for orig, p in copied_models.items():
                fmt = "wrl" if p.suffix.lower() == ".wrl" else "step"
                row = Model3D(name=p.stem, file_path=str(p), format=fmt)
                s.add(row)
                s.flush()
                model_rows[orig] = row

            pdf_rows: dict[Path, Datasheet] = {}
            for orig, p in copied_pdfs.items():
                row = Datasheet(title=p.stem, file_path=str(p))
                s.add(row)
                s.flush()
                pdf_rows[orig] = row

            for cand in preview.candidates:
                if skip_duplicate_components and cand.duplicate_in_db:
                    warnings.append(f"Skipped existing component in DB: {cand.part_number}")
                    continue
                fp_file: str | None = None
                if cand.footprint and cand.footprint_lib_nickname in copied_fp:
                    fp_file = str(copied_fp[cand.footprint_lib_nickname] / cand.footprint.file_path.name)

                mdl_row = model_rows.get(cand.model_file) if cand.model_file else None
                ds_row = pdf_rows.get(cand.datasheet_file) if cand.datasheet_file else None
                sym_row = sym_rows.get(cand.symbol_lib_nickname)
                fp_row = fp_rows.get(cand.footprint_lib_nickname)

                comp = Component(
                    manufacturer=cand.manufacturer,
                    part_number=cand.part_number,
                    description=cand.description,
                    package=cand.package,
                    symbol_library_id=sym_row.id if sym_row else None,
                    symbol_library=cand.symbol_lib_nickname,
                    symbol_name=cand.symbol.name if cand.symbol else "",
                    pin_count=len(cand.symbol.pins) if cand.symbol else 0,
                    footprint_library_id=fp_row.id if fp_row else None,
                    footprint_library=cand.footprint_lib_nickname,
                    footprint_name=cand.footprint.name if cand.footprint else "",
                    footprint_file=fp_file,
                    pad_count=len(cand.footprint.pad_numbers) if cand.footprint else 0,
                    model_3d_id=mdl_row.id if mdl_row else None,
                    model_path=mdl_row.file_path if mdl_row else None,
                    datasheet_id=ds_row.id if ds_row else None,
                    datasheet_path=ds_row.file_path if ds_row else None,
                    datasheet_url=cand.datasheet_url or None,
                    source=str(preview.source),
                    verified_status="imported",
                    import_id=hist.id,
                )
                s.add(comp)
                s.flush()
                for tag in sorted(set(cand.tags)):
                    s.add(ComponentTag(component_id=comp.id, tag=tag))
                if cand.supplier and cand.supplier_part_number:
                    sup = s.execute(
                        select(Supplier).where(Supplier.name == cand.supplier)
                    ).scalar_one_or_none()
                    if sup is None:
                        sup = Supplier(name=cand.supplier)
                        s.add(sup)
                        s.flush()
                    s.add(
                        ComponentSupplier(
                            component_id=comp.id,
                            supplier_id=sup.id,
                            supplier_part_number=cand.supplier_part_number,
                        )
                    )
                imported_count += 1

        return ImportResult(
            destination=dest_root,
            imported_components=imported_count,
            registered_sym_libs=[e.name for e in added_sym],
            registered_fp_libs=[e.name for e in added_fp],
            warnings=warnings,
        )

    except Exception as exc:
        log.error("Import failed, rolling back: %s", exc)
        if sym_touched:
            restore_table_backup(sym_backup, sym_table)
        if fp_touched:
            restore_table_backup(fp_backup, fp_table)
        if created_dest and dest_root.exists():
            shutil.rmtree(dest_root, ignore_errors=True)
        try:
            with db.session() as s:
                s.add(
                    ImportHistory(
                        source_path=str(preview.source),
                        destination_path=str(dest_root),
                        scope=scope,
                        status="rolled_back",
                        summary=str(exc),
                    )
                )
        except Exception:  # noqa: BLE001
            pass
        raise
