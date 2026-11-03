"""MongoDB access (PyMongo native async client) and index setup."""

from pymongo import ASCENDING, DESCENDING, AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from cheqworld.config import Settings

Database = AsyncDatabase


def create_client(settings: Settings) -> AsyncMongoClient:
    return AsyncMongoClient(settings.mongodb_uri, tz_aware=True, serverSelectionTimeoutMS=3000)


async def ensure_indexes(db: Database) -> None:
    await db.raw_items.create_index([("content_hash", ASCENDING)])
    await db.raw_items.create_index(
        [("source.id", ASCENDING), ("external_id", ASCENDING), ("is_mock", ASCENDING)],
        unique=True,
        partialFilterExpression={"external_id": {"$type": "string"}},
        name="uniq_source_external_id",
    )

    await db.events.create_index([("content_hash", ASCENDING)])
    await db.events.create_index([("location.point", "2dsphere")])
    await db.events.create_index([("timestamps.received_at", DESCENDING)])
    await db.events.create_index([("timing.classification", ASCENDING)])
    await db.events.create_index([("review.required", ASCENDING)])
    await db.events.create_index([("source.id", ASCENDING), ("source.type", ASCENDING)])
    await db.events.create_index([("incident_id", ASCENDING)])

    await db.incidents.create_index([("location", "2dsphere")])
    await db.incidents.create_index([("state", ASCENDING), ("published", ASCENDING)])

    await db.review_tasks.create_index(
        [("status", ASCENDING), ("priority", ASCENDING), ("created_at", ASCENDING)]
    )
    await db.review_tasks.create_index([("event_id", ASCENDING)])

    await db.audit_log.create_index([("target_id", ASCENDING), ("at", DESCENDING)])
    await db.facilities.create_index([("location", "2dsphere")])
    await db.facilities.create_index([("kind", ASCENDING)])
    await db.facilities.create_index([("osm_id", ASCENDING)])
    await db.places.create_index([("location", "2dsphere")])
    await db.places.create_index([("names_lower", ASCENDING)])
    await db.jobs.create_index([("name", ASCENDING), ("started_at", DESCENDING)])
    await db.evaluation_examples.create_index([("event_id", ASCENDING)])


def mock_filter(mock_mode: bool) -> dict:
    """In non-mock mode, mock records are always excluded from results."""
    return {} if mock_mode else {"is_mock": False}
