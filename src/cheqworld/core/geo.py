"""Small geometry helpers (no external GIS dependency)."""

import math

EARTH_RADIUS_M = 6_371_008.8

# Approximate Uttarakhand bounding box (lon_min, lat_min, lon_max, lat_max).
UTTARAKHAND_BBOX = (77.5, 28.7, 81.1, 31.5)

# CLAUDE.md hard rule 3: the public never sees a place more exactly than about 1 km.
PUBLIC_DECIMALS = 2


def coarse_point(point) -> dict | None:
    """A point (GeoPoint or GeoJSON dict) rounded to about 1 km for public output, as GeoJSON.
    Every public place of a report or incident goes through this (bug audit 30 Nov 2026)."""
    if point is None:
        return None
    lon, lat = point["coordinates"] if isinstance(point, dict) else point.coordinates
    return {"type": "Point",
            "coordinates": [round(lon, PUBLIC_DECIMALS), round(lat, PUBLIC_DECIMALS)]}


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def in_bbox(lat: float, lon: float, bbox=UTTARAKHAND_BBOX) -> bool:
    lon_min, lat_min, lon_max, lat_max = bbox
    return lon_min <= lon <= lon_max and lat_min <= lat <= lat_max


def _point_segment_m(lat, lon, a_lat, a_lon, b_lat, b_lon) -> float:
    # Local equirectangular projection around the point; accurate enough at km scale.
    k = math.cos(math.radians(lat))
    ax, ay = (a_lon - lon) * k, a_lat - lat
    bx, by = (b_lon - lon) * k, b_lat - lat
    dx, dy = bx - ax, by - ay
    seg2 = dx * dx + dy * dy
    t = 0.0 if seg2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / seg2))
    px, py = ax + t * dx, ay + t * dy
    return math.radians(math.hypot(px, py)) * EARTH_RADIUS_M


def point_to_polyline_m(lat: float, lon: float, coords: list[list[float]]) -> float:
    """Distance from a point to a GeoJSON LineString coordinate list ([lon, lat] pairs)."""
    if not coords:
        return math.inf
    if len(coords) == 1:
        return haversine_m(lat, lon, coords[0][1], coords[0][0])
    return min(
        _point_segment_m(lat, lon, a[1], a[0], b[1], b[0])
        for a, b in zip(coords, coords[1:], strict=False)
    )


def centroid(coords: list[list[float]]) -> tuple[float, float]:
    """Simple vertex-average centroid of [lon, lat] pairs -> (lat, lon)."""
    lon = sum(c[0] for c in coords) / len(coords)
    lat = sum(c[1] for c in coords) / len(coords)
    return lat, lon
