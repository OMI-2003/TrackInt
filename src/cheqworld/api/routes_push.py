"""Sign a device up for push alerts (step 9C, approved by Omar 17 Nov 2026).

Public, no login: anyone may get safety warnings. The Firebase token is the device's address
and the proof of ownership (only someone holding it can change or delete the sign-up). No
name and no location are stored; districts decide what the device receives. Switching off
deletes the row at once. Changes are limited per sender (keyed hash, like reports).
"""

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from cheqworld import intake
from cheqworld.api.deps import Ctx
from cheqworld.auth import SYSTEM_ACTOR
from cheqworld.core import audit
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.risk.service import STATE
from cheqworld.schemas.common import new_id

router = APIRouter(prefix="/v1", tags=["push"])

ALL = "all"
# Per sender (keyed hash of the internet address). 200, not 20 (Omar, 18 Nov 2026): many mobile
# users in India share one address, and in a disaster many sign up at once. Re-sending the same
# settings (e.g. on every page load) is not counted.
CHANGES_PER_HOUR = 200
LIMIT_MESSAGE = ("Too many alert sign-up changes from this connection. Please try again in an "
                 "hour.")


class TokenIn(BaseModel):
    token: str = Field(..., min_length=10, max_length=4096,
                       description="Firebase registration token of this browser or app")


class PushSubscriptionIn(TokenIn):
    platform: Literal["web", "android", "ios"]
    districts: list[str] = Field(..., min_length=1, max_length=14,
                                 description='Uttarakhand district names, or ["all"]')
    language: Literal["en", "hi", "both"] = "both"


def _out(row) -> dict:
    return {"id": row["id"], "platform": row["platform"], "districts": list(row["districts"]),
            "language": row["language"], "created_at": row["created_at"]}


async def _valid_districts(conn: Conn, districts: list[str]) -> list[str]:
    b = t.admin_boundaries
    known = set((await conn.execute(select(b.c.name).where(
        b.c.admin_level == 5, b.c.state_name == STATE))).scalars())
    wanted = list(dict.fromkeys(d.strip() for d in districts if d.strip()))
    unknown = [d for d in wanted if d != ALL and d not in known]
    if unknown or not wanted:
        raise HTTPException(422, f"Unknown district(s): {', '.join(unknown) or '(none)'}. "
                                 f"Use 'all' or one of: {', '.join(sorted(known))}.")
    return [ALL] if ALL in wanted else wanted


async def _blocked(conn: Conn, sender: str, now) -> None:
    """A blocked sender gets the same polite wait message as reports (no 'blocked' leak)."""
    b = t.blocked_senders
    until = (await conn.execute(select(b.c.blocked_until).where(
        b.c.sender_hash == sender, b.c.blocked_until > now))).scalar_one_or_none()
    if until is not None:
        wait = min(int((until - now).total_seconds()), 24 * 3600)
        raise HTTPException(429, intake.WAIT_MESSAGE.format(minutes=max(1, wait // 60)),
                            headers={"Retry-After": str(wait)})


async def _limit(conn: Conn, sender: str, action: str, now) -> None:
    a = t.audit_log
    changes = (await conn.execute(select(func.count()).select_from(a).where(
        a.c.action.like("push.subscription.%"), a.c.target_id == sender,
        a.c.at > now - timedelta(hours=1)))).scalar_one()
    if changes >= CHANGES_PER_HOUR:
        raise HTTPException(429, LIMIT_MESSAGE, headers={"Retry-After": "3600"})
    await audit.record(conn, SYSTEM_ACTOR, f"push.subscription.{action}", "push_sender", sender)


def _sender(request: Request, ctx) -> str:
    return intake.sender_hash(intake.client_ip(request, ctx.settings), ctx.settings)


@router.post("/push/subscriptions", status_code=status.HTTP_201_CREATED,
             summary="Sign this device up for alerts (no login). Same token again = update")
async def subscribe(body: PushSubscriptionIn, request: Request, response: Response, ctx: Ctx):
    now, sender = utcnow(), _sender(request, ctx)
    ps = t.push_subscriptions
    async with ctx.engine.begin() as conn:
        await _blocked(conn, sender, now)
        districts = await _valid_districts(conn, body.districts)
        current = (await conn.execute(select(
            ps.c.platform, ps.c.districts, ps.c.language, ps.c.disabled_at)
            .where(ps.c.token == body.token))).first()
        unchanged = current is not None and current.disabled_at is None and (
            current.platform, list(current.districts), current.language) == (
            body.platform, districts, body.language)
        if not unchanged:
            await _limit(conn, sender, "saved", now)
        values = {"platform": body.platform, "districts": districts, "language": body.language,
                  "sender_hash": sender, "last_seen_at": now, "failure_count": 0,
                  "disabled_at": None, "disabled_reason": None}
        # One statement: two tabs signing up at the same moment cannot collide.
        stmt = (pg_insert(ps).values(id=new_id(), token=body.token, created_at=now, **values)
                .on_conflict_do_update(index_elements=[ps.c.token], set_=values)
                .returning(*ps.c, literal_column("(xmax = 0)").label("inserted")))
        row = (await conn.execute(stmt)).mappings().one()
    if not row["inserted"]:
        response.status_code = status.HTTP_200_OK
    return _out(row)


@router.put("/push/subscriptions", summary="Change districts or language of a signed-up device")
async def change(body: PushSubscriptionIn, request: Request, ctx: Ctx):
    now, sender = utcnow(), _sender(request, ctx)
    ps = t.push_subscriptions
    async with ctx.engine.begin() as conn:
        await _blocked(conn, sender, now)
        districts = await _valid_districts(conn, body.districts)
        row = (await conn.execute(update(ps).where(ps.c.token == body.token).values(
            platform=body.platform, districts=districts, language=body.language,
            sender_hash=sender, last_seen_at=now, failure_count=0, disabled_at=None,
            disabled_reason=None).returning(ps))).mappings().first()
        if row is None:
            raise HTTPException(404, "This device is not signed up.")
        await _limit(conn, sender, "updated", now)
    return _out(row)


@router.delete("/push/subscriptions", status_code=status.HTTP_204_NO_CONTENT,
               summary="Switch alerts off for this device (the sign-up is deleted)")
async def unsubscribe(body: TokenIn, ctx: Ctx):
    async with ctx.engine.begin() as conn:
        gone = (await conn.execute(delete(t.push_subscriptions).where(
            t.push_subscriptions.c.token == body.token))).rowcount
    if not gone:
        raise HTTPException(404, "This device is not signed up.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
