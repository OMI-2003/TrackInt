from datetime import datetime
from typing import Any, Literal, Self
from uuid import uuid4

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from cheqworld.core.enums import SourceType


def new_id() -> str:
    return uuid4().hex


class Model(BaseModel):
    # use_enum_values: enums are stored as plain strings, which BSON encodes directly.
    model_config = ConfigDict(populate_by_name=True, use_enum_values=True, validate_default=True)


class Doc(Model):
    """A MongoDB document. Python field `id` <-> Mongo `_id` (string UUID)."""

    id: str = Field(default_factory=new_id, validation_alias=AliasChoices("id", "_id"))

    def to_doc(self) -> dict[str, Any]:
        doc = self.model_dump(mode="python")
        doc["_id"] = doc.pop("id")
        return doc

    @classmethod
    def from_doc(cls, doc: dict[str, Any]) -> Self:
        return cls.model_validate(doc)


class GeoPoint(Model):
    """GeoJSON Point. Coordinates are [longitude, latitude] (GeoJSON order)."""

    type: Literal["Point"] = "Point"
    coordinates: list[float]

    @field_validator("coordinates")
    @classmethod
    def _valid(cls, v: list[float]) -> list[float]:
        if len(v) != 2:
            raise ValueError("coordinates must be [lon, lat]")
        lon, lat = v
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError("coordinates out of range")
        return [float(lon), float(lat)]

    @classmethod
    def from_latlon(cls, lat: float, lon: float) -> "GeoPoint":
        return cls(coordinates=[lon, lat])

    @property
    def lat(self) -> float:
        return self.coordinates[1]

    @property
    def lon(self) -> float:
        return self.coordinates[0]


class SourceRef(Model):
    id: str
    name: str
    type: SourceType
    attribution: str | None = None
    url: str | None = None
    licence: str | None = None


class Timestamps(Model):
    """Separate timestamps - never merged (safety rule).

    received_at  - when CheqWorld received/stored the item
    retrieved_at - when a connector fetched it from the provider (feeds only)
    published_at - when the source published it
    event_time / event_time_end - when the event itself (claimed) started / ended
    effective_at / onset_at / expires_at - CAP warning validity fields
    """

    received_at: datetime
    retrieved_at: datetime | None = None
    published_at: datetime | None = None
    event_time: datetime | None = None
    event_time_end: datetime | None = None
    effective_at: datetime | None = None
    onset_at: datetime | None = None
    expires_at: datetime | None = None


class Signal(Model):
    code: str
    severity: Literal["info", "warning"] = "warning"
    message: str
