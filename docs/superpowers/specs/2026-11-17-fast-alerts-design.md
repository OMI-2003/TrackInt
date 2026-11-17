# Fast unverified alerts + lighter moderator queue - design

Status: APPROVED by Omar on 17 Nov 2026 (incl. fast alerts count in district risk, max MEDIUM). Changes the official spec (see "Spec change").

## Intent and why

In a flash flood, cloudburst or landslide, people have minutes, not hours. Today a community
report reaches the public only after the moderator (Omar) reviews and publishes it. Omar wants
**speed over accuracy for the first warning**, and **accuracy for the final word**:

1. **Fast track (automatic, seconds):** rules + models decide whether a report looks like an
   urgent, real danger. If so, people nearby get an early alert clearly marked **UNVERIFIED**.
2. **Careful track (human):** every report still reaches the moderator queue as today. Only the
   moderator publishes and verifies. When he decides, the people who got the fast alert get a
   follow-up: **CONFIRMED** or **CANCELLED (could not be confirmed)**.

At the same time the models should **cut the moderator's work**: bundle repeats, sort the
queue, and close obvious noise automatically (kept and retrievable).

## Goals

- An early UNVERIFIED alert within seconds for the most life-threatening, fast-moving hazards.
- Every fast alert is followed by a CONFIRMED or CANCELLED message; none is left hanging.
- Fewer cards for the moderator: repeats bundled, noise closed automatically, urgent first.
- All numbers in a settings file; changeable after the MVP without code changes.
- Every automatic action recorded, so its accuracy can be measured later.

## Non-goals (MVP)

- No model decides whether a report is true. No model verifies or publishes the final alert.
- No SMS/WhatsApp; push only (Firebase, step 9C).
- No storing of users' precise locations on the server.

## Anti-goals (failure even if it "works")

- One prankster or one mistaken report alarming a whole district.
- A fast alert that is never confirmed or cancelled.
- So many alerts that people mute the app.
- High-impact or sensitive reports closed without a person seeing them.

## Constraints

- Official spec (MVP backend.pdf): "High-impact claims require human review unless an approved
  authoritative-source rule explicitly permits publication"; models "must not declare an
  incident verified"; "reduce panic and false alerts". Omar approves spec changes; they are
  logged in docs/DECISIONS.md.
- Disaster Management Act 2005 s.54 (false alarms causing panic): fast alerts must be labelled
  unverified, limited in reach and always followed up. Legal check before going live publicly.
- Senders are anonymous (keyed hash of IP; 5 reports per 10 min, 30 per day per sender).
- Push delivery (Firebase) does not exist yet: built in step 9C. Until then fast alerts are
  recorded and shown in the feed, not sent to phones.
- Budget Rs 0; everything runs on the existing worker, database and models.

## Approaches (decided)

1. **One report is enough if the machine is convinced** - fastest; one prank reaches everyone
   nearby.
2. **A second independent person must report it** - hard to fake; a minute or two slower, and
   remote places with one reporter never get a fast alert.
3. **Mixed, by danger level** - **picked by Omar**: one report for the most dangerous,
   fast-moving hazards (small radius); two independent people for other high-impact hazards;
   safety brakes on both.

## The design

### 1. Fast-alert gate (runs in the worker right after a report is processed)

A community report triggers a fast alert when ALL of these hold:

| Check | Rule |
|---|---|
| Hazard | **Single-report types** (flood, cloudburst, landslide, snow_avalanche): keyword rules found the type AND the category model agrees (score >= its threshold) for the same type. **Two-report types** (other high-impact: fire, accident, medical_emergency, earthquake): a second, independent sender reported the same type within 5 km and 1 h (the existing "possibly the same event" link, plus different sender hashes). |
| Timing | LIVE |
| Place | GPS from the phone, accuracy <= 1 km, inside Uttarakhand (border check "inside") |
| Clean | no spam signal, sender not blocked, not an exact duplicate |
| Brakes | at most 3 fast alerts per district per hour; one sender can trigger at most 1 fast alert per day; one fast alert per event group (later reports of the same event update its count instead of alerting again) |

Reach: people within **5 km** (single-report types) or **10 km** (two-report types) of the
report.

### 2. What people see

Push and the public feed (`/v1/alerts`, new kind `unverified_report`), in Hindi and English:

> UNVERIFIED: Flash flood reported near Uttarkashi, 2 min ago (2 people). Being checked by
> CheqWorld. If you are near the river, move to higher ground. Emergency: 112.

Follow-up push to the same area:

- moderator creates or links an incident and publishes it -> **CONFIRMED** (with the
  incident's label);
- moderator rejects it, or closes it without an incident -> **CANCELLED: could not be
  confirmed**;
- no decision within 3 h -> no extra push; the feed label becomes "still unconfirmed after 3 h"
  and the moderator card is escalated.

### 3. Moderator queue (less work, urgent first)

- **Urgent first:** a report that triggered a fast alert gets priority `urgent` (above `high`)
  and reason `fast_alert_sent`. Deciding it sends the follow-up.
- **Bundles:** reports linked as the same event appear as one card ("15 reports, same event").
  A decision on the card applies to the group (create one incident with all of them as
  evidence, or reject all).
- **Sort:** urgent, high, normal, low; then by number of reports; then oldest.
- **Noise closed automatically:** a `low`-priority task that is not high-impact, has no
  same-event link and triggered no fast alert is closed after 6 h with decision `acknowledge`
  by `system` ("auto-closed: low priority"). Kept, listed under closed tasks, can be reopened.
  Examples: link spam, "road reopened yesterday", vague non-hazard messages.
- **Always to the moderator:** anything high-impact, anything that triggered a fast alert,
  unclear place or time, conflicting reports, sensitive types (crime, protest, injuries).

### 4. Where the models are

- Category model (mDeBERTa) + keywords: must agree for the single-report gate.
- Same-event links (rules, no model): bundles and the two-report gate.
- OCR / speech-to-text: their text counts like typed text (photo of a notice, voice note).
- Models never: verify, publish the final alert, close a high-impact report.

### 5. Settings (config/alert_rules.yaml, section `fast_alerts`, versioned)

single-report types, two-report types, radius per group, GPS accuracy limit, per-district
hourly cap, per-sender daily cap, "unconfirmed after" hours, auto-close hours, on/off switch
(`FAST_ALERTS_ENABLED`, off by default until Omar switches it on).

### 6. Records and measurement

Every fast alert stored with: the event(s), trigger rule, area, times sent, follow-up result
and time. Later report: how many fast alerts were confirmed / cancelled / left unconfirmed, and
how long confirmation took. Auto-closed tasks recorded with the rule that closed them.

### 7. Delivery (step 9C)

Until Firebase exists: alerts are recorded (status `not_sent_channel_disabled`) and shown in
the feed. In 9C: phones subscribe to their district(s); the push carries the point and radius;
the app shows the loud alert only if the phone is inside the radius (the server never stores the
phone's location).

## Spec change (needs Omar's approval, logged in DECISIONS.md)

Adds an approved rule allowing **unverified, labelled, limited-reach early alerts** from
community reports under the gate above, always followed by a moderator decision. Final
publication and verification stay human-only.

## Decided by Omar (17 Nov 2026)

- Fast alerts count in the district risk level as at most MEDIUM, reason "unverified report".

## Builder's calls (decided by Claude, Omar may change)

- Thresholds above (5/10 km, 1 km GPS, 3 per district per hour, 1 per sender per day, 3 h, 6 h).
- New `urgent` priority and `fast_alert_sent` reason; new feed kind `unverified_report`.
- Bilingual message texts (Hindi + English) kept in the settings file.
- Order of work: this (logic + records + feed) now, the 4 small fixes after, then 9C Firebase
  delivery.
