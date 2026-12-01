"""Safe runner for KiCad CLI commands.

Every call uses an argument list (never a shell string), a timeout and
captures exit code, stdout and stderr.
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from core.exceptions import KiCadCommandError, KiCadNotFoundError
from core.logging_config import get_logger

log = get_logger("kicad_cli")

DEFAULT_TIMEOUT = 120

# Prevent console windows from flashing when called from the GUI on Windows.
_CREATIONFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class CLIResult:
    args: list[str]
    returncode: int
    stdout: str
    stderr: str
    duration_s: float
    outputs: list[Path] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class KiCadCLI:
    def __init__(self, cli_path: str | Path):
        self.path = Path(cli_path)
        if not self.path.is_file():
            raise KiCadNotFoundError(f"KiCad CLI not found: {self.path}")

    def run(
        self,
        args: Sequence[str | Path],
        timeout: float = DEFAULT_TIMEOUT,
        check: bool = False,
        cwd: str | Path | None = None,
        env: dict[str, str] | None = None,
    ) -> CLIResult:
        cmd = [str(self.path), *[str(a) for a in args]]
        log.info("Running: %s", " ".join(cmd))
        start = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
                cwd=cwd,
                env=env,
                creationflags=_CREATIONFLAGS,
            )
        except subprocess.TimeoutExpired as exc:
            raise KiCadCommandError(f"KiCad CLI timed out after {timeout}s: {' '.join(cmd)}") from exc
        except OSError as exc:
            raise KiCadCommandError(f"Could not start KiCad CLI: {exc}") from exc

        result = CLIResult(cmd, proc.returncode, proc.stdout, proc.stderr, time.monotonic() - start)
        if not result.ok:
            log.warning("KiCad CLI exit %d: %s", result.returncode, result.stderr.strip())
            if check:
                raise KiCadCommandError(
                    f"KiCad CLI failed ({result.returncode}): {result.stderr.strip() or result.stdout.strip()}",
                    result.returncode,
                    result.stderr,
                )
        return result

    # ---------------------------------------------------------------- helpers
    def version(self) -> str:
        return self.run(["version"], timeout=15, check=True).stdout.strip()

    def export_symbol_svg(self, library: Path, out_dir: Path, symbol: str | None = None) -> CLIResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        args: list[str | Path] = ["sym", "export", "svg", "--output", out_dir]
        if symbol:
            args += ["--symbol", symbol]
        args.append(library)
        res = self.run(args)
        res.outputs = sorted(out_dir.glob("*.svg"))
        return res

    def export_footprint_svg(self, library_dir: Path, out_dir: Path, footprint: str | None = None) -> CLIResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        args: list[str | Path] = ["fp", "export", "svg", "--output", out_dir]
        if footprint:
            args += ["--footprint", footprint]
        args.append(library_dir)
        res = self.run(args)
        res.outputs = sorted(out_dir.glob("*.svg"))
        return res

    def run_erc(self, schematic: Path, report: Path, fmt: str = "json") -> CLIResult:
        report.parent.mkdir(parents=True, exist_ok=True)
        res = self.run(["sch", "erc", "--format", fmt, "--severity-all", "--output", report, schematic])
        res.outputs = [report] if report.exists() else []
        return res

    def run_drc(self, board: Path, report: Path, fmt: str = "json") -> CLIResult:
        report.parent.mkdir(parents=True, exist_ok=True)
        res = self.run(["pcb", "drc", "--format", fmt, "--severity-all", "--output", report, board])
        res.outputs = [report] if report.exists() else []
        return res
