"""PostGIS column type and SQL helpers (no GeoAlchemy2/Shapely dependency).

`GeogPoint` stores a `geography(Point, 4326)` and round-trips GeoJSON dicts:
  write: {"type": "Point", "coordinates": [lon, lat]} or a GeoPoint -> ST_GeogFromText(EWKT)
  read:  ST_AsGeoJSON(column) -> {"type": "Point", "coordinates": [lon, lat]}

It is also registered as the reflected type for `geography` columns, so schema comparison
(Alembic, tests/test_db_migrations.py) sees each column's real subtype and SRID.
"""

import json
from typing import Any

from sqlalchemy import Text, func, literal
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.types import UserDefinedType


def _lonlat(value: Any) -> tuple[float, float]:
    coords = value["coordinates"] if isinstance(value, dict) else value.coordinates
    lon, lat = float(coords[0]), float(coords[1])
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError("coordinates out of range")
    return lon, lat


def point_ewkt(lat: float, lon: float) -> str:
    return f"SRID=4326;POINT({float(lon)!r} {float(lat)!r})"


class GeogPoint(UserDefinedType):
    """geography(<type>,4326). Points (the default) round-trip GeoJSON points as described above;
    other types (warning areas: GeogArea) are written as EWKT text and read back as GeoJSON."""

    cache_ok = True

    def __init__(self, geometry_type: str = "Point", srid: int | str = 4326):
        # Arguments also serve reflection (geography(<type>,<srid>)).
        self.geometry_type = geometry_type
        self.srid = int(srid)

    def get_col_spec(self, **kw: Any) -> str:
        return f"geography({self.geometry_type},{self.srid})"

    def bind_expression(self, bindvalue):
        return func.ST_GeogFromText(bindvalue, type_=self)

    def column_expression(self, col):
        return func.ST_AsGeoJSON(col, type_=self)

    def bind_processor(self, dialect):
        is_point = self.geometry_type == "Point"

        def process(value):
            if value is None:
                return None
            if not is_point:  # EWKT text, e.g. "SRID=4326;MULTIPOLYGON(((...)))"
                return value if value.startswith("SRID=") else f"SRID=4326;{value}"
            lon, lat = _lonlat(value)
            return point_ewkt(lat, lon)

        return process

    def result_processor(self, dialect, coltype):
        is_point = self.geometry_type == "Point"

        def process(value):
            if value is None:
                return None
            data = json.loads(value) if isinstance(value, str) else value
            if not is_point:
                return data
            return {"type": "Point", "coordinates": [data["coordinates"][0],
                                                     data["coordinates"][1]]}

        return process


def GeogArea() -> GeogPoint:  # noqa: N802 - reads like a type in table definitions
    """geography(MultiPolygon,4326), e.g. the area a warning covers."""
    return GeogPoint("MultiPolygon")


ischema_names["geography"] = GeogPoint


def geog_point(lat: float, lon: float):
    """SQL expression for a geography point (for WHERE / ORDER BY / distance)."""
    return func.ST_GeogFromText(literal(point_ewkt(lat, lon), Text))


def geog_linestring(coords: list[list[float]]):
    """SQL expression for a geography LineString from GeoJSON [lon, lat] pairs."""
    if len(coords) < 2:
        raise ValueError("A line needs at least two points")
    points = ", ".join(f"{float(c[0])!r} {float(c[1])!r}" for c in coords)
    return func.ST_GeogFromText(literal(f"SRID=4326;LINESTRING({points})", Text))
