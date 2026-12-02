"""ZIP archive integrity, security, path-traversal, symlink & ZIP-bomb validator."""

from __future__ import annotations

import hashlib
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath

from modules.universal_zip_importer.models import ArchiveValidationReport

MAX_ZIP_ENTRIES = 5_000
MAX_UNCOMPRESSED_BYTES = 500 * 1024 * 1024  # 500 MB
MAX_COMPRESSION_RATIO = 100.0
RATIO_CHECK_THRESHOLD_BYTES = 10 * 1024 * 1024  # 10 MB

_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def is_safe_archive_member_name(filename: str) -> tuple[bool, str]:
    """Validate that an archive member name cannot escape extraction root or misuse OS paths."""
    if not filename or "\x00" in filename:
        return False, "Empty or NUL-byte archive member name"
    norm = filename.replace("\\", "/")
    if norm.startswith("/") or _DRIVE_RE.match(norm):
        return False, f"Absolute or drive-qualified path in ZIP: {filename}"
    parts = PurePosixPath(norm).parts
    if any(p == ".." for p in parts):
        return False, f"Path traversal ('..') detected in ZIP entry: {filename}"
    for part in parts:
        stem = part.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED:
            return False, f"Reserved Windows device name '{part}' in ZIP entry: {filename}"
    return True, ""


def is_symlink_zipinfo(info: zipfile.ZipInfo) -> bool:
    """Detect Unix symlink mode bit in ZIP external_attr."""
    unix_mode = (info.external_attr >> 16) & 0o170000
    return stat.S_ISLNK(unix_mode)


def validate_zip_archive(
    zip_path: str | Path,
    max_entries: int = MAX_ZIP_ENTRIES,
    max_uncompressed_bytes: int = MAX_UNCOMPRESSED_BYTES,
    max_ratio: float = MAX_COMPRESSION_RATIO,
) -> ArchiveValidationReport:
    """Verify ZIP integrity, size caps, CRC checksums, symlinks & traversal safety."""
    zp = Path(zip_path)
    if not zp.is_file():
        return ArchiveValidationReport(zip_path=zp, valid=False, errors=[f"ZIP file does not exist: {zp}"])

    comp_size = zp.stat().st_size
    if comp_size == 0:
        return ArchiveValidationReport(zip_path=zp, valid=False, errors=["ZIP archive is empty (0 bytes)."])

    sha = _file_sha256(zp)
    if not zipfile.is_zipfile(zp):
        return ArchiveValidationReport(
            zip_path=zp,
            valid=False,
            archive_sha256=sha,
            compressed_bytes=comp_size,
            errors=[f"File is not a valid ZIP archive: {zp.name}"],
        )

    errors: list[str] = []
    warnings: list[str] = []
    total_uncompressed = 0
    file_entries = 0

    try:
        with zipfile.ZipFile(zp, "r") as zf:
            infos = zf.infolist()
            if len(infos) > max_entries:
                errors.append(f"Archive contains {len(infos)} entries, exceeding safety limit ({max_entries}).")

            for info in infos:
                if is_symlink_zipinfo(info):
                    errors.append(f"Unsafe symbolic link inside ZIP: {info.filename}")
                safe, reason = is_safe_archive_member_name(info.filename)
                if not safe:
                    errors.append(reason)
                if not info.is_dir():
                    file_entries += 1
                    total_uncompressed += max(0, info.file_size)

            if file_entries == 0:
                errors.append("ZIP archive contains no files.")
            if total_uncompressed > max_uncompressed_bytes:
                errors.append(
                    f"Declared uncompressed size ({total_uncompressed:,} B) exceeds limit ({max_uncompressed_bytes:,} B)."
                )
            if total_uncompressed > RATIO_CHECK_THRESHOLD_BYTES and comp_size > 0:
                ratio = total_uncompressed / comp_size
                if ratio > max_ratio:
                    errors.append(
                        f"Suspicious ZIP compression ratio ({ratio:.1f}x > {max_ratio:.0f}x) — rejected as potential ZIP bomb."
                    )

            # Check CRC integrity across entries only if structure/limits look safe
            if not errors:
                bad_member = zf.testzip()
                if bad_member is not None:
                    errors.append(f"Corrupted ZIP member (CRC check failed): {bad_member}")
    except (zipfile.BadZipFile, OSError, RuntimeError, ValueError) as exc:
        errors.append(f"Corrupted or unreadable ZIP archive: {exc}")

    return ArchiveValidationReport(
        zip_path=zp,
        valid=len(errors) == 0,
        archive_sha256=sha,
        compressed_bytes=comp_size,
        uncompressed_bytes=total_uncompressed,
        entry_count=file_entries,
        errors=errors,
        warnings=warnings,
    )
