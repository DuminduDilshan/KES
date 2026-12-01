"""KiCad Engineering Suite entry point."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from core import paths
from core.logging_config import configure_logging


def create_window() -> KESMainWindow:
    paths.ensure_app_dirs()
    configure_logging()
    ctx = ApplicationContext()
    ctx.refresh_kicad()
    return KESMainWindow(ctx)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("KiCad Engineering Suite")
    window = create_window()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
