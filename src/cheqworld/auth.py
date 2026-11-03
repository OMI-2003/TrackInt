"""Simple role-based API-key authentication for moderators and admins.

API_KEYS env var: "role:actor_id:sha256hex,role:actor_id:sha256hex". Only hashes are stored.
Public endpoints (report submission, alerts, facilities) need no key.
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


def require_roles(*roles: Role):
    allowed = set(roles) | {Role.ADMIN}

    async def dependency(
        request: Request, x_api_key: str | None = Header(default=None)
    ) -> Actor:
        if not x_api_key:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing X-API-Key header")
        actor = request.app.state.api_keys.get(hash_key(x_api_key))
        if actor is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid API key")
        if actor.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role")
        return actor

    return Depends(dependency)


ModeratorActor = require_roles(Role.MODERATOR)
AdminActor = require_roles(Role.ADMIN)
