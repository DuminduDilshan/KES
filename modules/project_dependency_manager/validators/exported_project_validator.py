"""Isolated clean-environment KiCad CLI validator & portability status evaluator (§14 & §18)."""

from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

from core import paths
from integrations.kicad_cli import KiCadCLI
from integrations.kicad_library_parser import parse_symbol_library
from modules.project_dependency_manager.models import (
    AnalysisBundle,
    CheckState,
    DependencyState,
    ExportConfig,
    ExportMode,
    IssueSeverity,
    PortabilityStatus,
    ValidationCheck,
)
from modules.project_dependency_manager.validators.integrity_validator import (
    validate_file_integrity,
    validate_portable_paths,
)
from modules.project_dependency_manager.validators.library_validator import (
    validate_exported_libraries,
)


def _isolated_kicad_env(clean_home: Path) -> dict[str, str]:
    """Build an isolated OS environment so KiCad CLI cannot read the user's custom libraries."""
    clean_appdata = clean_home / "appdata"
    clean_local = clean_home / "localappdata"
    clean_appdata.mkdir(parents=True, exist_ok=True)
    clean_local.mkdir(parents=True, exist_ok=True)

    env: dict[str, str] = {}
    # Keep only basic OS runtime variables needed by Windows/Qt/wx DLL loading
    for k in (
        "SYSTEMROOT",
        "WINDIR",
        "SYSTEMDRIVE",
        "COMSPEC",
        "PATH",
        "TEMP",
        "TMP",
        "PATHEXT",
        "NUMBER_OF_PROCESSORS",
    ):
        if os.environ.get(k):
            env[k] = os.environ[k]
    kicad_cfg = clean_appdata / "kicad"
    kicad_cfg.mkdir(parents=True, exist_ok=True)
    env["KICAD_CONFIG_HOME"] = str(kicad_cfg)
    env["APPDATA"] = str(clean_appdata)
    env["LOCALAPPDATA"] = str(clean_local)
    env["HOME"] = str(clean_home)
    env["USERPROFILE"] = str(clean_home)
    env["XDG_CONFIG_HOME"] = str(clean_appdata)
    return env


def run_isolated_kicad_checks(
    export_root: Path,
    project_name: str,
    mode: ExportMode,
    cli: KiCadCLI | None,
) -> list[ValidationCheck]:
    """Copy ``export_root`` into a clean directory with blank KiCad config and run KiCad CLI."""
    if cli is None:
        # Spec §14 & §18 Rule 5: NEVER mark an untested step as Passed!
        return [
            ValidationCheck("Isolated clean-env KiCad library check", CheckState.NOT_TESTED, "KiCad CLI not configured."),
            ValidationCheck("Isolated clean-env KiCad schematic ERC", CheckState.NOT_TESTED, "KiCad CLI not configured."),
            ValidationCheck("Isolated clean-env KiCad PCB DRC", CheckState.NOT_TESTED, "KiCad CLI not configured."),
        ]

    sandbox = paths.staging_dir() / f"clean_vm_{uuid.uuid4().hex[:8]}"
    relocated = sandbox / "extracted_project"
    out_dir = sandbox / "cli_out"
    try:
        shutil.copytree(export_root, relocated)
        out_dir.mkdir(parents=True, exist_ok=True)
        env = _isolated_kicad_env(sandbox / "clean_user")
        checks: list[ValidationCheck] = []

        # 1. Library export verification inside relocated folder
        lib_failures: list[str] = []
        sym_dir = relocated / "Libraries" / "Symbols"
        if sym_dir.is_dir():
            for idx, sf in enumerate(sorted(sym_dir.glob("*.kicad_sym"))):
                sub_out = out_dir / f"s_{idx}"
                sub_out.mkdir(parents=True, exist_ok=True)
                res = cli.run(["sym", "export", "svg", "--output", sub_out, sf], env=env)
                if not res.ok:
                    lib_failures.append(f"{sf.name}: {res.stderr.strip()}")
                elif parse_symbol_library(sf) and not any(sub_out.glob("*.svg")):
                    lib_failures.append(f"{sf.name}: kicad-cli produced 0 symbol SVGs")
        fp_dir = relocated / "Libraries" / "Footprints"
        if fp_dir.is_dir():
            for idx, fd in enumerate(sorted(fp_dir.glob("*.pretty"))):
                sub_out = out_dir / f"f_{idx}"
                sub_out.mkdir(parents=True, exist_ok=True)
                res = cli.run(["fp", "export", "svg", "--output", sub_out, fd], env=env)
                if not res.ok:
                    lib_failures.append(f"{fd.name}: {res.stderr.strip()}")
                elif any(fd.glob("*.kicad_mod")) and not any(sub_out.glob("*.svg")):
                    lib_failures.append(f"{fd.name}: kicad-cli produced 0 footprint SVGs")

        if mode == ExportMode.PROJECT_FILES_ONLY:
            checks.append(ValidationCheck("Isolated clean-env KiCad library check", CheckState.NOT_TESTED, "No bundled libraries in Project-Files-Only mode."))
        elif lib_failures:
            checks.append(ValidationCheck("Isolated clean-env KiCad library check", CheckState.FAILED, "; ".join(lib_failures[:4])))
        else:
            checks.append(ValidationCheck("Isolated clean-env KiCad library check", CheckState.PASSED, "All bundled libraries opened in clean KiCad environment."))

        # 2. Schematic check in clean environment
        root_sch = relocated / f"{project_name}.kicad_sch"
        if mode == ExportMode.DEPENDENCY_LIBRARY_PACKAGE or not root_sch.is_file():
            checks.append(ValidationCheck("Isolated clean-env KiCad schematic ERC", CheckState.NOT_TESTED, "No root schematic in package."))
        else:
            erc_json = out_dir / "erc.json"
            res = cli.run(["sch", "erc", "--format", "json", "--output", erc_json, root_sch], env=env)
            if not res.ok or not erc_json.is_file():
                checks.append(ValidationCheck("Isolated clean-env KiCad schematic ERC", CheckState.FAILED, res.stderr.strip() or "ERC failed to run"))
            else:
                checks.append(ValidationCheck("Isolated clean-env KiCad schematic ERC", CheckState.PASSED, "Schematic parsed and ERC completed in clean environment."))

        # 3. PCB check in clean environment
        pcb_file = relocated / f"{project_name}.kicad_pcb"
        if mode == ExportMode.DEPENDENCY_LIBRARY_PACKAGE or not pcb_file.is_file():
            checks.append(ValidationCheck("Isolated clean-env KiCad PCB DRC", CheckState.NOT_TESTED, "No PCB file in package."))
        else:
            drc_json = out_dir / "drc.json"
            res = cli.run(["pcb", "drc", "--format", "json", "--output", drc_json, pcb_file], env=env)
            if not res.ok or not drc_json.is_file():
                checks.append(ValidationCheck("Isolated clean-env KiCad PCB DRC", CheckState.FAILED, res.stderr.strip() or "DRC failed to run"))
            else:
                checks.append(ValidationCheck("Isolated clean-env KiCad PCB DRC", CheckState.PASSED, "PCB parsed and DRC completed in clean environment."))

        return checks
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def validate_exported_package(
    export_root: Path,
    bundle: AnalysisBundle,
    config: ExportConfig,
    cli: KiCadCLI | None = None,
) -> tuple[PortabilityStatus, list[ValidationCheck]]:
    dep_by_key = {d.key: d for d in bundle.dependencies}
    allowed_uncollected: set[str] = set()
    ignored_dep_keys: set[str] = set()
    for iss in bundle.issues:
        if iss.status == "ignored":
            if iss.original_path:
                allowed_uncollected.add(iss.original_path)
            if iss.dependency_key:
                ignored_dep_keys.add(iss.dependency_key)
                if iss.dependency_key in dep_by_key:
                    allowed_uncollected.add(dep_by_key[iss.dependency_key].identifier)
    for dep in bundle.dependencies:
        if not dep.export_selected or dep.state == DependencyState.NOT_REQUIRED:
            allowed_uncollected.add(dep.identifier)

    checks: list[ValidationCheck] = []
    checks.append(validate_file_integrity(export_root, bundle.dependencies))
    checks.extend(
        validate_portable_paths(
            export_root,
            config.mode,
            config.bundle_standard_kicad_libs,
            allowed_uncollected_refs=allowed_uncollected,
        )
    )
    checks.append(validate_exported_libraries(export_root, config.mode))
    cli_checks = run_isolated_kicad_checks(
        export_root, bundle.discovered.project_name, config.mode, cli
    )
    checks.extend(cli_checks)

    any_failed = any(c.state == CheckState.FAILED for c in checks)
    missing_req = any(
        d.export_selected
        and d.required_for_mode
        and d.state == DependencyState.MISSING
        and d.key not in ignored_dep_keys
        for d in bundle.dependencies
    )
    cli_not_tested = cli is None

    if config.mode == ExportMode.PROJECT_FILES_ONLY:
        status = PortabilityStatus.PARTIAL_EXPORT
    elif any_failed or missing_req:
        status = PortabilityStatus.PARTIAL_EXPORT if config.allow_partial_export else PortabilityStatus.EXPORT_BLOCKED
    elif cli_not_tested:
        # Spec §14: Only report Fully portable when required checks pass; untested != passed!
        status = PortabilityStatus.PORTABLE_WITH_WARNINGS
    elif (
        bool(ignored_dep_keys)
        or any(c.state == CheckState.WARNING for c in checks)
        or any(
            i.status == "open" and i.severity in (IssueSeverity.HIGH, IssueSeverity.MEDIUM)
            for i in bundle.issues
        )
    ):
        status = PortabilityStatus.PORTABLE_WITH_WARNINGS
    else:
        status = PortabilityStatus.PORTABLE

    return status, checks
