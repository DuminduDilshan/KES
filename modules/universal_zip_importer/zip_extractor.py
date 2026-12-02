"""Bounded streaming ZIP extractor into an isolated KES staging workspace."""

from __future__ import annotations

import shutil
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from core import paths
from core.exceptions import ImportSecurityError, KESError
from modules.universal_zip_importer.models import ArchiveValidationReport, ExtractedArchive
from modules.universal_zip_importer.zip_validator import (
    MAX_UNCOMPRESSED_BYTES,
    is_safe_archive_member_name,
    is_symlink_zipinfo,
    validate_zip_archive,
)


def extract_zip_safely(
    zip_path: str | Path,
    validation: ArchiveValidationReport | None = None,
    max_uncompressed_bytes: int = MAX_UNCOMPRESSED_BYTES,
) -> ExtractedArchive:
    """Validate and stream-extract ``zip_path`` into a temporary staging workspace."""
    zp = Path(zip_path)
    report = validation or validate_zip_archive(zp, max_uncompressed_bytes=max_uncompressed_bytes)
    if not report.valid:
        msg = "; ".join(report.errors)
        low_msg = msg.lower()
        if any(tok in low_msg for tok in ("traversal", "symlink", "symbolic link", "bomb", "absolute")):
            raise ImportSecurityError(msg)
        raise KESError(msg)

    ws_dir = paths.staging_dir() / f"zip_imp_{uuid.uuid4().hex[:8]}"
    ws_dir.mkdir(parents=True, exist_ok=True)
    ws_resolved = ws_dir.resolve()
    extracted: list[Path] = []
    bytes_written = 0

    try:
        with zipfile.ZipFile(zp, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                if is_symlink_zipinfo(info):
                    raise ImportSecurityError(f"Refusing symlink in ZIP: {info.filename}")
                safe, reason = is_safe_archive_member_name(info.filename)
                if not safe:
                    raise ImportSecurityError(reason)

                rel_parts = PurePosixPath(info.filename.replace("\\", "/")).parts
                dest = (ws_dir.joinpath(*rel_parts)).resolve()
                try:
                    dest.relative_to(ws_resolved)
                except ValueError as exc:
                    raise ImportSecurityError(f"ZIP entry escapes staging workspace: {info.filename}") from exc

                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src_fh, dest.open("wb") as out_fh:
                    while True:
                        chunk = src_fh.read(65536)
                        if not chunk:
                            break
                        bytes_written += len(chunk)
                        if bytes_written > max_uncompressed_bytes:
                            raise ImportSecurityError(
                                f"Actual extracted size exceeds safety limit ({max_uncompressed_bytes:,} B)."
                            )
                        out_fh.write(chunk)
                extracted.append(dest)
    except Exception:
        shutil.rmtree(ws_dir, ignore_errors=True)
        raise

    return ExtractedArchive(
        zip_path=zp,
        archive_sha256=report.archive_sha256,
        workspace_dir=ws_dir,
        extracted_files=extracted,
        warnings=list(report.warnings),
    )
