"""Place search by name for the journey planner: villages, towns, facilities and landmarks
(temples, lakes, peaks, stations; towns outside Uttarakhand for trips from there) from our own
OpenStreetMap data (offline). English, Hindi, diacritics ("Joshīmath") and small typos.

Typos are checked in Python among names that share the first 3 letters (no database add-on
needed), so "josimath" finds Joshimath but a typo in the first 3 letters does not."""

import re
import unicodedata
from typing import Any

from sqlalchemy import text

from cheqworld.core.geo import haversine_m
from cheqworld.core.text import nfc
from cheqworld.db import Conn

ATTRIBUTION = "Place names © OpenStreetMap contributors (ODbL)."
DEVANAGARI = re.compile(r"[ऀ-ॿ]")
# Same folding in SQL (translate) and Python (fold): Latin letters with marks -> plain letters.
_MARKED = "āáàâäīíìîïūúùûüēéèêëōóòôöṛṇṭḍśṣñ"
_PLAIN = "aaaaaiiiiiuuuuueeeeeooooorntdssn"
KIND_RANK = {"city": 0, "town": 1, "suburb": 3, "village": 4, "locality": 5, "hamlet": 6}
FACILITY_RANK = 2
LANDMARK_RANK = 2       # temples, lakes, stations... (16 Dec 2026): after a town of that name
CANDIDATES = 300
SAME_PLACE_M = 1_000.0  # same name + kind this close = one place shown once (R2, 16 Dec 2026)


def fold(value: str) -> str:
    """Lower case; Latin letters lose their marks. Devanagari is kept exactly as typed."""
    value = nfc(value).casefold().strip()
    if DEVANAGARI.search(value):
        return value
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def plain_name(value: str) -> str:
    """A name as shown: OSM's Latin marks dropped ("Haridwār" -> "Haridwar"), case kept;
    Devanagari exactly as it is (fix M, browser check 14 Dec 2026)."""
    value = nfc(value or "")
    if DEVANAGARI.search(value):
        return value
    decomposed = unicodedata.normalize("NFKD", value)
    return unicodedata.normalize("NFC", "".join(c for c in decomposed
                                                if not unicodedata.combining(c)))


def _like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _match_class(q: str, names: list[str], max_typos: int) -> int | None:
    """0 exact, 1 prefix, 2 word prefix, 3 small typo; None = no match."""
    best = None
    for raw in names:
        n = fold(raw)
        if n == q:
            cls = 0
        elif n.startswith(q):
            cls = 1
        elif any(w.startswith(q) for w in n.split()[1:]) or f" {q}" in n:
            cls = 2
        elif not DEVANAGARI.search(q) and _distance(n, q) <= max_typos:
            cls = 3
        else:
            continue
        best = cls if best is None else min(best, cls)
    return best


def _distance(a: str, b: str) -> int:
    """Levenshtein distance (short names only; stops early once it is too big)."""
    if abs(len(a) - len(b)) > 2:
        return 99
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _hindi(names: list[str]) -> str | None:
    return next((n for n in names if DEVANAGARI.search(n)), None)


SQL = text(f"""
WITH q AS (SELECT CAST(:prefix AS text) AS prefix, CAST(:full AS text) AS full,
                  CAST(:word AS text) AS word)
SELECT EXISTS (SELECT 1 FROM unnest(p.names_lower) AS n0
               WHERE translate(n0, '{_MARKED}', '{_PLAIN}') LIKE q.full ESCAPE '\\') AS strong,
       p.search_only AS later,
       'place' AS what, p.id, p.name, p.alt_names AS names, p.kind, p.district,
       ST_Y(p.location::geometry) AS lat, ST_X(p.location::geometry) AS lon,
       p.source_name
FROM places p, q
WHERE (CAST(:mock AS boolean) OR NOT p.is_mock) AND EXISTS (
  SELECT 1 FROM unnest(p.names_lower) AS n0,
       LATERAL (SELECT translate(n0, '{_MARKED}', '{_PLAIN}') AS n) f
  WHERE f.n LIKE q.prefix ESCAPE '\\' OR f.n LIKE q.word ESCAPE '\\')
UNION ALL
SELECT translate(lower(fa.name), '{_MARKED}', '{_PLAIN}') LIKE q.full ESCAPE '\\'
         OR translate(lower(fa.name), '{_MARKED}', '{_PLAIN}') LIKE q.word ESCAPE '\\',
       false, 'facility', fa.id, fa.name, ARRAY[coalesce(fa.name_hi, '')], fa.kind, d.name,
       ST_Y(fa.location::geometry), ST_X(fa.location::geometry), fa.source_name
FROM facilities fa CROSS JOIN q
LEFT JOIN LATERAL (SELECT b.name FROM admin_boundaries b
                   WHERE b.admin_level = 5 AND ST_Covers(b.area, fa.location) LIMIT 1) d
       ON true
WHERE (CAST(:mock AS boolean) OR NOT fa.is_mock) AND (
  translate(lower(fa.name), '{_MARKED}', '{_PLAIN}') LIKE q.prefix ESCAPE '\\'
  OR translate(lower(fa.name), '{_MARKED}', '{_PLAIN}') LIKE q.word ESCAPE '\\'
  OR coalesce(fa.name_hi, '') LIKE q.prefix ESCAPE '\\')
ORDER BY 1 DESC, 2       -- strong matches first; then towns/villages before landmarks (review)
LIMIT :cap
""")


async def search_places(conn: Conn, q: str, *, limit: int = 8,
                        mock_mode: bool) -> list[dict[str, Any]]:
    """Best matches first: a name that is or starts with the words > a word starts with > small
    typo; then bigger places (city, town, facility, village, hamlet); then exact before longer
    names (fix M, 14 Dec 2026: 'kedar' put the village Kedar above the town Kedarnath)."""
    query = fold(q)
    if len(query) < 2:
        return []
    latin = not DEVANAGARI.search(query)
    typos = (2 if len(query) >= 7 else 1) if latin and len(query) >= 4 else 0
    prefix = _like(query[:3] if latin and typos else query) + "%"
    rows = (await conn.execute(SQL, {"prefix": prefix, "full": _like(query) + "%",
                                     "word": "% " + _like(query) + "%",
                                     "mock": mock_mode, "cap": CANDIDATES})).mappings().all()
    ranked = []
    for r in rows:
        names = [r["name"], *[n for n in (r["names"] or []) if n]]
        cls = _match_class(query, names, typos)
        if cls is None:
            continue
        size = KIND_RANK.get(r["kind"], LANDMARK_RANK) if r["what"] == "place" else FACILITY_RANK
        group = 0 if cls in (0, 1) else cls      # exact and starts-with: one group
        ranked.append(((group, size, cls, len(r["name"]), r["name"]), {
            "id": f"{r['what']}:{r['id']}",
            "name": plain_name(r["name"]),
            "name_hi": _hindi(names),
            "kind": r["kind"],
            "district": r["district"],
            "point": {"lat": round(r["lat"], 6), "lon": round(r["lon"], 6)},
            "source": r["source_name"],
        }))
    ranked.sort(key=lambda pair: pair[0])
    shown: list[dict[str, Any]] = []
    for _, item in ranked:
        if not any(_same_place(item, other) for other in shown):
            shown.append(item)
        if len(shown) == limit:
            break
    return shown


def _same_place(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two OSM objects for one thing (a hospital's node and its building): same name, same kind,
    under 1 km apart. A clinic named after its village is a different thing and stays."""
    return (a["kind"] == b["kind"] and fold(a["name"]) == fold(b["name"])
            and haversine_m(a["point"]["lat"], a["point"]["lon"], b["point"]["lat"],
                            b["point"]["lon"]) < SAME_PLACE_M)
