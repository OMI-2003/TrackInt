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

from cheqworld.config import PROJECT_ROOT
from cheqworld.config_files import PlaceRules, load_place_rules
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
# R2 (16 Dec 2026): an older import stored a closed way twice (outline w<id> + area a<2*id>).
# The outline copy is removed when its area copy is stored (a place only when no report uses it).
_DROP_OUTLINE_FACILITIES_SQL = text("""
    DELETE FROM facilities w USING facilities a
    WHERE w.source_id = 'osm_geofabrik' AND w.facility_key ~ '^osm:w[0-9]+$'
      AND a.facility_key = 'osm:a' || (2 * CAST(CASE WHEN w.facility_key ~ '^osm:w[0-9]+$'
                                             THEN substring(w.facility_key from 6) END AS bigint))
""")
_DROP_OUTLINE_PLACES_SQL = text("""
    DELETE FROM places w USING places a
    WHERE w.source_id = 'osm_geofabrik' AND w.place_key ~ '^osm:w[0-9]+$'
      AND a.place_key = 'osm:a' || (2 * CAST(CASE WHEN w.place_key ~ '^osm:w[0-9]+$'
                                          THEN substring(w.place_key from 6) END AS bigint))
      AND NOT EXISTS (SELECT 1 FROM event_place_candidates c WHERE c.place_id = w.id)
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


def landmark_kind(tags: dict[str, Any], rules: PlaceRules) -> str | None:
    """Landmark kind from config/places.yaml `landmark_kinds` (first match wins)."""
    for rule in rules.landmark_kinds:
        if all(str(tags.get(k)) in values for k, values in rule.tags.items()) and not any(
                str(tags.get(k)) in values for k, values in rule.not_tags.items()):
            return rule.kind
    return None


def _area_way_ids(features: list[dict[str, Any]]) -> set[str]:
    """osmium writes a closed way twice: the outline `w<id>` and the area `a<2*id>` (a relation's
    area is `a<2*id+1>`). Returns the way ids that also have an area, so the outline is skipped
    (R2, 16 Dec 2026: 102 hospitals and clinics were stored twice)."""
    out = set()
    for feat in features:
        fid = str(feat.get("id") or "")
        if fid[:1] == "a" and fid[1:].isdigit() and int(fid[1:]) % 2 == 0:
            out.add(f"w{int(fid[1:]) // 2}")
    return out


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


def parse_features(data: dict[str, Any], retrieved_at: datetime,
                   rules: PlaceRules | None = None) -> tuple[list[Facility], list[Place]]:
    """Facilities and places. With `rules` also landmarks (temples, lakes, peaks, stations...)
    and, inside rules.search_box, towns outside Uttarakhand: both `search_only` (place search;
    never a report's place). The import decides inside / outside the state."""
    facilities: list[Facility] = []
    places: list[Place] = []
    features = data.get("features", [])
    outlines = _area_way_ids(features)
    box = rules.search_box if rules and rules.search_box else None
    for feat in features:
        if str(feat.get("id") or "") in outlines:
            continue                    # the area copy of the same way is in the file
        tags = feat.get("properties", {}) or {}
        point = feature_point(feat.get("geometry") or {})
        name = tags.get("name") or tags.get("name:en")
        if not point or not name:
            continue
        near = in_bbox(*point)
        if not near and not (box and in_bbox(*point, bbox=box)):
            continue
        lat, lon = point
        geo = GeoPoint.from_latlon(lat, lon)
        osm_id = _osm_id(feat)
        key = f"osm:{osm_id}" if osm_id else f"name:{name}:{lat:.5f},{lon:.5f}"

        kind = facility_kind(tags) if near else None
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
        settlement = tags.get("place") in PLACE_KINDS
        landmark = None if settlement or rules is None else landmark_kind(tags, rules)
        if landmark and nfc(name).casefold().strip() in rules.landmark_skip_names:
            landmark = None             # "Glacier", "Helipad": a label, not a name
        kind_name = tags["place"] if settlement else landmark
        if not near and (rules is None or kind_name not in rules.outside_kinds):
            continue                    # outside Uttarakhand: only towns, stations, airports
        if settlement or landmark:
            alts = [n for n in (tags.get("name:hi"), tags.get("name:en"), tags.get("alt_name"),
                                tags.get("old_name")) if n and n != name]
            places.append(Place(
                place_key=key,
                name=name,
                alt_names=alts,
                names_lower=sorted({nfc(n).casefold() for n in [name, *alts]}),
                kind=kind_name,
                location=geo,
                district=tags.get("is_in:district") or tags.get("addr:district"),
                source=OSM_SOURCE,
                search_only=not settlement or not near,
            ))
    return facilities, places


async def import_geojson(engine: Engine, path: Path, retrieved_at: datetime | None = None,
                         rules: PlaceRules | None = None) -> dict[str, int | str]:
    """Upsert by stable key (OSM id), in one transaction.

    `retrieved_at` = the time the OSM data is valid up to (e.g. from `osmium fileinfo`). With
    state boundaries loaded, places outside Uttarakhand (+ margin) are skipped and every place
    gets its district from the boundary polygons (OSM rarely tags the district)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    rules = rules or load_place_rules(PROJECT_ROOT / "config")
    facilities, places = parse_features(data, retrieved_at or utcnow(), rules)
    async with engine.begin() as conn:
        has_state = (await conn.execute(text(
            "SELECT count(*) FROM admin_boundaries WHERE iso_code = 'IN-UK'"))).scalar_one()
        skipped = 0
        if has_state and places:
            inside = {int(r[0]) - 1 for r in await conn.execute(_INSIDE_STATE_SQL, {
                "lats": [p.location.lat for p in places],
                "lons": [p.location.lon for p in places],
                "margin": PLACE_STATE_MARGIN_M})}
            # Outside Uttarakhand: only rules.outside_kinds (Delhi, its stations), search only;
            # a same-named village in Uttar Pradesh is never matched to a report.
            kept = [p if i in inside else p.model_copy(update={"search_only": True})
                    for i, p in enumerate(places)
                    if i in inside or p.kind in rules.outside_kinds]
            skipped = len(places) - len(kept)
            places = kept
        await repo.upsert_facilities(conn, facilities)
        await repo.upsert_places(conn, places)
        removed = (await conn.execute(_DROP_OUTLINE_FACILITIES_SQL)).rowcount
        removed += (await conn.execute(_DROP_OUTLINE_PLACES_SQL)).rowcount
        districts = (await conn.execute(_FILL_DISTRICT_SQL)).rowcount if has_state else 0
        await repo.upsert_source_runtime(conn, "osm_geofabrik", last_import_at=utcnow(),
                                         last_import_file=path.name)
    return {"facilities": len(facilities), "places": len(places),
            "places_skipped_outside_uttarakhand": skipped, "places_district_set": districts,
            "places_search_only": sum(p.search_only for p in places),
            "outline_copies_removed": removed,
            "state_filter": "applied" if has_state else "skipped: no state boundary loaded"}
