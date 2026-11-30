"""Incident notifications: every published incident and every later state change records a
message here; the background worker then pushes it to the district's signed-up devices
(notifications/deliver.py, step 9C). The status stays honest: "not_sent_channel_disabled"
until push is switched on, MOCK incidents "mock_logged". Never about a past event (hard rule
2; review fix 30 Nov 2026: one published before the POST check existed stays silent)."""

from cheqworld.core.enums import EventTiming
from cheqworld.db import Conn, repo
from cheqworld.schemas.records import Incident, NotificationRecord


async def notify_incident(conn: Conn, incident: Incident,
                          change_kind: str) -> NotificationRecord | None:
    if incident.timing == EventTiming.POST:
        return None
    title = f"{incident.publish_label or 'Update'}: {incident.title}"[:140]
    body = f"{change_kind} - state {incident.state}. Open CheqWorld for details and sources."

    status = "mock_logged" if incident.is_mock else "not_sent_channel_disabled"

    record = NotificationRecord(incident_id=incident.id, channel="fcm_web_push", status=status,
                                message_title=title, message_body=body, is_mock=incident.is_mock)
    await repo.insert_notification(conn, record)
    from cheqworld.notifications.deliver import queue_delivery

    await queue_delivery(conn, record.id)  # the worker sends it to the district's devices
    return record
