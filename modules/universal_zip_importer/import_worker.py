"""Background QThread workers for Universal ZIP Component Importer (KES v2.2)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Signal

from modules.universal_zip_importer.models import (
    ComponentSelection,
    ZipImportTarget,
    ZipNamingConfig,
    ZipValidationReport,
)
from modules.universal_zip_importer.zip_importer_controller import (
    PreparedZipStaging,
    UniversalZipImporterController,
    ZipAnalysisSession,
)


class ZipAnalyzeWorker(QThread):
    """Runs archive validation, safe extraction, file detection, classification & parsing."""

    finished_ok = Signal(object)  # ZipAnalysisSession
    failed = Signal(str)

    def __init__(self, controller: UniversalZipImporterController, zip_path: Path):
        super().__init__()
        self.controller = controller
        self.zip_path = zip_path

    def run(self) -> None:
        try:
            session = self.controller.analyze_zip(self.zip_path)
            self.finished_ok.emit(session)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class ZipConvertWorker(QThread):
    """Runs pluggable format converters (e.g. legacy .lib/.mod -> modern KiCad) off the UI thread."""

    finished_ok = Signal(object)  # ZipAnalysisSession
    failed = Signal(str)

    def __init__(self, controller: UniversalZipImporterController, session: ZipAnalysisSession):
        super().__init__()
        self.controller = controller
        self.session = session

    def run(self) -> None:
        try:
            updated = self.controller.run_conversions(self.session)
            self.finished_ok.emit(updated)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class ZipInstallWorker(QThread):
    """Runs transaction-safe installation (or preparation + install) in background."""

    finished_ok = Signal(object)  # ZipImportSummary
    failed = Signal(str)

    def __init__(
        self,
        controller: UniversalZipImporterController,
        session: ZipAnalysisSession,
        prepared: PreparedZipStaging,
        selection: ComponentSelection,
        config: ZipNamingConfig,
        target: ZipImportTarget,
        validation: ZipValidationReport,
    ):
        super().__init__()
        self.controller = controller
        self.session = session
        self.prepared = prepared
        self.selection = selection
        self.config = config
        self.target = target
        self.validation = validation

    def run(self) -> None:
        try:
            summary = self.controller.install(
                self.session,
                self.prepared,
                self.selection,
                self.config,
                self.target,
                self.validation,
            )
            self.finished_ok.emit(summary)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class BulkZipWorker(QThread):
    """Processes multiple ZIP files using batch_analyze_and_import."""

    finished_ok = Signal(list)  # list[BatchImportResult]
    failed = Signal(str)

    def __init__(
        self,
        controller: UniversalZipImporterController,
        zip_paths: list[Path],
        target: ZipImportTarget,
        custom_template: str = "",
        symbol_library: str = "KES_Components",
        footprint_library: str = "KES_Packages",
    ):
        super().__init__()
        self.controller = controller
        self.zip_paths = zip_paths
        self.target = target
        self.custom_template = custom_template
        self.symbol_library = symbol_library
        self.footprint_library = footprint_library

    def run(self) -> None:
        try:
            results = self.controller.batch_analyze_and_import(
                zip_paths=self.zip_paths,
                target=self.target,
                custom_template=self.custom_template,
                symbol_library=self.symbol_library,
                footprint_library=self.footprint_library,
            )
            self.finished_ok.emit(results)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
