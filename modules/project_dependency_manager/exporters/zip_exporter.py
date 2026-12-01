"""Deterministic ZIP archive packager & portable README generator (§8, §9 & §18)."""

from __future__ import annotations

import zipfile
from pathlib import Path

from core.exceptions import KESError
from modules.project_dependency_manager.models import (
    AnalysisBundle,
    ExportConfig,
    PortabilityStatus,
    ValidationCheck,
)

FIXED_ZIP_DT = (2026, 1, 1, 0, 0, 0)


def write_portable_readme(
    export_root: Path,
    bundle: AnalysisBundle,
    config: ExportConfig,
    status: PortabilityStatus,
    checks: list[ValidationCheck],
) -> Path:
    disc = bundle.discovered
    unresolved = [i for i in bundle.issues if i.status == "open" and i.severity.value in ("Critical", "High")]
    lines = [
        f"# {disc.project_name} — Portable KiCad Package",
        "",
        f"- **Portability Status:** {status.value}",
        f"- **Export Mode:** `{config.mode.value}`",
        f"- **Detected KiCad Version:** {bundle.kicad_version or 'not detected'}",
        "",
        "## Opening & Editing on Another Computer",
        "",
        "1. Extract this folder anywhere on disk (keep internal `Libraries/`, `sym-lib-table` and `fp-lib-table` together).",
        f"2. Open `{disc.project_name}.kicad_pro` in **KiCad 10** (or compatible release).",
        "3. All collected symbols (`Libraries/Symbols/*.kicad_sym`), footprints (`Libraries/Footprints/*.pretty`), "
        "3D models (`Libraries/3D_Models/`) and datasheets (`Datasheets/`) are mapped via `${KIPRJMOD}` so Schematic Editor, "
        "Symbol Editor, PCB Editor, Footprint Editor, `Update PCB from Schematic (F8)` and 3D Viewer work out of the box.",
        "",
        "## Validation Summary",
        "",
    ]
    for chk in checks:
        lines.append(f"- **{chk.name}:** {chk.state.value}" + (f" — {chk.details}" if chk.details else ""))

    if unresolved:
        lines += ["", "## Known Limitations / Unresolved Items", ""]
        for iss in unresolved:
            lines.append(f"- `{iss.issue_id}` [{iss.severity.value}] {iss.title}: {iss.description}")

    lines += [
        "",
        "## Reports",
        "",
        "See `Reports/export_manifest.json`, `Reports/dependency_report.html`, `Reports/dependency_report.json` and `Reports/issues.csv`.",
    ]
    readme = export_root / "README.md"
    readme.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return readme


def create_deterministic_zip(source_dir: Path, zip_path: Path) -> Path:
    """Create a repeatable, sorted ZIP archive and verify its integrity."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    root_name = source_dir.name
    files = sorted(p for p in source_dir.rglob("*") if p.is_file() and p.resolve() != zip_path.resolve())

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            arcname = f"{root_name}/{f.relative_to(source_dir).as_posix()}"
            zinfo = zipfile.ZipInfo(arcname, date_time=FIXED_ZIP_DT)
            zinfo.compress_type = zipfile.ZIP_DEFLATED
            zinfo.external_attr = 0o644 << 16
            zf.writestr(zinfo, f.read_bytes())

    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise KESError(f"ZIP archive verification failed on entry: {bad}")
    return zip_path
