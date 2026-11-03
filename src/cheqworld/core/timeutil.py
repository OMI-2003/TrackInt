"""Timestamp helpers. Everything is stored as timezone-aware UTC."""

import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def utcnow() -> datetime:
    return datetime.now(UTC)


def to_utc(dt: datetime, assume_tz=IST) -> tuple[datetime, bool]:
    """Return (utc_datetime, tz_was_assumed). Naive datetimes are interpreted in `assume_tz`."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=assume_tz).astimezone(UTC), True
    return dt.astimezone(UTC), False


def parse_datetime(value: str | None, assume_tz=UTC) -> datetime | None:
    """Parse ISO-8601 or RFC-2822 strings into aware UTC datetimes. Returns None if unparseable."""
    if not value:
        return None
    value = value.strip()
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
    return to_utc(dt, assume_tz)[0]


_OFFSET = re.compile(r"^([+-])(\d+)([mhd])$")


def shift(now: datetime, offset: str) -> datetime:
    """`shift(now, "+6h")` -> now + 6 hours. Used for rendering mock fixtures."""
    m = _OFFSET.match(offset)
    if not m:
        raise ValueError(f"Bad offset: {offset}")
    sign, amount, unit = m.groups()
    delta = {"m": timedelta(minutes=1), "h": timedelta(hours=1), "d": timedelta(days=1)}[unit]
    return now + (delta * int(amount) * (1 if sign == "+" else -1))
