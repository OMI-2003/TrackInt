import hashlib

from cheqworld.core.text import canonical


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def content_hash(text: str | None, media_hashes: list[str], url: str | None) -> str:
    """Exact-duplicate key: canonical text + media file hashes + source URL."""
    parts = [canonical(text or ""), *sorted(media_hashes), (url or "").strip().lower()]
    return sha256_text("\x1f".join(parts))
