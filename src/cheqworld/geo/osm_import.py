"""Import OpenStreetMap-derived GeoJSON into `facilities` and `places`.

Input: a GeoJSON FeatureCollection exported from an OSM extract (e.g. with osmium-tool from a
Geofabrik download - download requires approval). Attribution: (c) OpenStreetMap contributors,
ODbL 1.0. Imported records keep their OSM id and retrieval time.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from pymongo import UpdateOne

from cheqworld.core.enums import SourceType
from cheqworld.core.geo import centroid, in_bbox
from cheqworld.core.text import nfc
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Database
from cheqworld.schemas.common import GeoPoint, SourceRef
from cheqworld.schemas.records import Facility, Place

OSM_SOURCE = SourceRef(
    id="osm_geofabrik",
    name="OpenStreetMap",
    type=SourceType.RECOGNIZED_ORG,
    attribution="(c) OpenStreetMap contributors",
    url="https://www.openstreetmap.org/copyright",
    licence="ODbL-1.0",
)

PLACE_KINDS = {"city", "town", "village", "hamlet", "suburb", "locality"}


def facility_kind(tags: dict[str, Any]) -> str | None:
    amenity, emergency = tags.get("amenity"), tags.get("emergency")
    if amenity == "hospital" or tags.get("healthcare") == "hospital":
        return "hospital"
    if amenity in {"clinic", "doctors"} or tags.get("healthcare") in {"clinic", "centre"}:
        return "clinic"
    if amenity == "police":
        return "police"
    if amenity == "fire_station":
        return "fire_station"
    if amenity == "pharmacy":
        return "pharmacy"
    if tags.get("social_facility") == "shelter" or emergency == "shelter":
        return "shelter"
    if emergency == "assembly_point":
        return "assembly_point"
    return None


def feature_point(geometry: dict[str, Any]) -> tuple[float, float] | None:
    """(lat, lon) for Point / Polygon / MultiPolygon (vertex-average centroid of outer ring)."""
    gtype, coords = geometry.get("type"), geometry.get("coordinates")
    if not coords:
        return None
    if gtype == "Point":
        return coords[1], coords[0]
    if gtype == "Polygon":
        return centroid(coords[0])
    if gtype == "MultiPolygon":
        return centroid(coords[0][0])
    if gtype == "LineString":
        return centroid(coords)
    return None


def _osm_id(feature: dict[str, Any]) -> str | None:
    props = feature.get("properties", {})
    return str(feature.get("id") or props.get("@id") or props.get("osm_id") or "") or None


def parse_features(data: dict[str, Any], retrieved_at: datetime
                   ) -> tuple[list[Facility], list[Place]]:
    facilities: list[Facility] = []
    places: list[Place] = []
    for feat in data.get("features", []):
        tags = feat.get("properties", {}) or {}
        point = feature_point(feat.get("geometry") or {})
        name = tags.get("name") or tags.get("name:en")
        if not point or not name or not in_bbox(*point):
            continue
        lat, lon = point
        geo = GeoPoint.from_latlon(lat, lon)

        kind = facility_kind(tags)
        if kind:
            facilities.append(Facility(
                name=name,
                name_hi=tags.get("name:hi"),
                kind=kind,
                location=geo,
                address=tags.get("addr:full") or tags.get("addr:city"),
                phone=tags.get("phone") or tags.get("contact:phone"),
                website=tags.get("website"),
                source=OSM_SOURCE,
                source_retrieved_at=retrieved_at,
                osm_id=_osm_id(feat),
                notes="Mapped by OpenStreetMap contributors; details unverified.",
            ))
        if tags.get("place") in PLACE_KINDS:
            alts = [n for n in (tags.get("name:hi"), tags.get("name:en"), tags.get("alt_name"),
                                tags.get("old_name")) if n and n != name]
            places.append(Place(
                name=name,
                alt_names=alts,
                names_lower=sorted({nfc(n).casefold() for n in [name, *alts]}),
                kind=tags["place"],
                location=geo,
                district=tags.get("is_in:district") or tags.get("addr:district"),
                source=OSM_SOURCE,
            ))
    return facilities, places


async def import_geojson(db: Database, path: Path, retrieved_at: datetime | None = None
                         ) -> dict[str, int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    facilities, places = parse_features(data, retrieved_at or utcnow())

    def upsert(record, filt: dict | None) -> UpdateOne:
        doc = record.to_doc()
        doc_id = doc.pop("_id")
        return UpdateOne(filt or {"_id": doc_id},
                         {"$set": doc, "$setOnInsert": {"_id": doc_id}}, upsert=True)

    if facilities:
        await db.facilities.bulk_write(
            [upsert(f, {"osm_id": f.osm_id} if f.osm_id else None) for f in facilities]
        )
    if places:  # keyed by name + coordinates
        await db.places.bulk_write(
            [upsert(p, {"name": p.name, "location": p.location.model_dump()}) for p in places]
        )
    await db.sources.update_one({"_id": "osm_geofabrik"},
                                {"$set": {"last_import_at": utcnow(), "last_import_file": path.name}},
                                upsert=True)
    return {"facilities": len(facilities), "places": len(places)}
