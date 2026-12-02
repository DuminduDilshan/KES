"""Pluggable CAD conversion registry with KiCad CLI legacy upgrader backends (KES v2.2)."""

from __future__ import annotations

import shutil
from abc import ABC, abstractmethod
from pathlib import Path

from core.exceptions import KESError, ParseError
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_library_parser import parse_footprint_file, parse_symbol_library
from modules.universal_zip_importer.models import ConversionAction, DetectedFile, FormatKind


class BaseConverter(ABC):
    name: str
    source_formats: tuple[FormatKind, ...]
    target_format: FormatKind

    @abstractmethod
    def is_available(self) -> bool:
        ...

    @abstractmethod
    def version(self) -> str:
        ...

    @abstractmethod
    def convert(self, src: Path, out_dir: Path) -> list[Path]:
        ...


class KiCadLegacySymConverter(BaseConverter):
    name = "kicad-cli-sym-upgrade"
    source_formats = (FormatKind.LEGACY_KICAD_LIB,)
    target_format = FormatKind.KICAD_SYM

    def __init__(self, cli: KiCadCLI | None):
        self.cli = cli

    def is_available(self) -> bool:
        return self.cli is not None

    def version(self) -> str:
        if self.cli is None:
            return ""
        try:
            return self.cli.version()
        except KESError:
            return "detected"

    def convert(self, src: Path, out_dir: Path) -> list[Path]:
        if self.cli is None:
            raise KESError("KiCad CLI is not available to upgrade legacy .lib symbols.")
        out_dir.mkdir(parents=True, exist_ok=True)
        dest = out_dir / f"{src.stem}.kicad_sym"
        res = self.cli.run(["sym", "upgrade", "--force", "--output", dest, src])
        if not res.ok or not dest.is_file():
            raise KESError(f"kicad-cli sym upgrade failed for {src.name}: {res.stderr.strip() or res.stdout.strip()}")
        try:
            syms = parse_symbol_library(dest)
        except ParseError as exc:
            raise KESError(f"Upgraded symbol file failed parsing: {exc}") from exc
        if not syms:
            raise KESError(f"Upgraded symbol file '{dest.name}' contains 0 symbols.")
        return [dest]


class KiCadLegacyFpConverter(BaseConverter):
    name = "kicad-cli-fp-upgrade"
    source_formats = (FormatKind.LEGACY_KICAD_MOD,)
    target_format = FormatKind.KICAD_MOD

    def __init__(self, cli: KiCadCLI | None):
        self.cli = cli

    def is_available(self) -> bool:
        return self.cli is not None

    def version(self) -> str:
        if self.cli is None:
            return ""
        try:
            return self.cli.version()
        except KESError:
            return "detected"

    def convert(self, src: Path, out_dir: Path) -> list[Path]:
        if self.cli is None:
            raise KESError("KiCad CLI is not available to upgrade legacy footprint files.")
        out_pretty = out_dir / f"{src.stem}.pretty"
        out_pretty.mkdir(parents=True, exist_ok=True)
        in_arg = src.parent if src.parent.name.lower().endswith(".pretty") else src
        res = self.cli.run(["fp", "upgrade", "--force", "--output", out_pretty, in_arg])
        if not res.ok:
            raise KESError(f"kicad-cli fp upgrade failed for {src.name}: {res.stderr.strip() or res.stdout.strip()}")
        mods = sorted(out_pretty.glob("*.kicad_mod"))
        if not mods:
            raise KESError(f"kicad-cli fp upgrade produced no .kicad_mod files for {src.name}.")
        for m in mods:
            parse_footprint_file(m)
        return mods


class ConversionManager:
    """Registry of verified CAD converters; formats without an available converter stay unsupported."""

    def __init__(self, cli: KiCadCLI | None = None):
        self._converters: list[BaseConverter] = []
        self.register(KiCadLegacySymConverter(cli))
        self.register(KiCadLegacyFpConverter(cli))

    def register(self, converter: BaseConverter) -> None:
        self._converters.append(converter)

    def find_conversions(self, detected_files: list[DetectedFile]) -> list[ConversionAction]:
        actions: list[ConversionAction] = []
        for df in detected_files:
            if df.duplicate_of:
                continue
            for conv in self._converters:
                if df.format_kind in conv.source_formats and conv.is_available():
                    actions.append(
                        ConversionAction(
                            source_file=df.path,
                            source_format=df.format_kind,
                            target_format=conv.target_format,
                            converter_name=conv.name,
                            converter_version=conv.version(),
                        )
                    )
                    break
        return actions

    def run_conversions(self, actions: list[ConversionAction], out_dir: Path) -> list[ConversionAction]:
        conv_by_name = {c.name: c for c in self._converters}
        out_dir.mkdir(parents=True, exist_ok=True)
        for idx, act in enumerate(actions):
            conv = conv_by_name.get(act.converter_name)
            if conv is None or not conv.is_available():
                act.ok = False
                act.error = f"Converter '{act.converter_name}' is unavailable."
                continue
            sub = out_dir / f"conv_{idx}"
            if sub.exists():
                shutil.rmtree(sub, ignore_errors=True)
            try:
                act.output_files = conv.convert(act.source_file, sub)
                act.ok = True
                act.error = ""
            except Exception as exc:  # noqa: BLE001
                act.ok = False
                act.error = str(exc)
        return actions
