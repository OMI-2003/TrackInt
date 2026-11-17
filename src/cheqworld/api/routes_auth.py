"""Staff login (moderators and admins) and account management (admin only).

Login returns a session token; send it as `Authorization: Bearer <token>` on moderator routes.
Every login, failed login, lock and account change is written to the audit log.
"""

from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

from cheqworld import staff
from cheqworld.api.deps import DB, SettingsDep
from cheqworld.auth import (
    SYSTEM_ACTOR,
    Actor,
    AdminActor,
    LoginTokenDep,
    ModeratorActor,
    login_token,
)
from cheqworld.core import audit
from cheqworld.core.enums import Role

router = APIRouter(prefix="/v1", tags=["auth"])

WRONG_LOGIN = "Wrong username or password."


class LoginIn(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=staff.MAX_PASSWORD)


class LoginOut(BaseModel):
    token: str
    token_type: str = "bearer"
    expires_at: datetime
    user: dict


class PasswordChangeIn(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=staff.MAX_PASSWORD)
    new_password: str = Field(..., min_length=1, max_length=staff.MAX_PASSWORD)


class StaffCreateIn(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)
    display_name: str = Field("", max_length=100)
    role: Role = Role.MODERATOR
    password: str = Field(..., min_length=1, max_length=staff.MAX_PASSWORD,
                          description="First password; the person should change it after "
                                      "logging in.")


class StaffUpdateIn(BaseModel):
    display_name: str | None = Field(None, max_length=100)
    role: Role | None = None
    is_active: bool | None = None


class PasswordResetIn(BaseModel):
    new_password: str = Field(..., min_length=1, max_length=staff.MAX_PASSWORD)


def _locked(until: datetime) -> HTTPException:
    return HTTPException(429, f"Too many wrong passwords. The account is locked until "
                              f"{until.isoformat(timespec='minutes')} (UTC).")


# ------------------------------------------------------------------------------- login

@router.post("/auth/login", response_model=LoginOut, summary="Log in (moderator or admin)")
async def login(body: LoginIn, engine: DB, settings: SettingsDep):
    async with engine.begin() as conn:  # failed attempts must be saved, so no exception here
        result = await staff.login(conn, settings, body.username, body.password)
        if result.ok:
            assert result.user is not None
            await audit.record(conn, Actor(id=result.user["username"],
                                           role=Role(result.user["role"])),
                               "staff.login", "staff_user", result.user_id or "")
        elif result.user_id:
            await audit.record(conn, SYSTEM_ACTOR, "staff.locked" if result.just_locked
                               else "staff.login_failed", "staff_user", result.user_id,
                               username=body.username.strip().lower()[:64])
    if not result.ok:
        if result.locked_until:
            raise _locked(result.locked_until)
        raise HTTPException(401, WRONG_LOGIN)
    return LoginOut(token=result.token, expires_at=result.expires_at, user=result.user)


@router.post("/auth/logout", summary="End this login session")
async def logout(engine: DB,
                 credentials: HTTPAuthorizationCredentials | None = LoginTokenDep,
                 actor: Actor = ModeratorActor):
    token = login_token(credentials)
    if not token:
        raise HTTPException(400, "Logout needs the login token ('Authorization: Bearer').")
    async with engine.begin() as conn:
        await staff.logout(conn, token)
        await audit.record(conn, actor, "staff.logout", "staff_user", actor.id)
    return {"logged_out": True}


@router.get("/auth/me", summary="Who is logged in")
async def me(engine: DB, actor: Actor = ModeratorActor):
    async with engine.connect() as conn:
        row = await staff.get_user(conn, actor.id)
    if row is None:  # a script key (X-API-Key), not a person's account
        return {"username": actor.id, "role": actor.role, "account": "api_key"}
    return {**staff.public_view(row), "account": "staff"}


@router.post("/auth/change-password", summary="Change your own password")
async def change_password(body: PasswordChangeIn, engine: DB,
                          credentials: HTTPAuthorizationCredentials | None = LoginTokenDep,
                          actor: Actor = ModeratorActor):
    async with engine.begin() as conn:
        row = await staff.get_user(conn, actor.id)
        if row is None:
            raise HTTPException(400, "Only staff accounts have a password.")
        if not staff.verify_password(body.current_password, row.password_hash):
            raise HTTPException(403, "Current password is wrong.")
        try:
            await staff.set_password(conn, actor.id, body.new_password,
                                     keep_token=login_token(credentials))
        except staff.StaffError as exc:
            raise HTTPException(422, str(exc)) from exc
        await audit.record(conn, actor, "staff.password_changed", "staff_user", row.id)
    return {"changed": True, "note": "Your other logins were ended."}


# ------------------------------------------------------------------- accounts (admin only)

@router.get("/staff", summary="List staff accounts (admin)")
async def list_staff(engine: DB, actor: Actor = AdminActor):
    async with engine.connect() as conn:
        return await staff.list_users(conn)


@router.post("/staff", status_code=201, summary="Add a moderator or admin (admin)")
async def create_staff(body: StaffCreateIn, engine: DB, actor: Actor = AdminActor):
    if body.role == Role.SYSTEM:
        raise HTTPException(422, "Role must be moderator or admin.")
    async with engine.begin() as conn:
        try:
            user = await staff.create_user(conn, body.username, body.display_name,
                                           body.role.value, body.password)
        except staff.StaffError as exc:
            raise HTTPException(422, str(exc)) from exc
        await audit.record(conn, actor, "staff.created", "staff_user", user["username"],
                           role=user["role"])
    return user


@router.patch("/staff/{username}", summary="Rename, change role, switch on/off (admin)")
async def update_staff(username: str, body: StaffUpdateIn, engine: DB,
                       actor: Actor = AdminActor):
    if body.role == Role.SYSTEM:
        raise HTTPException(422, "Role must be moderator or admin.")
    changes = body.model_dump(exclude_none=True)
    async with engine.begin() as conn:
        try:
            user = await staff.update_user(conn, username, display_name=body.display_name,
                                           role=body.role.value if body.role else None,
                                           is_active=body.is_active)
        except LookupError as exc:
            raise HTTPException(404, "No such account.") from exc
        except staff.StaffError as exc:
            raise HTTPException(409, str(exc)) from exc
        await audit.record(conn, actor, "staff.updated", "staff_user", user["username"],
                           **{k: str(v) for k, v in changes.items()})
    return user


@router.post("/staff/{username}/reset-password", summary="Set a new password (admin)")
async def reset_password(username: str, body: PasswordResetIn, engine: DB,
                         actor: Actor = AdminActor):
    async with engine.begin() as conn:
        try:
            await staff.set_password(conn, username, body.new_password)
        except LookupError as exc:
            raise HTTPException(404, "No such account.") from exc
        except staff.StaffError as exc:
            raise HTTPException(422, str(exc)) from exc
        await audit.record(conn, actor, "staff.password_reset", "staff_user",
                           username.strip().lower())
    return {"reset": True, "note": "All logins of this account were ended."}

