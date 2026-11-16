"""Staff accounts: moderators and admins log in with a username and password.

- Passwords are stored only as scrypt hashes (Python standard library, no extra package).
- A login returns a random session token (sent as `Authorization: Bearer <token>`); only its
  SHA-256 hash is stored. Sessions expire after SESSION_HOURS and end on logout.
- LOGIN_MAX_FAILURES wrong passwords in a row lock the account for LOGIN_LOCK_MINUTES.
- Accounts are disabled, never deleted, so audit entries keep pointing at a real person.
- The last active admin can never be disabled or demoted (nobody could manage accounts then).

The functions take an open connection; the caller owns the transaction.
"""

import base64
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update

from cheqworld.auth import Actor
from cheqworld.config import Settings
from cheqworld.core.enums import Role
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn
from cheqworld.db import tables as t
from cheqworld.schemas.common import new_id

STAFF_ROLES = {Role.MODERATOR.value, Role.ADMIN.value}
USERNAME_RE = re.compile(r"^[a-z][a-z0-9._-]{2,31}$")
MIN_PASSWORD, MAX_PASSWORD = 12, 256
TOKEN_PREFIX = "cws_"

# scrypt cost: about 32 MB and ~0.1 s per check on a laptop, slow enough to resist guessing.
_N, _R, _P, _DKLEN = 2**15, 8, 1, 32
_MAXMEM = 64 * 1024 * 1024


class StaffError(ValueError):
    """A request about an account that cannot be done (shown to the admin as HTTP 4xx)."""


# ------------------------------------------------------------------------------ passwords

def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P,
                            maxmem=_MAXMEM, dklen=_DKLEN)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        got = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n),
                             r=int(r), p=int(p), maxmem=_MAXMEM, dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


# Checked when the username does not exist, so a wrong username takes as long as a wrong
# password and does not reveal which usernames exist.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def check_username(username: str) -> str:
    name = username.strip().lower()
    if not USERNAME_RE.match(name):
        raise StaffError("Username must be 3-32 characters: lowercase letters, digits, '.', "
                         "'_' or '-', starting with a letter.")
    return name


def check_password(password: str, username: str) -> None:
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise StaffError(f"Password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters long.")
    if password.strip().lower() == username.lower():
        raise StaffError("Password must not be the username.")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------- accounts

def public_view(row: Any) -> dict[str, Any]:
    """What the API shows about an account (never the password hash)."""
    return {"username": row.username, "display_name": row.display_name, "role": row.role,
            "is_active": row.is_active, "locked_until": row.locked_until,
            "last_login_at": row.last_login_at, "created_at": row.created_at}


async def get_user(conn: Conn, username: str):
    u = t.staff_users
    return (await conn.execute(select(u).where(u.c.username == username.strip().lower()))
            ).first()


async def list_users(conn: Conn) -> list[dict[str, Any]]:
    u = t.staff_users
    rows = await conn.execute(select(u).order_by(u.c.created_at))
    return [public_view(r) for r in rows]


async def create_user(conn: Conn, username: str, display_name: str, role: str,
                      password: str) -> dict[str, Any]:
    name = check_username(username)
    if role not in STAFF_ROLES:
        raise StaffError(f"Role must be one of {sorted(STAFF_ROLES)}.")
    check_password(password, name)
    if await get_user(conn, name):
        raise StaffError(f"Username '{name}' already exists.")
    await conn.execute(t.staff_users.insert().values(
        id=new_id(), username=name, display_name=display_name.strip() or name, role=role,
        password_hash=hash_password(password)))
    return public_view(await get_user(conn, name))


async def _active_admins(conn: Conn) -> int:
    u = t.staff_users
    return (await conn.execute(select(func.count()).select_from(u).where(
        u.c.role == Role.ADMIN.value, u.c.is_active.is_(True)))).scalar_one()


async def revoke_sessions(conn: Conn, user_id: str, keep_token: str | None = None) -> int:
    s = t.staff_sessions
    q = update(s).where(s.c.user_id == user_id, s.c.revoked_at.is_(None))
    if keep_token:
        q = q.where(s.c.token_hash != _token_hash(keep_token))
    return (await conn.execute(q.values(revoked_at=utcnow()))).rowcount


async def update_user(conn: Conn, username: str, *, display_name: str | None = None,
                      role: str | None = None, is_active: bool | None = None
                      ) -> dict[str, Any]:
    row = await get_user(conn, username)
    if row is None:
        raise LookupError(username)
    values: dict[str, Any] = {}
    if display_name is not None:
        values["display_name"] = display_name.strip() or row.username
    if role is not None:
        if role not in STAFF_ROLES:
            raise StaffError(f"Role must be one of {sorted(STAFF_ROLES)}.")
        values["role"] = role
    if is_active is not None:
        values["is_active"] = is_active
        if is_active:  # switching an account back on also clears a lock
            values.update(failed_logins=0, locked_until=None)
    losing_admin = row.role == Role.ADMIN.value and row.is_active and (
        values.get("role", row.role) != Role.ADMIN.value or values.get("is_active") is False)
    if losing_admin and await _active_admins(conn) <= 1:
        raise StaffError("This is the last active admin; add another admin first.")
    if values:
        await conn.execute(update(t.staff_users).where(t.staff_users.c.id == row.id)
                           .values(**values))
    if is_active is False:
        await revoke_sessions(conn, row.id)
    return public_view(await get_user(conn, row.username))


async def set_password(conn: Conn, username: str, new_password: str,
                       keep_token: str | None = None) -> None:
    """Set a new password, clear any lock and end the account's other sessions."""
    row = await get_user(conn, username)
    if row is None:
        raise LookupError(username)
    check_password(new_password, row.username)
    await conn.execute(update(t.staff_users).where(t.staff_users.c.id == row.id).values(
        password_hash=hash_password(new_password), password_changed_at=utcnow(),
        failed_logins=0, locked_until=None))
    await revoke_sessions(conn, row.id, keep_token=keep_token)


# ------------------------------------------------------------------------- login / session

@dataclass
class LoginResult:
    ok: bool
    token: str | None = None
    expires_at: datetime | None = None
    user: dict[str, Any] | None = None
    locked_until: datetime | None = None
    user_id: str | None = None      # set when the username exists (for the audit entry)
    just_locked: bool = False


async def login(conn: Conn, settings: Settings, username: str, password: str,
                now: datetime | None = None) -> LoginResult:
    """Check a password. Failed attempts are counted in the same transaction (commit it)."""
    now = now or utcnow()
    row = await get_user(conn, username)
    if row is None or not row.is_active:
        verify_password(password, _DUMMY_HASH)
        return LoginResult(ok=False, user_id=row.id if row else None)
    if row.locked_until and row.locked_until > now:
        return LoginResult(ok=False, locked_until=row.locked_until, user_id=row.id)
    users = t.staff_users
    if not verify_password(password, row.password_hash):
        failures = row.failed_logins + 1
        if failures >= settings.login_max_failures:
            until = now + timedelta(minutes=settings.login_lock_minutes)
            await conn.execute(update(users).where(users.c.id == row.id)
                               .values(failed_logins=0, locked_until=until))
            return LoginResult(ok=False, locked_until=until, user_id=row.id, just_locked=True)
        await conn.execute(update(users).where(users.c.id == row.id)
                           .values(failed_logins=failures))
        return LoginResult(ok=False, user_id=row.id)
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    expires = now + timedelta(hours=settings.session_hours)
    await conn.execute(update(users).where(users.c.id == row.id)
                       .values(failed_logins=0, locked_until=None, last_login_at=now))
    await conn.execute(t.staff_sessions.insert().values(
        id=new_id(), user_id=row.id, token_hash=_token_hash(token), created_at=now,
        expires_at=expires))
    return LoginResult(ok=True, token=token, expires_at=expires, user_id=row.id,
                       user=public_view(await get_user(conn, row.username)))


async def actor_for_token(conn: Conn, token: str, now: datetime | None = None) -> Actor | None:
    """The logged-in person for a session token, or None if expired, ended or disabled."""
    s, u = t.staff_sessions, t.staff_users
    row = (await conn.execute(
        select(u.c.username, u.c.role)
        .join(s, s.c.user_id == u.c.id)
        .where(s.c.token_hash == _token_hash(token), s.c.revoked_at.is_(None),
               s.c.expires_at > (now or utcnow()), u.c.is_active.is_(True)))).first()
    return Actor(id=row.username, role=Role(row.role)) if row else None


async def logout(conn: Conn, token: str) -> bool:
    s = t.staff_sessions
    result = await conn.execute(update(s).where(s.c.token_hash == _token_hash(token),
                                                s.c.revoked_at.is_(None))
                                .values(revoked_at=utcnow()))
    return result.rowcount > 0
