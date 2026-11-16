"""Role-based authentication for moderators and admins.

People log in with a username and password (`POST /v1/auth/login`, see staff.py) and send the
session token as `Authorization: Bearer <token>`.

Scripts may instead send `X-API-Key`; the API_KEYS env var holds
"role:actor_id:sha256hex,..." (only hashes are stored). Public endpoints (report submission,
alerts, facilities) need neither.
"""

import hashlib
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request, status

from cheqworld.core.enums import Role


@dataclass(frozen=True)
class Actor:
    id: str
    role: Role
    kind: str = "human"  # "human" | "system"


SYSTEM_ACTOR = Actor(id="system", role=Role.SYSTEM, kind="system")


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def parse_api_keys(raw: str) -> dict[str, Actor]:
    """Return {sha256_hash: Actor}. Placeholder entries from .env.example are ignored."""
    keys: dict[str, Actor] = {}
    for entry in (e.strip() for e in raw.split(",")):
        if not entry:
            continue
        parts = entry.split(":")
        if len(parts) != 3:
            raise ValueError("API_KEYS entries must look like role:actor_id:sha256hex")
        role, actor_id, digest = parts
        if digest.startswith("REPLACE_WITH"):
            continue
        if len(digest) != 64:
            raise ValueError(f"API key hash for '{actor_id}' is not a sha256 hex digest")
        keys[digest.lower()] = Actor(id=actor_id, role=Role(role))
    return keys


def bearer_token(authorization: str | None) -> str | None:
    if authorization and authorization[:7].lower() == "bearer ":
        return authorization[7:].strip() or None
    return None


def require_roles(*roles: Role):
    allowed = set(roles) | {Role.ADMIN}

    async def dependency(
        request: Request,
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
    ) -> Actor:
        token = bearer_token(authorization)
        if token:
            from cheqworld.staff import actor_for_token  # staff.py imports this module

            async with request.app.state.engine.connect() as conn:
                actor = await actor_for_token(conn, token)
            if actor is None:
                raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                                    "Login expired or ended; please log in again")
        elif x_api_key:
            actor = request.app.state.api_keys.get(hash_key(x_api_key))
            if actor is None:
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid API key")
        else:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                                "Log in first: send 'Authorization: Bearer <token>' from "
                                "POST /v1/auth/login")
        if actor.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role")
        return actor

    return Depends(dependency)


ModeratorActor = require_roles(Role.MODERATOR)
AdminActor = require_roles(Role.ADMIN)
