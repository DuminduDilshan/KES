"""SVG preview renderer for staged LCSC symbols and footprints (KES v2.1)."""

from __future__ import annotations

import shutil
from pathlib import Path

from integrations.kicad_cli import KiCadCLI


def _clear_dir(d: Path) -> None:
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)


def render_asset_previews(
    sym_file: Path | None,
    fp_file: Path | None,
    svg_fallbacks: list[Path],
    out_dir: Path,
    cli: KiCadCLI | None = None,
) -> tuple[Path | None, Path | None]:
    """Generate/locate preview SVGs for ``sym_file`` and ``fp_file``.

    Prefers real ``kicad-cli`` rendering when available; falls back to
    ``easyeda2kicad --svg`` outputs when offline or CLI is absent.
    """
    sym_svg: Path | None = None
    fp_svg: Path | None = None

    if cli is not None:
        if sym_file is not None and sym_file.is_file():
            sym_dir = out_dir / "sym_svg"
            _clear_dir(sym_dir)
            res = cli.export_symbol_svg(sym_file, sym_dir)
            svgs = sorted(sym_dir.glob("*.svg"))
            if res.ok and svgs and svgs[0].stat().st_size > 0:
                sym_svg = svgs[0]
        if fp_file is not None and fp_file.is_file():
            fp_dir = out_dir / "fp_svg"
            _clear_dir(fp_dir)
            res = cli.export_footprint_svg(fp_file.parent, fp_dir, footprint=fp_file.stem)
            svgs = sorted(fp_dir.glob("*.svg"))
            if res.ok and svgs and svgs[0].stat().st_size > 0:
                fp_svg = svgs[0]

    # Fallback to converter `--svg` files if KiCad CLI did not produce them
    valid_fallbacks = [p for p in svg_fallbacks if p.is_file() and p.stat().st_size > 0]
    if sym_svg is None:
        sym_svg = next(
            (p for p in valid_fallbacks if "sym" in p.stem.lower() or "symbol" in p.stem.lower()),
            valid_fallbacks[0] if valid_fallbacks else None,
        )
    if fp_svg is None:
        fp_svg = next(
            (p for p in valid_fallbacks if p != sym_svg and ("fp" in p.stem.lower() or "foot" in p.stem.lower() or "pcb" in p.stem.lower())),
            next((p for p in valid_fallbacks if p != sym_svg), None),
        )
    return sym_svg, fp_svg
