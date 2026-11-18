"""Notification dispatch. FCM web push is NOT configured in this stage (needs a Firebase project,
which is a cloud resource requiring approval). Every attempted notification is recorded with an
honest status so nothing is silently claimed as sent.
"""

from cheqworld.db import Conn, repo
from cheqworld.schemas.records import Incident, NotificationRecord


async def notify_incident(conn: Conn, incident: Incident, change_kind: str) -> NotificationRecord:
    title = f"{incident.publish_label or 'Update'}: {incident.title}"[:140]
    body = f"{change_kind} - state {incident.state}. Open CheqWorld for details and sources."

    # Real FCM sending is added only after the Firebase project is approved (FCM_ENABLED is
    # currently ignored on purpose).
    status = "mock_logged" if incident.is_mock else "not_sent_channel_disabled"

    record = NotificationRecord(incident_id=incident.id, channel="fcm_web_push", status=status,
                                message_title=title, message_body=body, is_mock=incident.is_mock)
    await repo.insert_notification(conn, record)
    from cheqworld.notifications.deliver import queue_delivery

    await queue_delivery(conn, record.id)  # the worker sends it to the district's devices
    return record
