# Four small fixes - short design

Status: APPROVED by Omar 18 Nov 2026 (word list in English and Hindi; details left to Claude).

## Why
Found during the 17 Nov demo and reviews: clear reports were marked "place unclear" because
everyday words are also names of tiny OSM places; the sources list shows outdated notes;
incidents from GPS reports have no place name; demo (MOCK) and real items mix in the queue.

## Approaches
Place matching: (A) ignore-word list only; (B) prefer bigger places only; (C) both - chosen:
the list removes known collisions, the size rule handles new ones from future map updates.

## Decisions
1. **Ignore words** (config/places.yaml, editable): a place name equal to one of these is never
   matched on its own. English/Hinglish: rain, band, ghat, gaya, mat, main, top, temple, khet,
   dhar, tal. Hindi: बारिश, बंद, घाट, गया, मत, मुख्य, मंदिर, खेत, धार, ताल. Longer names that
   contain them (Nainital, Har ki Pauri) still match.
2. **Bigger places win:** if the text names a city or town, matched villages/hamlets/localities
   in OTHER districts are dropped (no false "place unclear"); a village in the named town's
   district stays, so "Dharali village in Uttarkashi district" still goes to the moderator
   (changed after the branch review, 18 Nov). After the review also ignored: road closed,
   gira, nala, gadhera, kheti, dhara (+ Hindi गिरा, नाला, गधेरा, खेती, धारा). An incident placed by
   the moderator is named after the matched place nearest to that spot.
3. **Source notes** in config/sources.yaml rewritten to today's status (OSM, USGS, NASA FIRMS).
4. **Incident place name:** an incident created from a GPS report gets the nearest settlement
   (within 10 km) as place_name when the report named none.
5. **MOCK filter:** `mock=include|only|exclude` (default include) on `GET /v1/review/tasks`
   and `GET /v1/events`; only matters while MOCK_MODE=true.

Non-goals: no new place data, no translation, no change to review rules.
