"""Role-based authentication for moderators and admins.

People log in with a username and password (`POST /v1/auth/login`, see staff.py) and send the
session token as `Authorization: Bearer <token>`.

Scripts may instead send `X-API-Key`; the API_KEYS env var holds
"role:actor_id:sha256hex,..." (only hashes are stored). Public endpoints (report submission,
alerts, facilities) need neither.
"""

import hashlib
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer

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


# Declared as security schemes (not plain header parameters) so /docs shows an "Authorize"
# button: browsers' API pages never send a parameter named "Authorization" themselves.
LOGIN_TOKEN = HTTPBearer(auto_error=False, scheme_name="Login token",
                         description="The `token` from POST /v1/auth/login (paste it without "
                                     "the word Bearer).")
API_KEY = APIKeyHeader(name="X-API-Key", auto_error=False, scheme_name="API key (scripts)",
                       description="Only for scripts (API_KEYS). People log in instead.")

LoginTokenDep = Security(LOGIN_TOKEN)
ApiKeyDep = Security(API_KEY)


def login_token(credentials: HTTPAuthorizationCredentials | None) -> str | None:
    return (credentials.credentials.strip() or None) if credentials else None


def require_roles(*roles: Role):
    allowed = set(roles) | {Role.ADMIN}

    async def dependency(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = LoginTokenDep,
        x_api_key: str | None = ApiKeyDep,
    ) -> Actor:
        token = login_token(credentials)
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
