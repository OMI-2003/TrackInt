"""Location resolution: submitted GPS / feed geometry first, then gazetteer place-name matching."""

import re

from sqlalchemy import select

from cheqworld.config_files import PlaceRules
from cheqworld.core.geo import haversine_m, in_bbox
from cheqworld.core.text import nfc
from cheqworld.db import Conn, mock_clause
from cheqworld.db import tables as t
from cheqworld.geo.boundaries import BORDER_MARGIN_M, check_point
from cheqworld.schemas.common import GeoPoint
from cheqworld.schemas.records import LocationInfo, PlaceCandidate, RawItem

GOOD_ACCURACY_M = 200
SAME_PLACE_M = 3_000  # candidates closer than this are treated as the same place


def match_places(text: str, places: list[dict],
                 rules: PlaceRules | None = None) -> list[PlaceCandidate]:
    """Pure function: find gazetteer names mentioned in the text.

    Places are dicts with "id", "name", "names_lower", "location" (GeoJSON), "district" and
    optionally "kind". With `rules` (config/places.yaml): a name that is an everyday word
    ("rain", "ghat", "बंद") is never matched on its own, and when a city or town matches,
    smaller places (villages, hamlets...) in OTHER districts are dropped.
    """
    lowered = nfc(text).casefold()
    found: dict[str, PlaceCandidate] = {}
    kinds: dict[str, str | None] = {}
    spans: dict[str, list[tuple[int, int]]] = {}
    for place in places:
        for name in (nfc(n) for n in place.get("names_lower", [])):
            if len(name) < 3 or (rules and name.casefold() in rules.ignore):
                continue
            pattern = (r"\b" + re.escape(name) + r"\b") if name.isascii() else re.escape(name)
            where = [m.span() for m in re.finditer(pattern, lowered)]
            if where:
                found[place["id"]] = PlaceCandidate(
                    place_id=place["id"],
                    name=place["name"],
                    point=GeoPoint.model_validate(place["location"]),
                    district=place.get("district"),
                )
                kinds[place["id"]] = place.get("kind")
                spans[place["id"]] = where
                break
    # Longest name wins: "Pauri" found ONLY inside "Har ki Pauri" is not a separate place; but
    # "between Haldwani and Chhoti Haldwani" names both (Haldwani also appears on its own).
    for pid, mine in list(spans.items()):
        others = [s for other, ss in spans.items() if other != pid for s in ss]
        if all(any(o[0] <= a and b <= o[1] and (o[1] - o[0]) > (b - a) for o in others)
               for a, b in mine):
            found.pop(pid)
            kinds.pop(pid)
    big_districts = {found[pid].district for pid, k in kinds.items() if rules and k in
                     rules.big_kinds}
    if big_districts:
        # A small place is dropped only when the named town is in another district (a far-away
        # namesake). "Dharali village in Uttarkashi district" keeps Dharali for the moderator.
        return [c for pid, c in found.items()
                if kinds[pid] not in rules.small_kinds
                or (c.district is not None and c.district in big_districts)]
    return list(found.values())


def _distinct_locations(cands: list[PlaceCandidate]) -> list[PlaceCandidate]:
    distinct: list[PlaceCandidate] = []
    for c in cands:
        if all(haversine_m(c.point.lat, c.point.lon, d.point.lat, d.point.lon) > SAME_PLACE_M
               for d in distinct):
            distinct.append(c)
    return distinct


async def resolve_location(conn: Conn, raw: RawItem, text: str, mock_mode: bool,
                           rules: PlaceRules | None = None) -> LocationInfo:
    area = raw.extra.get("area_description")
    if raw.submitted_location:
        point = raw.submitted_location
        method = "submitted_gps" if raw.source.type == "user_report" else "feed"
        # Real state boundary when loaded (OSM); otherwise the rough rectangle as before.
        margin = max(BORDER_MARGIN_M, raw.location_accuracy_m or 0)
        border = await check_point(conn, point.lat, point.lon, margin_m=margin)
        outside = (border.status == "outside") if border else not in_bbox(point.lat, point.lon)
        if outside:
            quality = "outside_coverage"
        elif raw.location_accuracy_m is not None and raw.location_accuracy_m <= GOOD_ACCURACY_M:
            quality = "good"
        else:
            quality = "approximate"
        return LocationInfo(point=point, accuracy_m=raw.location_accuracy_m, method=method,
                            quality=quality, place_text=raw.place_text, area_description=area,
                            district=border.district if border else None,
                            border_check=border.status if border else "unchecked")

    # Official warnings that name districts (or the whole state) instead of giving a shape.
    if raw.extra.get("area_scope") in {"districts", "state"}:
        districts = raw.extra.get("affected_districts") or []
        described = (", ".join(districts) + " (Uttarakhand)") if districts \
            else "Uttarakhand (districts not specified)"
        return LocationInfo(method="feed_area", quality="area", place_text=raw.place_text,
                            area_description=described)

    search_text = " ".join(x for x in (raw.place_text, text, area) if x)
    p = t.places
    rows = await conn.execute(
        select(p.c.id, p.c.name, p.c.names_lower, p.c.location, p.c.district, p.c.kind)
        .where(mock_clause(p.c.is_mock, mock_mode), p.c.search_only.is_(False)).limit(20_000)
    )
    candidates = match_places(search_text, [dict(r) for r in rows.mappings()], rules)
    distinct = _distinct_locations(candidates)

    if len(distinct) == 1:
        return LocationInfo(point=distinct[0].point, method="gazetteer", quality="approximate",
                            place_text=raw.place_text, area_description=area,
                            candidates=candidates)
    if len(distinct) > 1:
        return LocationInfo(method="gazetteer", quality="ambiguous", place_text=raw.place_text,
                            area_description=area, candidates=candidates)
    return LocationInfo(quality="missing", place_text=raw.place_text, area_description=area)
