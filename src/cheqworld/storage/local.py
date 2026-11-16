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

# ISO media containers (MP4, MOV, M4A, 3GP, HEIC) carry a box name at bytes 4-8.
_ISO_BOXES = {b"ftyp", b"moov", b"wide", b"mdat", b"free", b"skip"}
_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"heim", b"heis", b"hevm", b"hevs", b"mif1",
                b"msf1", b"avif"}


def _mp3(h: bytes) -> bool:
    return h[:3] == b"ID3" or (len(h) > 1 and h[0] == 0xFF and h[1] & 0xE0 == 0xE0)


def _adts(h: bytes) -> bool:
    return h[:3] == b"ID3" or (len(h) > 1 and h[0] == 0xFF and h[1] & 0xF6 == 0xF0)


SIGNATURES = {
    ".jpg": lambda h: h[:3] == b"\xff\xd8\xff",
    ".jpeg": lambda h: h[:3] == b"\xff\xd8\xff",
    ".png": lambda h: h[:8] == b"\x89PNG\r\n\x1a\n",
    ".webp": lambda h: h[:4] == b"RIFF" and h[8:12] == b"WEBP",
    ".heic": lambda h: h[4:8] == b"ftyp" and h[8:12] in _HEIF_BRANDS,
    ".mp3": _mp3,
    ".aac": _adts,
    ".m4a": lambda h: h[4:8] in _ISO_BOXES,
    ".mp4": lambda h: h[4:8] in _ISO_BOXES,
    ".mov": lambda h: h[4:8] in _ISO_BOXES,
    ".3gp": lambda h: h[4:8] in _ISO_BOXES,
    ".wav": lambda h: h[:4] == b"RIFF" and h[8:12] == b"WAVE",
    ".ogg": lambda h: h[:4] == b"OggS",
    ".opus": lambda h: h[:4] == b"OggS",
    ".amr": lambda h: h[:5] == b"#!AMR",
    ".webm": lambda h: h[:4] == b"\x1a\x45\xdf\xa3",
    ".pdf": lambda h: b"%PDF-" in h[:1024],
    ".docx": lambda h: h[:4] == b"PK\x03\x04",
    ".txt": lambda h: b"\x00" not in h,
}


def content_matches(ext: str, head: bytes) -> bool:
    """True if the file's first bytes look like the type its name claims (not just the name)."""
    check = SIGNATURES.get(ext)
    return bool(check and check(head))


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
                if size == 0 and not content_matches(ext, chunk[:4096]):
                    raise UploadRejected(f"The file's content is not a real {ext} file.")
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
