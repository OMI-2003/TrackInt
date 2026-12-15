"""The photo's own GPS position and time, from its EXIF data (Omar 15 Dec 2026).

Used only as help for the moderator, never as proof:
- no location sent -> the report uses the photo's GPS (said on the card);
- taken far from the reported place, or days before the report (an old forwarded photo) -> a
  hint on the card; a photo-only report with an old photo waits for the moderator.
The exact photo GPS is private like the reporter's own GPS (the public sees about 1 km).
Limits: config/alert_rules.yaml `photo_checks`. Phones often remove EXIF when sharing (e.g.
WhatsApp): then there is simply nothing to use.
"""

import logging
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from cheqworld.core.enums import ReportType
from cheqworld.schemas.records import MediaRef
from cheqworld.storage.local import resolve_media_path

log = logging.getLogger(__name__)

GPS_IFD, EXIF_IFD = 0x8825, 0x8769
DATETIME_ORIGINAL, OFFSET_ORIGINAL = 36867, 36881
IST = timezone(timedelta(hours=5, minutes=30))
SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic"}


def _degrees(dms, ref: str) -> float:
    d, m, s = (float(x) for x in dms)
    value = d + m / 60 + s / 3600
    return -value if ref in ("S", "W") else value


def _taken_at(raw: str, offset: str | None) -> datetime:
    local = datetime.strptime(raw.strip(), "%Y:%m:%d %H:%M:%S")
    if offset:   # e.g. "+05:30"
        sign = -1 if offset.startswith("-") else 1
        hh, mm = offset.lstrip("+-").split(":")
        tz = timezone(sign * timedelta(hours=int(hh), minutes=int(mm)))
    else:
        tz = IST     # no zone in the photo: a phone in India
    return local.replace(tzinfo=tz).astimezone(UTC)


def read_photo_meta(path: Path) -> dict[str, Any] | None:
    """{"lat", "lon", "taken_at" (ISO UTC)}, each None when missing; None when the photo has
    neither GPS nor time, or cannot be read."""
    try:
        from PIL import Image

        if path.suffix.lower() == ".heic":
            from cheqworld.extraction.pictures import open_heic_too

            open_heic_too()
        with Image.open(path) as im:
            exif = im.getexif()
            gps, extra = exif.get_ifd(GPS_IFD), exif.get_ifd(EXIF_IFD)
    except Exception:  # noqa: BLE001 - not a readable photo: nothing to use
        return None
    lat = lon = taken = None
    try:
        if gps.get(2) and gps.get(4):
            lat = round(_degrees(gps[2], gps.get(1, "N")), 6)
            lon = round(_degrees(gps[4], gps.get(3, "E")), 6)
            if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
                lat = lon = None
    except Exception:  # noqa: BLE001 - odd GPS values: ignore them
        lat = lon = None
    try:
        if extra.get(DATETIME_ORIGINAL):
            taken = _taken_at(str(extra[DATETIME_ORIGINAL]), extra.get(OFFSET_ORIGINAL))
    except Exception:  # noqa: BLE001 - odd time: ignore it
        taken = None
    if lat is None and taken is None:
        return None
    return {"lat": lat, "lon": lon, "taken_at": taken.isoformat() if taken else None}


PHOTO_DEFAULTS = {"far_km": 5.0, "old_days": 2.0}
FUTURE_SLACK = timedelta(hours=1)   # a phone clock a little ahead is fine


def photo_settings(rules) -> dict[str, float]:
    """config/alert_rules.yaml `photo_checks`, each missing key = its default (review)."""
    cfg = (getattr(rules, "raw", None) or {}).get("photo_checks") or {}
    return {k: float(cfg.get(k, v)) for k, v in PHOTO_DEFAULTS.items()}


def taken_when(meta: dict[str, Any] | None, received_at: datetime) -> datetime | None:
    """The photo's time, or None when missing or in the future (a wrong phone clock)."""
    if not meta or not meta.get("taken_at"):
        return None
    taken = datetime.fromisoformat(meta["taken_at"])
    return None if taken > received_at + FUTURE_SLACK else taken


def fresh(meta: dict[str, Any] | None, received_at: datetime, old_days: float) -> bool:
    """Taken within `old_days` before the report (review I1: only then may its GPS be the
    report's place; an old or undated photo's GPS may be someone else's place, long ago)."""
    taken = taken_when(meta, received_at)
    return taken is not None and taken >= received_at - timedelta(days=old_days)


def photo_meta_for(media: list[MediaRef], media_root: Path) -> dict[str, Any] | None:
    """GPS and time of the report's first photo that has any."""
    for m in media:
        if m.kind != ReportType.PHOTO:
            continue
        path = resolve_media_path(media_root, m.stored_path)
        if path.suffix.lower() in SUFFIXES and (meta := read_photo_meta(path)) is not None:
            return meta
    return None
