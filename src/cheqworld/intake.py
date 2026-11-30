"""Safe intake for community reports: per-sender limits, blocks, disk guard, spam signals.

Privacy: the sender's IP address is never stored. Only a keyed hash (HMAC-SHA256 with
INTAKE_HASH_SECRET) goes into `report_senders`, which is enough to count and block, and those
rows are deleted after SENDER_HASH_RETENTION_DAYS (`cleanup`, run hourly by the worker).

There is deliberately no limit for all senders together: in a real disaster many genuine people
report at the same time.
"""

import hashlib
import hmac
import logging
import re
import secrets
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Request
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from cheqworld.config import Settings
from cheqworld.core.enums import ReportType
from cheqworld.db import Conn
from cheqworld.db import tables as t

log = logging.getLogger(__name__)

WAIT_MESSAGE = ("You have sent several reports in a short time. Please try again in about "
                "{minutes} minutes. This service is not an emergency line - in an emergency "
                "call 112.")
LOW_DISK_MESSAGE = ("Files cannot be accepted right now. Please send your report as text, or "
                    "try again later. In an emergency call 112.")
SPAM_LINKS_REASON = "possible_spam_links"
_LINK = re.compile(r"https?://|www\.", re.IGNORECASE)
_FALLBACK_SECRET = secrets.token_bytes(32)  # only when INTAKE_HASH_SECRET is not set
_REPORTER_ID = re.compile(r"[A-Za-z0-9_-]{16,128}")


class IntakeRefused(Exception):
    def __init__(self, status: int, message: str, retry_after_s: int | None = None):
        super().__init__(message)
        self.status, self.message, self.retry_after_s = status, message, retry_after_s


def max_upload_bytes(settings: Settings, kind: ReportType) -> int:
    mb = {ReportType.PHOTO: settings.max_photo_mb, ReportType.VOICE: settings.max_voice_mb,
          ReportType.DOCUMENT: settings.max_document_mb,
          ReportType.VIDEO: settings.max_video_mb}.get(kind, settings.max_document_mb)
    return mb * 1024 * 1024


def client_ip(request: Request, settings: Settings) -> str:
    if settings.trust_proxy_headers:
        # Our own proxy APPENDS the address it saw; entries before it come from the client
        # and can be forged, so only the last one identifies the sender.
        forwarded = request.headers.get("x-forwarded-for", "")
        if last := forwarded.split(",")[-1].strip():
            return last
    return request.client.host if request.client else "unknown"


def _hash_key(settings: Settings) -> bytes:
    if settings.intake_hash_secret:
        return settings.intake_hash_secret.encode("utf-8")
    log.warning("INTAKE_HASH_SECRET is not set: sender hashes and reporter points reset on "
                "every restart")
    return _FALLBACK_SECRET


def sender_hash(ip: str, settings: Settings) -> str:
    return hmac.new(_hash_key(settings), ip.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


# ------------------------------------------------- reporter ID (reporter rewards, 30 Nov 2026)
# The app makes a random ID once, keeps it on the device and sends it as X-Reporter-Id. Only a
# keyed hash is stored (another prefix than the IP hash, so the two cannot be matched), and it
# is kept long-term: points and tags are worked out from it (review/rewards.py). A missing or
# malformed ID is ignored; a report is never refused because of it.

def valid_reporter_id(value: str | None) -> str | None:
    value = (value or "").strip()
    return value if _REPORTER_ID.fullmatch(value) else None


def reporter_hash(reporter_id: str, settings: Settings) -> str:
    message = b"reporter:" + reporter_id.encode("utf-8")
    return hmac.new(_hash_key(settings), message, hashlib.sha256).hexdigest()[:32]


async def record_reporter(conn: Conn, raw_item_id: str, reporter: str, now: datetime) -> None:
    r = t.reporters
    await conn.execute(insert(r).values(reporter_hash=reporter, first_seen_at=now,
                                        last_seen_at=now)
                       .on_conflict_do_update(index_elements=[r.c.reporter_hash],
                                              set_={"last_seen_at": now}))
    await conn.execute(t.report_reporters.insert().values(
        raw_item_id=raw_item_id, reporter_hash=reporter, received_at=now))


async def check_sender(conn: Conn, settings: Settings, sender: str, now: datetime) -> None:
    """Refuse (HTTP 429) a blocked sender or one over its limits. The message is the same in
    both cases, so a blocked sender is not told about the block."""
    b = t.blocked_senders
    until = (await conn.execute(select(b.c.blocked_until).where(
        b.c.sender_hash == sender, b.c.blocked_until > now))).scalar_one_or_none()
    if until is not None:
        wait = min(int((until - now).total_seconds()), 24 * 3600)
        raise IntakeRefused(429, WAIT_MESSAGE.format(minutes=max(1, wait // 60)), wait)

    rs = t.report_senders
    window = timedelta(minutes=settings.report_limit_window_minutes)
    for span, limit in ((window, settings.report_limit_per_window),
                        (timedelta(days=1), settings.report_limit_per_day)):
        rows = (await conn.execute(
            select(func.count(), func.min(rs.c.received_at))
            .where(rs.c.sender_hash == sender, rs.c.received_at > now - span))).one()
        count, oldest = rows
        if count >= limit:
            wait = int((oldest + span - now).total_seconds()) + 1
            raise IntakeRefused(429, WAIT_MESSAGE.format(minutes=max(1, -(-wait // 60))),
                                max(wait, 1))


def check_disk(settings: Settings) -> None:
    path = Path(settings.media_dir)
    while not path.exists() and path != path.parent:
        path = path.parent
    free_gb = shutil.disk_usage(path).free / 1024**3
    if free_gb < settings.min_free_disk_gb:
        log.error("Uploads refused: %.1f GB free, below MIN_FREE_DISK_GB=%s", free_gb,
                  settings.min_free_disk_gb)
        raise IntakeRefused(503, LOW_DISK_MESSAGE)


async def recent_repeat(conn: Conn, sender: str, content_hash: str, now: datetime
                        ) -> str | None:
    """The id of the same report (same text and files) from the same sender in the last day."""
    rs, r = t.report_senders, t.raw_items
    return (await conn.execute(
        select(r.c.id).join(rs, rs.c.raw_item_id == r.c.id)
        .where(rs.c.sender_hash == sender, r.c.content_hash == content_hash,
               rs.c.received_at > now - timedelta(days=1))
        .order_by(rs.c.received_at).limit(1))).scalar_one_or_none()


def spam_signals(text: str | None, settings: Settings) -> list[str]:
    if text and len(_LINK.findall(text)) > settings.spam_max_links:
        return [SPAM_LINKS_REASON]
    return []


async def record_sender(conn: Conn, raw_item_id: str, sender: str, now: datetime) -> None:
    await conn.execute(t.report_senders.insert().values(
        raw_item_id=raw_item_id, sender_hash=sender, received_at=now))


async def sender_of(conn: Conn, raw_item_id: str) -> str | None:
    rs = t.report_senders
    return (await conn.execute(select(rs.c.sender_hash).where(
        rs.c.raw_item_id == raw_item_id))).scalar_one_or_none()


async def cleanup(conn: Conn, settings: Settings, now: datetime) -> dict[str, int]:
    """Delete sender hashes past retention and blocks that have ended."""
    cutoff = now - timedelta(days=settings.sender_hash_retention_days)
    senders = (await conn.execute(delete(t.report_senders).where(
        t.report_senders.c.received_at < cutoff))).rowcount
    blocks = (await conn.execute(delete(t.blocked_senders).where(
        t.blocked_senders.c.blocked_until < now))).rowcount
    # Push sign-ups (step 9C): the same retention for their sender hashes.
    a, ps = t.audit_log, t.push_subscriptions
    signups = (await conn.execute(delete(a).where(
        a.c.action.like("push.subscription.%"), a.c.at < cutoff))).rowcount
    await conn.execute(update(ps).where(ps.c.last_seen_at < cutoff,
                                        ps.c.sender_hash.isnot(None)).values(sender_hash=None))
    return {"sender_hashes_deleted": senders, "expired_blocks_deleted": blocks,
            "push_signup_records_deleted": signups}
