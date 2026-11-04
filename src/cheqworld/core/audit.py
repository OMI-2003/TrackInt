from typing import Any

from cheqworld.auth import Actor
from cheqworld.db import Conn, repo
from cheqworld.schemas.records import AuditEntry


async def record(
    conn: Conn,
    actor: Actor,
    action: str,
    target_type: str,
    target_id: str,
    **details: Any,
) -> None:
    """Append-only audit trail (written in the caller's transaction). Never update or delete."""
    entry = AuditEntry(
        actor_id=actor.id,
        actor_role=str(actor.role),
        action=action,
        target_type=target_type,
        target_id=target_id,
        details=details,
    )
    await repo.insert_audit(conn, entry)
