# Push notifications (step 9C) - design

Status: APPROVED by Omar on 17 Nov 2026 (approach A, path to B kept open).

## Intent and why

The backend already creates every message people must get - fast UNVERIFIED alerts, their
CONFIRMED / CANCELLED follow-ups, and moderator-published incidents and their changes - but
records them as "not sent". Step 9C makes them **reach people's devices**, so the fast-alert
idea (speed first) actually works.

## What the frontend plan fixes (MVP_Frontend_Implementation_Plan.pdf, 30 Oct 2026)

- MVP = a working website + a **static** app wireframe (no backend connection). So in the MVP
  only the **website** receives push (browser push, "recommended" in that plan). The real
  Android/iOS app comes later and must plug in **without backend changes**.
- Users "set alert preferences". Email and SMS are listed; SMS is out (paid + DLT, budget Rs 0);
  email is out of 9C.
- The frontend team now plans Supabase (PostgreSQL + PostGIS, like ours) instead of MongoDB.
  Push does not depend on where the database is hosted: **our backend sends** and holds the key.

## Goals

- Anyone visiting the website can switch on alerts for one or more districts, **without an
  account**, and switch them off again.
- Every message the backend records is delivered to the devices signed up for its district(s),
  with a per-device result (sent / failed / device gone).
- The browser (later the app) decides how loud to be: the message carries the alert's circle
  (coarse point + radius), so only people inside it get the loud warning.
- Ready for the future app (device type stored) and for very many users (approach B) without
  changing the rest of the system.

## Non-goals (9C)

- No email or SMS. No per-user accounts for alerts. No precise device location on the server.
- No "topics" sending yet (approach B is prepared, not built).
- The website code (service worker, permission prompt) is built by the frontend team; we give
  them the API, the payload format and a short guide.

## Anti-goals

- A real person's device getting a MOCK alert without a clear MOCK label, or at all by default.
- The Firebase private key in Git, in the website, or in logs.
- A slow or failing push service blocking report processing or moderator actions.
- Keeping device addresses of people who unsubscribed.

## Constraints

- Official spec: Firebase Cloud Messaging is the MVP push channel (Rs 0); separate dev and
  live Firebase projects; organisation-owned; server-side service account; never put private
  keys in a client app.
- Needs Omar: create the Firebase project(s) (free), download the service-account key file to
  `Local-Tools/secrets/` (outside Git), give the project id and the web push public key.
- One new Python library: `google-auth` (Google's official sign-in library, < 1 MB) - download
  needs Omar's approval. No `firebase-admin` (bigger, not needed).
- Budget Rs 0. Runs in the existing worker.

## Approaches (decided)

- **A. Our backend keeps the device list and sends to each device** - **picked by Omar**:
  full control, per-device results, easy deletion. Fine for thousands of devices.
- B. Firebase "topics" per district - scales to millions, less visibility. **Must stay possible
  later** (Omar): see "Path to B".
- C. Browser push without Firebase - dropped: the future app needs Firebase anyway.

## The design

### 1. Signing up a device (public, no login)

- `POST /v1/push/subscriptions` `{token, platform: web|android|ios, districts: [..],
  language: en|hi|both}` -> 201 `{id, districts, ...}`. Same token again = update (no
  duplicate). Districts are checked against the 13 Uttarakhand districts (`"all"` allowed).
- `PUT /v1/push/subscriptions` (same body) changes districts/language;
  `DELETE /v1/push/subscriptions` `{token}` removes it (row deleted, not kept).
- The token (Firebase's address for that browser) is the proof: only someone who has it can
  change or delete that sign-up. Rate-limited like reports (per sender, intake rules).
- Stored: `push_subscriptions(id, token UNIQUE, platform, districts text[], language,
  created_at, last_seen_at, failure_count, disabled_at, sender_hash)`. No location, no name.

### 2. Which messages go to whom

| Message (`notifications.kind`) | Goes to devices signed up for |
|---|---|
| `fast_alert`, `fast_alert_confirmed`, `fast_alert_cancelled` | the alert's district |
| `incident` (published, state changes) | the district containing the incident |

Devices with `"all"` get every message. MOCK messages are **not sent** unless
`PUSH_SEND_MOCK=true` (for the demo), and then the title starts with "MOCK - TEST ONLY".

### 3. Sending (worker, never in the request)

- When a notification row is recorded, a `send_notification` job is queued in the same
  transaction (existing work queue: retries with back-off, never blocks the moderator).
- The job picks the matching enabled subscriptions and sends one message per device through
  Firebase's HTTP v1 API (`google-auth` gets a short-lived access token from the key file).
- Per-device result stored in `push_deliveries(notification_id, subscription_id, status,
  error, sent_at)`; the notification's own status becomes `sent` / `partly_sent` / `failed` /
  `no_recipients` / `not_sent_channel_disabled`.
- Firebase says the device is gone (UNREGISTERED / 404) -> subscription disabled immediately;
  repeated other failures (5) -> disabled. Disabled rows and delivery records older than 30
  days are deleted by the hourly cleanup.
- Switched off unless `FCM_ENABLED=true` and the key file exists; `demo check` shows it.

### 4. The message (what the browser receives)

A data message with: `kind`, `id` (alert or incident), `title` and `body` (in the device's
language choice: English, Hindi or both), `label`, `district`, `lat`/`lon` (coarse, about
1 km), `radius_m` (fast alerts), `url` (website page to open), `is_mock`. High urgency, time
to live 1 h for fast alerts, 6 h otherwise. The website shows it; loud only inside the circle.

### 5. Path to B (Omar: must stay possible)

All sending goes through one function `deliver(notification)` that asks a **strategy** for
recipients. Today: `per_device` (A). Later: `topics` (B) - devices are also subscribed to
Firebase topics `district-<name>` and one message per district is sent. Switch with
`PUSH_STRATEGY=topics`; the `push_subscriptions` table stays the list of who signed up, so
moving to B needs no data migration and the API for the website does not change.

### 6. For the frontend team (added to FRONTEND_GUIDE.md)

Firebase web setup values (project id, web app config, public web push key - these are public),
the subscribe/update/delete calls, the payload, and the rule "warn loudly only inside the
circle; always show the label".

## Spec and settings

New settings: `FIREBASE_PROJECT_ID`, `FIREBASE_CREDENTIALS_FILE` (default
`Local-Tools/secrets/firebase-service-account.json`), `PUSH_SEND_MOCK=false`,
`PUSH_STRATEGY=per_device`. Existing `FCM_ENABLED` becomes real. `sources.yaml` `fcm` becomes
implemented. Decision logged in DECISIONS.md.

## Builder's calls (decided by Claude, Omar may change)

- No account needed to receive alerts; the token proves ownership of a sign-up.
- Language choice per device (en / hi / both), default both.
- Fast alerts live 1 h in Firebase's queue, other messages 6 h (an old warning is not useful).
- Disable a device after 5 failures in a row; delete unsubscribed rows immediately.
- An incident's district is found from its point at send time (district borders); an incident
  without a point goes only to devices signed up for `"all"`.
- Sign-up changes are limited to 20 per hour per sender (keyed hash, like reports); tokens
  longer than 4096 characters or with unknown platforms are refused (422).
- Order of work: everything above can be built and tested with a fake sender before the
  Firebase project exists; the real send is switched on after Omar creates the project and
  approves the library download.
