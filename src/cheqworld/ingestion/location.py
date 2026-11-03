"""Location resolution: submitted GPS / feed geometry first, then gazetteer place-name matching."""

import re

from cheqworld.core.geo import haversine_m, in_bbox
from cheqworld.core.text import nfc
from cheqworld.db import Database, mock_filter
from cheqworld.schemas.common import GeoPoint
from cheqworld.schemas.records import LocationInfo, PlaceCandidate, RawItem

GOOD_ACCURACY_M = 200
SAME_PLACE_M = 3_000  # candidates closer than this are treated as the same place


def match_places(text: str, places: list[dict]) -> list[PlaceCandidate]:
    """Pure function: find gazetteer names mentioned in the text."""
    lowered = nfc(text).casefold()
    found: dict[str, PlaceCandidate] = {}
    for place in places:
        for name in (nfc(n) for n in place.get("names_lower", [])):
            if len(name) < 3:
                continue
            if name.isascii():
                hit = re.search(r"\b" + re.escape(name) + r"\b", lowered) is not None
            else:
                hit = name in lowered
            if hit:
                found[place["_id"]] = PlaceCandidate(
                    place_id=place["_id"],
                    name=place["name"],
                    point=GeoPoint.model_validate(place["location"]),
                    district=place.get("district"),
                )
                break
    return list(found.values())


def _distinct_locations(cands: list[PlaceCandidate]) -> list[PlaceCandidate]:
    distinct: list[PlaceCandidate] = []
    for c in cands:
        if all(haversine_m(c.point.lat, c.point.lon, d.point.lat, d.point.lon) > SAME_PLACE_M
               for d in distinct):
            distinct.append(c)
    return distinct


async def resolve_location(db: Database, raw: RawItem, text: str, mock_mode: bool) -> LocationInfo:
    area = raw.extra.get("area_description")
    if raw.submitted_location:
        point = raw.submitted_location
        method = "submitted_gps" if raw.source.type == "user_report" else "feed"
        if not in_bbox(point.lat, point.lon):
            quality = "outside_coverage"
        elif raw.location_accuracy_m is not None and raw.location_accuracy_m <= GOOD_ACCURACY_M:
            quality = "good"
        else:
            quality = "approximate"
        return LocationInfo(point=point, accuracy_m=raw.location_accuracy_m, method=method,
                            quality=quality, place_text=raw.place_text, area_description=area)

    search_text = " ".join(t for t in (raw.place_text, text, area) if t)
    places = await db.places.find(
        mock_filter(mock_mode), {"name": 1, "names_lower": 1, "location": 1, "district": 1}
    ).limit(20_000).to_list(None)
    candidates = match_places(search_text, places)
    distinct = _distinct_locations(candidates)

    if len(distinct) == 1:
        return LocationInfo(point=distinct[0].point, method="gazetteer", quality="approximate",
                            place_text=raw.place_text, area_description=area,
                            candidates=candidates)
    if len(distinct) > 1:
        return LocationInfo(method="gazetteer", quality="ambiguous", place_text=raw.place_text,
                            area_description=area, candidates=candidates)
    return LocationInfo(quality="missing", place_text=raw.place_text, area_description=area)
