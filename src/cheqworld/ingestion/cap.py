"""Official CAP warning chains: link Updates and Cancels to the messages they refer to.

CAP messages form chains: Alert -> Update(s) -> Cancel. Each Update/Cancel lists the earlier
messages it refers to (`references`: space-separated "sender,identifier,sent"). Rules:
- messages linked by references form one chain; only its newest message (by `sent`) is current,
  every other message in the chain is superseded by it;
- a chain that contains a Cancel is withdrawn as a whole, the Cancel included;
- messages may arrive in any order (e.g. an Update before its Alert, or an older Update after a
  newer one); the result is the same.
Called in the same transaction that stores the message (ingestion/pipeline.py).
"""

import math
from datetime import datetime
from typing import Any

from sqlalchemy import exists, insert, select, tuple_, update

from cheqworld.core.enums import ReportType
from cheqworld.core.timeutil import parse_datetime
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.schemas.records import RawItem

MSG_TYPES = {"Alert", "Update", "Cancel", "Ack", "Error"}
CIRCLE_SIDES = 32
KM_PER_DEGREE_LAT = 111.32


def is_cap_message(raw: RawItem) -> bool:
    return (raw.report_type == ReportType.FEED_ITEM and bool(raw.external_id)
            and bool(raw.extra.get("sender")) and raw.extra.get("msg_type") in MSG_TYPES)


def parse_references(text: str | None) -> list[tuple[str, str, datetime | None]]:
    """CAP `references` -> [(sender, identifier, sent)]; malformed entries are skipped."""
    refs = []
    for entry in (text or "").split():
        parts = entry.split(",")
        if len(parts) >= 2 and parts[0] and parts[1]:
            refs.append((parts[0], parts[1], parse_datetime(parts[2]) if len(parts) > 2 else None))
    return refs


def _ring(coords: list[list[float]]) -> str | None:
    """GeoJSON-order [lon, lat] points -> closed WKT ring, or None if not a valid area."""
    points = [(float(c[0]), float(c[1])) for c in coords]
    if points and points[0] != points[-1]:
        points.append(points[0])
    if len(points) < 4:
        return None
    return "(" + ", ".join(f"{lon!r} {lat!r}" for lon, lat in points) + ")"


def _circle_ring(circle: str) -> str | None:
    """CAP circle "lat,lon radius_km" -> polygon ring approximating it."""
    try:
        centre, radius = circle.split()
        lat, lon = (float(v) for v in centre.split(","))
        radius_km = float(radius)
    except ValueError:
        return None
    if radius_km <= 0:
        return None
    dlat = radius_km / KM_PER_DEGREE_LAT
    dlon = radius_km / (KM_PER_DEGREE_LAT * max(math.cos(math.radians(lat)), 0.01))
    ring = [[lon + dlon * math.sin(2 * math.pi * i / CIRCLE_SIDES),
             lat + dlat * math.cos(2 * math.pi * i / CIRCLE_SIDES)] for i in range(CIRCLE_SIDES)]
    return _ring(ring)


def area_ewkt(polygons: list[list[list[float]]] | None, circles: list[str] | None) -> str | None:
    """The warning area as one EWKT MULTIPOLYGON (CAP polygons and circles), or None."""
    rings = [r for r in (_ring(p) for p in polygons or []) if r]
    rings += [r for r in (_circle_ring(c) for c in circles or []) if r]
    if not rings:
        return None
    return "SRID=4326;MULTIPOLYGON(" + ", ".join(f"({r})" for r in rings) + ")"


async def link_cap_message(conn: Conn, raw: RawItem) -> dict[str, Any]:
    """Store `raw` as a CAP message and link it into its chain. Returns the stored row values."""
    c, r = t.cap_messages, t.cap_references
    sender, identifier = raw.extra["sender"], raw.external_id
    msg_type, sent = raw.extra["msg_type"], raw.timestamps.published_at
    refs = parse_references(raw.extra.get("references"))

    targets = (await conn.execute(select(c.c.raw_item_id, c.c.thread_key).where(
        tuple_(c.c.sender, c.c.identifier).in_([(s, i) for s, i, _ in refs])
    ))).mappings().all() if refs else []
    successors = (await conn.execute(  # later messages already stored that refer to this one
        select(c.c.raw_item_id, c.c.thread_key)
        .join(r, r.c.raw_item_id == c.c.raw_item_id)
        .where(r.c.ref_sender == sender, r.c.ref_identifier == identifier)
    )).mappings().all()

    # A source without CAP references may name its chain (IMD district warnings, 14 Dec 2026:
    # "imd:<district>"), so its newest message replaces the older ones in the same way.
    own_key = raw.extra.get("chain_key") or f"{sender},{identifier}"
    if targets:
        thread_key = targets[0]["thread_key"]
    elif successors:
        thread_key = successors[0]["thread_key"]
    else:
        thread_key = own_key
    # Chains that turn out to be one (late-arriving links) are merged under one key.
    for other in {row["thread_key"] for row in [*targets, *successors]} - {thread_key}:
        await conn.execute(update(c).where(c.c.thread_key == other).values(thread_key=thread_key))

    values = {"raw_item_id": raw.id, "sender": sender, "identifier": identifier, "sent_at": sent,
              "msg_type": msg_type, "thread_key": thread_key,
              "area": area_ewkt(raw.extra.get("polygons"), raw.extra.get("circles"))}
    await conn.execute(insert(c).values(**values))
    if refs:
        await conn.execute(insert(r), [
            {"raw_item_id": raw.id, "position": i, "ref_sender": s, "ref_identifier": ident,
             "ref_sent_at": ref_sent}
            for i, (s, ident, ref_sent) in enumerate(refs)])

    # The newest message of the chain is current; every other one is superseded by it.
    newest = (await conn.execute(
        select(c.c.raw_item_id).where(c.c.thread_key == thread_key)
        .order_by(c.c.sent_at.desc().nulls_last(), c.c.created_at.desc()).limit(1)
    )).scalar_one()
    in_chain = c.c.thread_key == thread_key
    await conn.execute(update(c).where(in_chain, c.c.raw_item_id != newest)
                       .values(superseded_by=newest))
    await conn.execute(update(c).where(in_chain, c.c.raw_item_id == newest)
                       .values(superseded_by=None))

    cancelled = (await conn.execute(select(exists().where(
        in_chain, c.c.msg_type == "Cancel")))).scalar_one()
    if cancelled:
        await conn.execute(update(c).where(in_chain).values(withdrawn=True))
    return {**values, "current": newest, "withdrawn": cancelled}
