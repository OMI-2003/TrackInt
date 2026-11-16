"""Import OpenStreetMap-derived GeoJSON into `facilities` and `places`.

Input: a GeoJSON FeatureCollection exported from an OSM extract (e.g. with osmium-tool from a
Geofabrik download - download requires approval). Attribution: (c) OpenStreetMap contributors,
ODbL 1.0. Imported records keep their OSM id and retrieval time.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text

from cheqworld.core.enums import SourceType
from cheqworld.core.geo import centroid, in_bbox
from cheqworld.core.text import nfc
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Engine, repo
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
# Gazetteer places are kept only inside Uttarakhand plus this margin (border villages), so a
# same-named village in Uttar Pradesh or Himachal cannot be matched to a report. Facilities are
# kept for the whole extract box: a hospital just across the border can still be the nearest.
PLACE_STATE_MARGIN_M = 2_000.0

_INSIDE_STATE_SQL = text("""
    SELECT pt.i FROM unnest(CAST(:lats AS float8[]), CAST(:lons AS float8[]))
           WITH ORDINALITY AS pt(lat, lon, i)
    JOIN admin_boundaries b ON b.iso_code = 'IN-UK'
    WHERE ST_DWithin(b.area, ST_SetSRID(ST_MakePoint(pt.lon, pt.lat), 4326)::geography, :margin)
""")
_FILL_DISTRICT_SQL = text("""
    UPDATE places p SET district = b.name
    FROM admin_boundaries b
    WHERE b.admin_level = 5 AND b.state_name = 'Uttarakhand' AND p.source_id = 'osm_geofabrik'
      AND ST_Covers(b.area, p.location) AND p.district IS DISTINCT FROM b.name
""")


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
        osm_id = _osm_id(feat)
        key = f"osm:{osm_id}" if osm_id else f"name:{name}:{lat:.5f},{lon:.5f}"

        kind = facility_kind(tags)
        if kind:
            facilities.append(Facility(
                facility_key=key,
                name=name,
                name_hi=tags.get("name:hi"),
                kind=kind,
                location=geo,
                address=tags.get("addr:full") or tags.get("addr:city"),
                phone=tags.get("phone") or tags.get("contact:phone"),
                website=tags.get("website"),
                source=OSM_SOURCE,
                source_retrieved_at=retrieved_at,
                osm_id=osm_id,
                notes="Mapped by OpenStreetMap contributors; details unverified.",
            ))
        if tags.get("place") in PLACE_KINDS:
            alts = [n for n in (tags.get("name:hi"), tags.get("name:en"), tags.get("alt_name"),
                                tags.get("old_name")) if n and n != name]
            places.append(Place(
                place_key=key,
                name=name,
                alt_names=alts,
                names_lower=sorted({nfc(n).casefold() for n in [name, *alts]}),
                kind=tags["place"],
                location=geo,
                district=tags.get("is_in:district") or tags.get("addr:district"),
                source=OSM_SOURCE,
            ))
    return facilities, places


async def import_geojson(engine: Engine, path: Path, retrieved_at: datetime | None = None
                         ) -> dict[str, int | str]:
    """Upsert by stable key (OSM id), in one transaction.

    `retrieved_at` = the time the OSM data is valid up to (e.g. from `osmium fileinfo`). With
    state boundaries loaded, places outside Uttarakhand (+ margin) are skipped and every place
    gets its district from the boundary polygons (OSM rarely tags the district)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    facilities, places = parse_features(data, retrieved_at or utcnow())
    async with engine.begin() as conn:
        has_state = (await conn.execute(text(
            "SELECT count(*) FROM admin_boundaries WHERE iso_code = 'IN-UK'"))).scalar_one()
        skipped = 0
        if has_state and places:
            inside = {int(r[0]) - 1 for r in await conn.execute(_INSIDE_STATE_SQL, {
                "lats": [p.location.lat for p in places],
                "lons": [p.location.lon for p in places],
                "margin": PLACE_STATE_MARGIN_M})}
            skipped = len(places) - len(inside)
            places = [p for i, p in enumerate(places) if i in inside]
        await repo.upsert_facilities(conn, facilities)
        await repo.upsert_places(conn, places)
        districts = (await conn.execute(_FILL_DISTRICT_SQL)).rowcount if has_state else 0
        await repo.upsert_source_runtime(conn, "osm_geofabrik", last_import_at=utcnow(),
                                         last_import_file=path.name)
    return {"facilities": len(facilities), "places": len(places),
            "places_skipped_outside_uttarakhand": skipped, "places_district_set": districts,
            "state_filter": "applied" if has_state else "skipped: no state boundary loaded"}
