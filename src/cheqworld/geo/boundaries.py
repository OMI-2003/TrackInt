"""State and district boundaries from OpenStreetMap, and the "where is this point?" check.

Input: GeoJSON exported with osmium from the clipped Uttarakhand extract (docs/PROVIDERS.md):
admin_level 4 = state, 5 = district. OSM boundaries are approximate (not the official Survey of
India lines), so points within a margin of the Uttarakhand border are "near_border" and still
go to a moderator; only points clearly inside or clearly outside are decided automatically.
Attribution: (c) OpenStreetMap contributors, ODbL 1.0.
"""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import delete, insert, text

from cheqworld.db import Conn, Engine
from cheqworld.db import tables as t
from cheqworld.db.types import point_ewkt

ATTRIBUTION = "(c) OpenStreetMap contributors"
LICENCE = "ODbL-1.0"
COVERAGE_STATE_ISO = "IN-UK"  # Uttarakhand
BORDER_MARGIN_M = 1_000  # OSM lines are approximate; closer than this = a moderator decides
# Review reason a connector adds when it cannot tell which side of the border a point is on.
# Dropped by the pipeline once the boundary check decides "inside" or "outside".
BORDER_REASON = "satellite_border_unchecked"
# Inside Uttarakhand, while SATELLITE_INSIDE_REVIEW=true (MVP): a moderator confirms the fire.
INSIDE_CONFIRM_REASON = "satellite_needs_confirmation"

BorderStatus = Literal["inside", "outside", "near_border"]


@dataclass(frozen=True)
class Boundary:
    id: str
    admin_level: int
    name: str
    name_hi: str | None
    iso_code: str | None
    ewkt: str


@dataclass(frozen=True)
class BorderResult:
    status: BorderStatus
    district: str | None
    distance_to_border_m: float


def osm_object_id(feature_id: Any) -> str:
    """osmium area ids: 'a' + 2*id (+1 for a relation). Keep the real OSM object id."""
    raw = str(feature_id or "")
    if raw.startswith("a") and raw[1:].isdigit():
        n = int(raw[1:])
        return f"osm:relation:{(n - 1) // 2}" if n % 2 else f"osm:way:{n // 2}"
    if raw[:1] in {"r", "w"} and raw[1:].isdigit():
        return f"osm:{'relation' if raw[0] == 'r' else 'way'}:{raw[1:]}"
    raise ValueError(f"Unexpected OSM feature id {feature_id!r} (export with -u type_id)")


def _ring(coords: list[list[float]]) -> str:
    return "(" + ", ".join(f"{float(c[0])!r} {float(c[1])!r}" for c in coords) + ")"


def multipolygon_ewkt(geometry: dict) -> str:
    kind, coords = geometry.get("type"), geometry.get("coordinates") or []
    if kind == "Polygon":
        coords = [coords]
    elif kind != "MultiPolygon":
        raise ValueError(f"Not an area: {kind}")
    polygons = ", ".join("(" + ", ".join(_ring(r) for r in poly) + ")" for poly in coords)
    return f"SRID=4326;MULTIPOLYGON({polygons})"


def _clean_name(name: str) -> str:
    return re.sub(r"\s+district$", "", name.strip(), flags=re.IGNORECASE)


def parse_boundaries(features: Iterable[dict]) -> list[Boundary]:
    """Pure function: keep named state (4) and district (5) areas; skip everything else."""
    found: dict[str, Boundary] = {}
    for f in features:
        props, geometry = f.get("properties") or {}, f.get("geometry") or {}
        if props.get("boundary") != "administrative" or \
                geometry.get("type") not in {"Polygon", "MultiPolygon"}:
            continue
        level = str(props.get("admin_level", ""))
        name = props.get("name:en") or props.get("name")
        if level not in {"4", "5"} or not name:
            continue
        b = Boundary(id=osm_object_id(f.get("id")), admin_level=int(level),
                     name=_clean_name(name), name_hi=props.get("name:hi"),
                     iso_code=props.get("ISO3166-2") if level == "4" else None,
                     ewkt=multipolygon_ewkt(geometry))
        found[b.id] = b
    return list(found.values())


def read_geojson(path: Path) -> list[dict]:
    """A GeoJSON FeatureCollection, or GeoJSON text sequence (osmium -f geojsonseq)."""
    content = Path(path).read_text(encoding="utf-8")
    stripped = content.lstrip("\x1e \n\r\t")
    if stripped.startswith("{") and '"FeatureCollection"' in stripped[:200]:
        return json.loads(stripped).get("features", [])
    return [json.loads(line.strip("\x1e \r\t")) for line in content.splitlines()
            if line.strip("\x1e \r\t")]


async def import_boundaries(engine: Engine, path: Path,
                            data_as_of: datetime | None = None) -> dict:
    """Replace all stored boundaries with the ones in the file (one transaction).

    Refuses a file without the Uttarakhand state boundary, so a wrong file cannot wipe the
    working boundaries.
    """
    boundaries = parse_boundaries(read_geojson(path))
    if not any(b.admin_level == 4 and b.iso_code == COVERAGE_STATE_ISO for b in boundaries):
        raise ValueError(f"{path}: no state boundary with ISO3166-2={COVERAGE_STATE_ISO}; "
                         "nothing was changed")
    async with engine.begin() as conn:
        await conn.execute(delete(t.admin_boundaries))
        await conn.execute(insert(t.admin_boundaries), [
            dict(id=b.id, admin_level=b.admin_level, name=b.name, name_hi=b.name_hi,
                 iso_code=b.iso_code, area=b.ewkt, attribution=ATTRIBUTION, licence=LICENCE,
                 data_as_of=data_as_of)
            for b in boundaries
        ])
        # Each district belongs to the state that contains a point inside it.
        await conn.execute(text("""
            UPDATE admin_boundaries d SET state_name = s.name
            FROM admin_boundaries s
            WHERE d.admin_level = 5 AND s.admin_level = 4
              AND ST_Covers(s.area, ST_PointOnSurface(d.area::geometry)::geography)
        """))
        rows = await conn.execute(text(
            "SELECT s.name, count(d.id) FROM admin_boundaries s "
            "LEFT JOIN admin_boundaries d ON d.admin_level = 5 AND d.state_name = s.name "
            "WHERE s.admin_level = 4 GROUP BY s.name ORDER BY s.name"))
        districts_per_state = {name: n for name, n in rows}
    return {"states": len(districts_per_state), "districts_per_state": districts_per_state,
            "stored": len(boundaries), "data_as_of": data_as_of.isoformat() if data_as_of else None}


async def check_point(conn: Conn, lat: float, lon: float,
                      margin_m: float = BORDER_MARGIN_M) -> BorderResult | None:
    """Where is this point relative to Uttarakhand? None when no boundaries are loaded."""
    row = (await conn.execute(text("""
        WITH pt AS (SELECT ST_GeogFromText(:point) AS g),
             st AS (SELECT name, area FROM admin_boundaries
                    WHERE admin_level = 4 AND iso_code = :iso LIMIT 1)
        SELECT ST_Covers(st.area, pt.g) AS inside,
               ST_Distance(ST_Boundary(st.area::geometry)::geography, pt.g) AS edge_m,
               (SELECT d.name FROM admin_boundaries d
                WHERE d.admin_level = 5 AND d.state_name = st.name AND ST_Covers(d.area, pt.g)
                LIMIT 1) AS district
        FROM st, pt
    """), {"point": point_ewkt(lat, lon), "iso": COVERAGE_STATE_ISO})).first()
    if row is None:
        return None
    inside, edge_m, district = bool(row[0]), float(row[1]), row[2]
    if edge_m <= margin_m:
        status: BorderStatus = "near_border"
    else:
        status = "inside" if inside else "outside"
    return BorderResult(status=status, district=district if inside else None,
                        distance_to_border_m=round(edge_m, 1))


# ------------------------------------------- the covered area on a map (Omar 1 Dec 2026)
COVERAGE_NOTICE = {
    "en": "Reports from inside the line are shown on the map. Within about 1 km of the border "
          "a moderator decides first. Reports from outside Uttarakhand are not shown.",
    "hi": "रेखा के अंदर की सूचनाएँ नक्शे पर दिखती हैं। सीमा के लगभग 1 किमी पास की सूचना पर पहले "
          "मॉडरेटर फ़ैसला करता है। उत्तराखंड के बाहर की सूचनाएँ नहीं दिखतीं।",
}


async def coverage_area(conn: Conn) -> dict[str, Any]:
    """The covered state and its districts as simplified GeoJSON: the same lines check_point
    uses (OSM, approximate). state None when no boundaries are loaded."""
    state = (await conn.execute(text("""
        SELECT name, name_hi,
               ST_AsGeoJSON(ST_SimplifyPreserveTopology(area::geometry, 0.005), 4) AS geom,
               ST_XMin(area::geometry) AS w, ST_YMin(area::geometry) AS s,
               ST_XMax(area::geometry) AS e, ST_YMax(area::geometry) AS n
        FROM admin_boundaries WHERE admin_level = 4 AND iso_code = :iso LIMIT 1
    """), {"iso": COVERAGE_STATE_ISO})).mappings().first()
    districts = [] if state is None else (await conn.execute(text("""
        SELECT name, name_hi,
               ST_AsGeoJSON(ST_SimplifyPreserveTopology(area::geometry, 0.003), 4) AS geom
        FROM admin_boundaries WHERE admin_level = 5 AND state_name = :state ORDER BY name
    """), {"state": state["name"]})).mappings().all()
    return {
        "state": None if state is None else {
            "name": state["name"], "name_hi": state["name_hi"],
            "bbox": [round(state[k], 4) for k in ("w", "s", "e", "n")],
            "geometry": json.loads(state["geom"])},
        "districts": [{"name": d["name"], "name_hi": d["name_hi"],
                       "geometry": json.loads(d["geom"])} for d in districts],
        "border_margin_m": BORDER_MARGIN_M,
        "notice": COVERAGE_NOTICE,
        "attribution": ATTRIBUTION,
        "licence": LICENCE,
    }
