"""Recursive file scanner & duplicate detector over safely extracted ZIP contents."""

from __future__ import annotations

import hashlib
from pathlib import Path

from modules.universal_zip_importer.format_classifier import classify_file_format
from modules.universal_zip_importer.models import DetectedFile, ExtractedArchive


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def detect_files(extracted: ExtractedArchive) -> list[DetectedFile]:
    """Recursively classify every extracted file and flag `.pretty` dirs & duplicates."""
    root = extracted.workspace_dir
    detected: list[DetectedFile] = []
    seen_hashes: dict[str, str] = {}

    for p in sorted(
        (x for x in root.rglob("*") if x.is_file()),
        key=lambda x: (len(x.relative_to(root).parts), x.relative_to(root).as_posix().lower()),
    ):
        rel = p.relative_to(root).as_posix()
        rel_parts = p.relative_to(root).parts
        if "__MACOSX" in rel_parts:
            continue

        pretty_dir = ""
        for part in rel_parts[:-1]:
            if part.lower().endswith(".pretty"):
                pretty_dir = part

        digest = _sha256_file(p)
        dup_of = seen_hashes.get(digest, "")
        if not dup_of:
            seen_hashes[digest] = rel

        fkind, mismatch, detail = classify_file_format(p)
        detected.append(
            DetectedFile(
                path=p,
                relative_path=rel,
                extension=p.suffix.lower(),
                size_bytes=p.stat().st_size,
                sha256=digest,
                format_kind=fkind,
                extension_mismatch=mismatch,
                detail=detail,
                in_pretty_dir=pretty_dir,
                duplicate_of=dup_of,
            )
        )

    return detected
