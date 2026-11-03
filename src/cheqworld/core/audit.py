from typing import Any

from cheqworld.auth import Actor
from cheqworld.db import Database
from cheqworld.schemas.records import AuditEntry


async def record(
    db: Database,
    actor: Actor,
    action: str,
    target_type: str,
    target_id: str,
    **details: Any,
) -> None:
    """Append-only audit trail. Never update or delete audit entries."""
    entry = AuditEntry(
        actor_id=actor.id,
        actor_role=str(actor.role),
        action=action,
        target_type=target_type,
        target_id=target_id,
        details=details,
    )
    await db.audit_log.insert_one(entry.to_doc())
