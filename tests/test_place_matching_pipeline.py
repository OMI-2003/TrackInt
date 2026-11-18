"""The Rishikesh Hinglish report from the 17 Nov demo, end to end (API -> worker -> pipeline):
"ghat", "mat" and "gaya" are real hamlet/village names, but Rishikesh (a town) wins."""

import asyncio

from apiutil import MOD, drain_worker, event_id_for
from apiutil import run_db as run
from fastapi.testclient import TestClient

from cheqworld.db import repo
from cheqworld.main import create_app
from cheqworld.schemas.common import GeoPoint, SourceRef
from cheqworld.schemas.records import Place

OSM = SourceRef(id="osm_geofabrik", name="OpenStreetMap", type="recognized_org")


def place(key, name, kind, lat, lon, district):
    return Place(place_key=f"osm:{key}", name=name, names_lower=[name.casefold()], kind=kind,
                 location=GeoPoint.from_latlon(lat, lon), district=district, source=OSM)


def test_rishikesh_hinglish_report_resolves(settings):
    places = [place(1, "Rishikesh", "town", 30.109, 78.292, "Dehradun"),
              place(2, "Ghat", "village", 29.5, 80.126, "Champawat"),
              place(3, "Mat", "hamlet", 29.645, 79.67, "Almora"),
              place(4, "Gaya", "hamlet", 29.926, 79.235, "Almora")]
    asyncio.run(run(settings, lambda c: repo.upsert_places(c, places)))
    with TestClient(create_app(settings)) as client:
        text = "Rishikesh mein pani bahut badh gaya hai, ghat par mat jao"
        rid = client.post("/v1/reports", data={"report_type": "text", "text": text}
                          ).json()["report_id"]
        drain_worker(settings)
        loc = client.get(f"/v1/events/{event_id_for(settings, rid)}",
                         headers=MOD).json()["event"]["location"]
    assert loc["quality"] == "approximate"
    assert [c["name"] for c in loc["candidates"]] == ["Rishikesh"]
