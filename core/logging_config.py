"""Logging configuration: rotating file log plus console output."""

from __future__ import annotations

import logging
import logging.handlers
import sys

from core import paths

_CONFIGURED = False
LOG_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"


def configure_logging(level: int = logging.INFO, console: bool = True) -> logging.Logger:
    """Configure the ``kes`` logger once and return it."""
    global _CONFIGURED
    logger = logging.getLogger("kes")
    if _CONFIGURED:
        return logger

    paths.log_dir().mkdir(parents=True, exist_ok=True)
    logger.setLevel(level)

    file_handler = logging.handlers.RotatingFileHandler(
        paths.log_dir() / "kes.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger.addHandler(file_handler)

    if console:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(logging.Formatter(LOG_FORMAT))
        logger.addHandler(stream)

    def _excepthook(exc_type, exc, tb):
        logger.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _excepthook
    _CONFIGURED = True
    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"kes.{name}")
