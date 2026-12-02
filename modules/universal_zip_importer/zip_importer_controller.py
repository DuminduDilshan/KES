"""End-to-end orchestration controller for Universal ZIP Component Importer (KES v2.2)."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select

from application.settings import AppSettings
from core.exceptions import KESError
from database.database import Database
from database.models import ZipImportRecord
from integrations.kicad_cli import KiCadCLI
from modules.universal_zip_importer.compatibility_analyzer import analyze_compatibility
from modules.universal_zip_importer.component_parser import parse_detected_components
from modules.universal_zip_importer.conversion_manager import ConversionManager
from modules.universal_zip_importer.file_detector import detect_files
from modules.universal_zip_importer.footprint_manager import prepare_footprint
from modules.universal_zip_importer.library_manager import install_zip_component_atomic
from modules.universal_zip_importer.model_manager import prepare_models
from modules.universal_zip_importer.models import (
    ArchiveValidationReport,
    CompatibilityClass,
    CompatibilityReport,
    ComponentSelection,
    ConversionAction,
    DetectedFile,
    ExtractedArchive,
    ParsedComponentCatalog,
    ZipImportSummary,
    ZipImportTarget,
    ZipNamingConfig,
    ZipValidationReport,
)
from modules.universal_zip_importer.naming_manager import build_default_naming
from modules.universal_zip_importer.symbol_manager import prepare_symbol
from modules.universal_zip_importer.validation_engine import validate_zip_import
from modules.universal_zip_importer.zip_extractor import extract_zip_safely
from modules.universal_zip_importer.zip_validator import validate_zip_archive


@dataclass
class ZipAnalysisSession:
    zip_path: Path
    archive_report: ArchiveValidationReport
    extracted: ExtractedArchive
    detected_files: list[DetectedFile]
    compatibility: CompatibilityReport
    catalog: ParsedComponentCatalog
    conversions_ran: list[ConversionAction] = field(default_factory=list)

    def cleanup(self) -> None:
        self.extracted.cleanup()


@dataclass
class PreparedZipStaging:
    staging_dir: Path
    prepared_sym: Path | None
    prepared_fp: Path | None
    prepared_models: list[Path]


@dataclass
class BatchImportResult:
    zip_path: Path
    ok: bool
    compatibility_class: str = ""
    summary: ZipImportSummary | None = None
    error: str = ""


class UniversalZipImporterController:
    """Coordinates ZIP validation, detection, conversion, preview, validation & install."""

    def __init__(self, db: Database, settings: AppSettings, cli: KiCadCLI | None = None):
        self.db = db
        self.settings = settings
        self.cli = cli
        self.conversion_manager = ConversionManager(cli=cli)
        self._session: ZipAnalysisSession | None = None

    def set_cli(self, cli: KiCadCLI | None) -> None:
        self.cli = cli
        self.conversion_manager = ConversionManager(cli=cli)

    def cleanup_session(self) -> None:
        if self._session is not None:
            self._session.cleanup()
            self._session = None

    def analyze_zip(self, zip_path: str | Path) -> ZipAnalysisSession:
        """Stages 2–5: Validate archive, safely extract, detect formats, classify & parse."""
        zp = Path(zip_path)
        self.cleanup_session()
        arch = validate_zip_archive(zp)
        if not arch.valid:
            raise KESError("; ".join(arch.errors))
        ext = extract_zip_safely(zp, arch)
        try:
            detected = detect_files(ext)
            compat = analyze_compatibility(detected, self.conversion_manager)
            catalog = parse_detected_components(detected)
        except Exception:
            ext.cleanup()
            raise
        sess = ZipAnalysisSession(
            zip_path=zp,
            archive_report=arch,
            extracted=ext,
            detected_files=detected,
            compatibility=compat,
            catalog=catalog,
        )
        self._session = sess
        return sess

    def run_conversions(self, session: ZipAnalysisSession) -> ZipAnalysisSession:
        """Run available converters preserving original files, then re-scan & re-parse."""
        if not session.compatibility.available_conversions:
            return session
        conv_dir = session.extracted.workspace_dir / "_kes_converted"
        ran = self.conversion_manager.run_conversions(session.compatibility.available_conversions, conv_dir)
        failed = [a for a in ran if not a.ok]
        done_sources = {a.source_file for a in ran if a.ok}
        session.conversions_ran = ran
        detected = detect_files(session.extracted)
        compat = analyze_compatibility(detected, self.conversion_manager, converted_sources=done_sources)
        catalog = parse_detected_components(detected)
        if failed:
            compat.warnings.extend(f"Conversion error ({a.source_file.name}): {a.error}" for a in failed)
        session.detected_files = detected
        session.compatibility = compat
        session.catalog = catalog
        return session

    def default_selection(self, session: ZipAnalysisSession) -> ComponentSelection:
        cat = session.catalog
        return ComponentSelection(
            symbol=cat.symbols[0] if cat.symbols else None,
            footprint=cat.footprints[0] if cat.footprints else None,
            models_3d=list(cat.models_3d[:1]) if cat.models_3d else [],
            datasheet=cat.datasheets[0] if cat.datasheets else None,
        )

    def prepare_and_validate(
        self,
        session: ZipAnalysisSession,
        selection: ComponentSelection,
        config: ZipNamingConfig,
        target: ZipImportTarget,
        strip_broken_models: bool = False,
    ) -> tuple[ZipValidationReport, PreparedZipStaging]:
        prep_dir = session.extracted.workspace_dir / "_kes_prepared"
        if prep_dir.exists():
            shutil.rmtree(prep_dir, ignore_errors=True)
        prep_dir.mkdir(parents=True, exist_ok=True)

        models: list[Path] = []
        ref_by_ext: dict[str, str] = {}
        all_refs: list[str] = []
        if selection.models_3d:
            models, ref_by_ext, all_refs = prepare_models(
                selection.models_3d,
                prep_dir / "3d",
                config.model_base_name or "model",
                target.scope,
            )

        prep_sym: Path | None = None
        if selection.symbol is not None and config.symbol_library.strip() and config.symbol_name.strip():
            safe_lib = "".join(ch for ch in config.symbol_library.strip() if ch not in '/\\:*?"<>|') or "lib"
            prep_sym = prep_dir / f"{safe_lib}.kicad_sym"
            try:
                prepare_symbol(selection, config, prep_sym)
            except KESError:
                prep_sym = None

        prep_fp: Path | None = None
        if selection.footprint is not None and config.footprint_name.strip():
            safe_fp = "".join(ch for ch in config.footprint_name.strip() if ch not in '/\\:*?"<>|') or "fp"
            prep_fp = prep_dir / f"{safe_fp}.kicad_mod"
            try:
                prepare_footprint(
                    selection.footprint.file_path,
                    prep_fp,
                    config,
                    ref_by_ext,
                    all_refs,
                    strip_broken_models=strip_broken_models,
                )
            except KESError:
                prep_fp = None

        rep = validate_zip_import(
            session.archive_report,
            selection,
            prep_sym,
            prep_fp,
            models,
            config,
            target,
            cli=self.cli,
        )
        return rep, PreparedZipStaging(
            staging_dir=prep_dir,
            prepared_sym=prep_sym,
            prepared_fp=prep_fp,
            prepared_models=models,
        )

    def install(
        self,
        session: ZipAnalysisSession,
        prepared: PreparedZipStaging,
        selection: ComponentSelection,
        config: ZipNamingConfig,
        target: ZipImportTarget,
        validation: ZipValidationReport,
    ) -> ZipImportSummary:
        return install_zip_component_atomic(
            source_zip=session.zip_path,
            archive_sha256=session.archive_report.archive_sha256,
            selection=selection,
            prepared_sym=prepared.prepared_sym,
            prepared_fp=prepared.prepared_fp,
            prepared_models=prepared.prepared_models,
            config=config,
            target=target,
            compatibility=session.compatibility,
            conversions=session.conversions_ran,
            validation=validation,
            db=self.db,
        )

    def batch_analyze_and_import(
        self,
        zip_paths: list[Path],
        target: ZipImportTarget,
        custom_template: str = "",
        symbol_library: str = "KES_Components",
        footprint_library: str = "KES_Packages",
    ) -> list[BatchImportResult]:
        """Bulk-process multiple component ZIPs using safe automated defaults."""
        results: list[BatchImportResult] = []
        for zp in zip_paths:
            sess: ZipAnalysisSession | None = None
            try:
                sess = self.analyze_zip(zp)
                if sess.compatibility.classification == CompatibilityClass.CONVERTIBLE:
                    self.run_conversions(sess)
                if sess.compatibility.classification == CompatibilityClass.UNSUPPORTED:
                    results.append(
                        BatchImportResult(
                            zip_path=zp,
                            ok=False,
                            compatibility_class=sess.compatibility.classification.value,
                            error=sess.compatibility.summary,
                        )
                    )
                    continue
                sel = self.default_selection(sess)
                cfg = build_default_naming(
                    sel,
                    sess.catalog,
                    zp,
                    custom_template=custom_template,
                    symbol_library=symbol_library,
                    footprint_library=footprint_library,
                )
                rep, prep = self.prepare_and_validate(sess, sel, cfg, target, strip_broken_models=not sel.models_3d)
                if not rep.can_import:
                    errs = "; ".join(i.message for i in rep.issues if i.level.value == "error")
                    results.append(
                        BatchImportResult(
                            zip_path=zp,
                            ok=False,
                            compatibility_class=sess.compatibility.classification.value,
                            error=errs or "Validation blocked import.",
                        )
                    )
                    continue
                summary = self.install(sess, prep, sel, cfg, target, rep)
                results.append(
                    BatchImportResult(
                        zip_path=zp,
                        ok=True,
                        compatibility_class=sess.compatibility.classification.value,
                        summary=summary,
                    )
                )
            except Exception as exc:  # noqa: BLE001
                results.append(
                    BatchImportResult(
                        zip_path=zp,
                        ok=False,
                        compatibility_class=sess.compatibility.classification.value if sess else "",
                        error=str(exc),
                    )
                )
            finally:
                if sess is not None:
                    sess.cleanup()
        return results

    def list_import_history(self, limit: int = 100) -> list[ZipImportRecord]:
        with self.db.session() as s:
            stmt = select(ZipImportRecord).order_by(ZipImportRecord.id.desc()).limit(limit)
            return list(s.execute(stmt).scalars().all())
