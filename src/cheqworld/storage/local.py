"""Local-disk evidence store (development). Files are stored unchanged, named by SHA-256.

Root defaults to ../Local-Tools/media-store (outside Git). Swap for object storage later
behind the same functions.
"""

import hashlib
import os
import re
import tempfile
from pathlib import Path

from fastapi import UploadFile

from cheqworld.core.enums import ReportType
from cheqworld.core.timeutil import utcnow
from cheqworld.schemas.records import MediaRef

CHUNK = 1024 * 1024

ALLOWED_EXTENSIONS: dict[ReportType, set[str]] = {
    ReportType.PHOTO: {".jpg", ".jpeg", ".png", ".webp", ".heic"},
    ReportType.VOICE: {".mp3", ".m4a", ".wav", ".ogg", ".opus", ".aac", ".amr"},
    ReportType.VIDEO: {".mp4", ".mov", ".3gp", ".webm"},
    ReportType.DOCUMENT: {".pdf", ".docx", ".txt", ".jpg", ".jpeg", ".png"},
}

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


class UploadRejected(ValueError):
    pass


def safe_filename(name: str | None) -> str | None:
    if not name:
        return None
    return _SAFE_NAME.sub("_", Path(name).name)[:120]


async def save_upload(upload: UploadFile, kind: ReportType, root: Path, max_bytes: int) -> MediaRef:
    ext = Path(upload.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS.get(kind, set()):
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS.get(kind, set())))
        raise UploadRejected(f"File type '{ext or 'unknown'}' not accepted for {kind}. "
                             f"Allowed: {allowed}")

    now = utcnow()
    subdir = root / f"{now:%Y}" / f"{now:%m}"
    subdir.mkdir(parents=True, exist_ok=True)

    digest, size = hashlib.sha256(), 0
    fd, tmp_name = tempfile.mkstemp(dir=subdir, suffix=".part")
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := await upload.read(CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise UploadRejected(f"File exceeds the {max_bytes // CHUNK} MB limit.")
                digest.update(chunk)
                out.write(chunk)
        if size == 0:
            raise UploadRejected("File is empty.")
        sha = digest.hexdigest()
        final = subdir / f"{sha}{ext}"
        if final.exists():
            os.remove(tmp_name)
        else:
            os.replace(tmp_name, final)
    except BaseException:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)
        raise

    return MediaRef(
        kind=kind,
        stored_path=str(final.relative_to(root)),
        sha256=sha,
        size_bytes=size,
        content_type=upload.content_type,
        original_filename=safe_filename(upload.filename),
    )


def resolve_media_path(root: Path, stored_path: str) -> Path:
    """Resolve a stored path, refusing anything that escapes the media root."""
    path = (root / stored_path).resolve()
    if not path.is_relative_to(root.resolve()):
        raise UploadRejected("Invalid media path")
    return path
