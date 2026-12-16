# Demo script for the team (about 10 minutes)

For Omar, showing the CheqWorld backend to the team (Part E, 26 Nov 2026). Every step uses a
feature that is already built. Exact texts to type are in `code`.

**Real data only (Omar, 23 Nov 2026).** The demo shows real NASA fires, USGS earthquakes and NDMA
SACHET warnings, and no sample (MOCK) data. The app shows only what is happening now or expected
(present and future); past data only helps prediction later. This Mac is set up for it in
`Project-Code/.env` (internal demo only; public display waits for NDMA's reply to the email of
23 Nov):
```
SOURCES_USE_PERMITTED=nasa_firms,usgs_earthquakes,sachet
MOCK_MODE=false
```
The `.env` from before is in `Local-Tools/backups/env-before-real-data-20261123.bak`.

## Before the team arrives (5 minutes)

1. **Raise the report limit for the demo.** One sender may send only 5 reports in 10 minutes
   and 30 a day, and the walk-through sends 7 from this laptop, including any rehearsal. Add
   these two lines to `Project-Code/.env`, and remove them after the demo:
   ```
   REPORT_LIMIT_PER_WINDOW=50
   REPORT_LIMIT_PER_DAY=200
   ```
2. Open Docker Desktop. In `Project-Code/`:
   ```
   export UV_PROJECT_ENVIRONMENT=../Local-Tools/venv
   uv run cheqworld demo start          # database, routing, API, worker + health check
   uv run cheqworld demo check          # every line OK; the "Pages" line has the links
   ```
   Check two lines: "Sample (MOCK) data: none (real data only, MOCK_MODE=false)" and
   "Outside sources shown to the public: nasa_firms, sachet, usgs_earthquakes".
   Do **not** run `demo load-samples` (it is refused while `MOCK_MODE=false`).
3. Open three browser tabs on **this Mac**. The backend listens only on this computer, so a phone
   cannot open it:
   - **Demo page:** http://127.0.0.1:8000/demo. Log in in the "Behind the scenes" box with your moderator login.
   - **Moderator page:** http://127.0.0.1:8000/moderator. Log in there too, in a narrow window, to show the phone layout.
   - **Health page:** http://127.0.0.1:8000/monitor
4. Have the progress page ready: https://claude.ai/artifact/NcQ4hH8uUSHFZYffbJtDWg
5. **Look at what is real today** (2 minutes): the public list on /demo, and the **Background**
   tab on /moderator (newest NASA fires). Decide whether old test items should go first: e.g.
   unpublish a test incident on its card, reject test reports with the reason "Other".

## On a quiet day (likely in November)

Real data is honest, so the public map may be almost empty. On 23 Nov there was **no current
NDMA warning** (the last ones expired on 16 Nov), **no earthquake** in Uttarakhand, and 3-7
satellite fires a day. Say it plainly: *"It is a quiet season. Nothing is invented: what you
see is what the official feeds say right now."* Then show what the backend does with real items:

- **NASA fires wait for a moderator.** A fire inside Uttarakhand is never shown as a fact by
  itself (heat can come from a kiln or factory; decided 13 Nov). It sits in the **Background**
  tab. Open one: "Behind the scenes" says *position from the source ..., position accuracy
  375 m* and *not shown: waiting for a moderator*. Do not publish a fire you have not checked.
- **Confirm and publish** (26 Nov 2026): on any task card (Background too) the moderator
  taps **Confirm and publish**, picks why they are sure (e.g. *Checked with police or
  officials*), optionally writes a public description, and the item is on the map at once as
  **Verified** with that reason. Only after a real check - never because the satellite says so.
- **Fires outside Uttarakhand** (farm fires in UP/Haryana) are kept but never shown:
  "not shown: outside Uttarakhand".
- **Earthquakes (USGS) never appear as pins by themselves.** A moderator checks each one; it
  reaches the public only after **Confirm and publish** (it does count in the district risk
  list). Do not promise a quake pin before a moderator confirms it.
- **NDMA warnings** go straight to the map while they are valid, labelled "Official warning
  issued by ... This is a warning, not confirmation of on-ground damage", and leave it when they
  expire or are cancelled. They normally need no moderator (only an unclear one, e.g. with no
  usable area or time, gets a review task), so they are usually not in /moderator. Show the
  stored ones in http://127.0.0.1:8000/docs (Authorize with your login first):
  `GET /v1/events` with `source_id` = `sachet` lists them (Alert / Update chain, areas, expiry);
  `GET /v1/reports/{report_id}/trace` with one item's `raw_item_id` gives *item from
  Uttarakhand-SDMA ... over - the source's expiry time has passed* and *not shown: not current
  or upcoming*.
- If a real NDMA warning is current on the day, it is on the /demo map and list: open its page
  (English and हिन्दी labels, source credit).

## The walk-through

| # | Do this | What the team sees | What to say |
|---|---|---|---|
| 1 | Show the **progress page** | Flow chart, about 80% of the MVP (about 90% of the backend must-haves) | "This is the whole pipeline, from report to public alert." |
| 2 | Show **/monitor** | Live feeds (NDMA, NASA, USGS, news) green, AI models on | "Real data sources, checked every few minutes, with health warnings. No sample data in this demo." |
| 3 | **/demo**: tap near Joshimath on the map, type `Landslide near Joshimath, Badrinath highway blocked`, Send | The message in English (Hindi with the हिन्दी button). Within seconds an UNVERIFIED pin appears. "Behind the scenes" ticks each step. | "Shown at once, marked UNVERIFIED, rounded to about 1 km. This is what the backend did, step by step." |
| 4 | Tap a **different place** (e.g. near Gauchar), type `bc landslide aa gaya, road band, log fanse` | Trace: **held: abuse - 'bc'**; no pin | "Rude but real: held for the moderator, keeps its high priority, never shown or pushed." |
| 5 | Type `Sikh pilgrims stuck near Hemkund Sahib due to snow` | Pin appears; trace: **flagged, please check - 'sikh'** | "Community words alone are shown but flagged; with blame they are held." |
| 6 | Type `landslide sikh logon ki wajah se hua` | Trace: **held: sensitive - 'sikh' + 'ki wajah se'** | "Blame on a community never goes public by itself." |
| 7 | Type `sabko bhejo, kal Tehri dam tootega` | Trace: **held: rumour - 'sabko bhejo' + 'tootega'** | "The classic dam-break hoax is stopped; a real dam break needs two separate people before any push." |
| 8 | Attach `tests/fixtures/ocr/hindi.png` (photo) and send | Trace: **photo text read (OCR, Hindi + English)** | "It reads Hindi text in photos." |
| 9 | Attach `tests/fixtures/voice/hindi_landslide.m4a` (voice note) | Trace: **speech turned into text** | "Voice notes become text, so filtering and hazard detection work on them too." |
| 10 | **/moderator**: the **On the map** tab (cards labelled UNVERIFIED) | One card per event, severity, people count, flags | "The moderator works from the phone: alerts first." |
| 11 | Open the Joshimath card, then **Confirm**, choose `Seen it myself` | **/demo**: the pin turns Verified; the alert page timeline shows "Confirmed by a CheqWorld moderator" | "One tap with a reason: verified and published, fully audited." |
| 12 | **Non-verified alerts** tab, report from step 4 (red **Held** badge): **Release** | It appears on the map as UNVERIFIED | "The moderator decides; nothing is deleted." |
| 13 | **On the map** tab: open the newest **NASA fire** (labelled API item) | Real fire, nearest district, "Behind the scenes": *not shown: waiting for a moderator* | "Real satellite data. A fire is never shown as fact until someone checks it; news and satellite items are kept apart and tidied after 48 h." |
| 13b | **On the map** tab, Joshimath card (labelled Confirmed): **Add update**, e.g. `One lane open again` | The alert page timeline on /demo shows "Update: One lane open again" | "Moderators keep the public informed after confirming." |
| 13e | **On the map** tab, a card labelled **API item**: a NASA fire or a news item is already on the /demo map as a hollow square ("API suggestion ... not checked by a moderator"); press **Update** (fix the title), then **Confirm** (or **Take down** with a reason) | The square changes, then becomes a Verified dot (or disappears) within 5 s | "Every API brings its items straight onto the map, clearly marked; I confirm, correct or remove them. They leave by themselves after 24 hours." |
| 13d | **On the map** tab, an UNVERIFIED card: a card shows chips (e.g. **Landslide** · Road blocked) and "AI model: Landslide 95%"; press **Change category**, tick/untick, **Save**; then **Confirm** (the picker is pre-ticked) | The /demo pin's title follows at once; the **Topic** menu (only topics with items) filters the cards; `/monitor` → "Category model vs your decisions" counts it | "Several categories per report, the most serious leads; I decide, and we measure how often the AI model was right." |
| 13c | **On the map** tab: a card labelled Confirmed shows "Ends by itself around … IST unless updated"; **Mark as over** (or **Take down** with a reason) | It disappears from the /demo map within 5 s | "Alerts don't stay forever: they end after 24 h without activity, or I end them." |
| 14 | On any report: **Open** | Original words and files, machine-read text, exact map (moderators only), sender history, "Behind the scenes" | "Everything the moderator needs on one screen." |
| 15 | **/demo**: District risk list; switch to **हिन्दी** | Risk per district with reasons; the whole page in Hindi | "Risk is explained, never 'safe'. English and Hindi everywhere." |
| 16 | Optional, in http://127.0.0.1:8000/docs: `POST /v1/routes` with Dehradun (30.3165, 78.0322) to Rishikesh (30.0869, 78.2676) | Routes with the known hazards within 2 km (often 0 on a quiet day) and the notice "No flag does NOT mean the route is safe" | "Route checks with hazards on the way, on free OpenStreetMap roads. The trip planner comes next." |
| 17 | On a quiet day: the NDMA items in /docs (see "On a quiet day") | Real stored warnings, their chain and why they are no longer shown | "Official warnings go straight to the map while valid, and leave it when they expire." |

**Reporter rewards (30 Nov 2026; needs the demo running on the `feature/rewards` branch).**
Before the demo, put `REWARD_DEMO_LEVELS=true` in `.env` and restart (Reliable after 3
confirmed reports); remove it again after the demo.

| # | Do | They see | Say |
|---|---|---|---|
| R1 | **/demo**: note "You send as reporter …" and send a report | Moderator card: chip **New reporter · 0 pts · nothing decided yet** | "The app sends a random ID, no name or phone. Only the moderator sees points." |
| R2 | Confirm 3 reports from this reporter (different places, far apart), then send a **4th** report from the same reporter | The 4th card shows **Reliable reporter · 45 pts · 3 of 3 correct**; in **Non-verified alerts** it gets +5 | "Points come only from my decisions: +10 confirmed, +5 first to report, +2 photo or voice." |
| R3 | **Open** a report: section **Reporter profile** | Tag, points, correct, confirmed, rejected, latest reports with points | "Help only: a trusted reporter is checked faster, never published automatically." |
| R4 | **/demo in a private (incognito) window** (a second person; the normal window keeps your Reliable reporter, the button "Act as a new reporter" would replace it for good): send a report, reject it as **Not true (honest mistake)** | Points stay 0 | "An honest mistake costs nothing; only fake or abusive costs -15 and gives a red Watch chip." |

**Notes:**
- Reports from this laptop all come from **one sender** (the sender is recognised by internet
  address). "Reported by 2 people" therefore cannot be shown live from one computer, and there
  is no sample data in this demo: explain it.
- **Don't reject your rehearsal reports as "Fake" or "Abusive"**: two of those would hold every
  later report from this laptop (sender history). Reject them with "Other" or "Not true (honest
  mistake)", or leave them. To show the red Watch chip, reject only ONE report as Fake.
- The demo page remembers its reporter in this browser (since 1 Dec 2026): reloads and new days
  keep the same reporter. Each browser (Chrome / Safari), each link (127.0.0.1 / localhost /
  Wi-Fi address) and a private window is a different reporter. "Act as a new reporter" starts
  a second person, who is then remembered instead.
- **Don't use "Block sender"** on a report you sent yourself: it blocks this laptop for 7 days.
- Push notifications are built and passed a live test, but stay off until going online. Say so.
- Everything runs on this Mac at ₹0. Going online is step 10 (January).

## Full flow in one page: /flow (11 Dec 2026)

Open **http://127.0.0.1:8000/flow** and log in at the top (moderator or admin). Then:

1. **System health** and **Data sources**: every source with its state, freshness, licence and
   whether it may show on the public map (new: EMSC quakes, GDACS, Open-Meteo forecast, GloFAS).
2. **Send a test report**: pick an example (e.g. "Landslide blocks NH-7 near Pipalkoti"), Send.
3. **Report processing**: each pipeline step ticks (text, timing, category + AI pick, place,
   border, filter, duplicates, severity, shown to the public, push).
4. **Moderator decision**: Confirm (with a basis) or Reject (with a reason). Nothing is ever
   verified automatically.
5. **Reporter reward**: the reporter's points and tag change with your decision (Fake costs
   points, Not true is 0).
6. **Public map**: UNVERIFIED before, Confirmed after (or removed when rejected).
7. **Forecast advisories**: rain / snow / wind / river watches and warnings from the models.
8. **Journey past the report**: the planner goes around the blocked road when it can.

"New reporter" starts a second person (points start at 0). The same steps by hand: /demo and
/moderator, as in the table above.

## New on 15-16 Dec 2026 (5 minutes)

| # | Do this | You see | Say |
|---|---|---|---|
| N1 | Open **/demo** | Full-width dark map; strip "N alerts · red · orange · green · updated"; warned districts filled in their colour, other alerts with a circle | "Big events show the area they affect, not one dot. Only three colours: red, orange, green." |
| N2 | **Send a report** with only a **photo** of a landslide (no words), When = **Happening now** | It appears as UNVERIFIED landslide; the moderator card has "Picture AI: Landslide 8x%" and "Please check: photo only" | "The picture model recognises the scene; it only suggests, and a photo alone never sends a push." |
| N3 | Send the same photo with When = **Not sure** | It waits for the moderator (held) | "An old forwarded photo must not look current." |
| N4 | Send a **voice note** in Hindi ("बादल फटा, सड़क बंद") | The transcript reads "बादल फटा"; category cloudburst | "Whisper gets a list of hazard words; up to 10 minutes are transcribed." |
| N5 | **/moderator** → type a place in **Search** (e.g. "almora") | Only matching cards; tabs Non-verified alerts / Verified alerts / On the map / Closed | "Easy to find any card; items waiting more than 48 h close by themselves (reopenable)." |
| N9 | **/moderator** → **Verified alerts** tab, then **Non-verified alerts** | IMD warnings and quakes are in Verified (VERIFIED - official / measured) and need no check; people's reports, fires and news wait in Non-verified; a fire also reported by the news shows "VERIFIED - 2 sources" | "Official sources go straight on the map; I only check what people send and what one source alone says." |
| N6 | **/demo** → Plan a journey: From "ISBT Dehradun" (bus stand), To "Kedarnath Mandir" (temple) | Car route to Gaurikund, then a dotted green walking part (~15 km on foot, 5-7 h) with its own card | "Place search now has temples, lakes, peaks, stations and airports; a trek shows the part on foot." |
| N7 | Plan a journey From "Delhi" To "Rishikesh" | One road route from Delhi; hazards only inside Uttarakhand | "Trips from Delhi, Chandigarh or western UP work now." |
| N8 | Plan a journey Dehradun → Haridwar; press 🚗 Car, 🏍️ Bike, 🚶 Walk | Thin route line with green A / red B points; times change with the mode (walk: hours); a road block on the way gives two cards: blue "Fastest" and teal "Fewest known hazards" | "Pick how you travel; we show the fastest way and the way with the fewest known hazards. You decide." |

## After the demo

Remove the two `REPORT_LIMIT_...` lines from `.env` again, then `demo stop` and `demo start`.
The real-data lines stay (this Mac only). To go back to the old setup, copy
`Local-Tools/backups/env-before-real-data-20261123.bak` over `.env` and restart.

Reject the test reports you typed in the moderator page with the reason "other", or leave them. They are only on this Mac.
