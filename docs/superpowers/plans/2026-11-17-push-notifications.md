# Push Notifications (step 9C) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every recorded notification (fast alert, CONFIRMED/CANCELLED, incident published/changed) is delivered by Firebase push to the devices signed up for its district, with per-device results; sign-up needs no account; switching later to Firebase topics (approach B) is a setting.

**Architecture:** New `push_subscriptions` and `push_deliveries` tables (migration 0010). Public sign-up API in `api/routes_push.py`. Sending lives in `src/cheqworld/notifications/push.py` (payload builder, sender interface, Firebase HTTP v1 sender, fake sender) and `notifications/deliver.py` (recipients strategy + worker job `send_notification`). Recording a notification queues the job in the same transaction; the worker sends. Everything is off unless `FCM_ENABLED=true` and the key file exists.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core async, PostgreSQL, httpx, `google-auth` (installed only after Omar's approval, imported lazily), pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-11-17-push-notifications-design.md` (approved by Omar 17 Nov 2026)

## Global Constraints

- Off by default: `FCM_ENABLED=false`; then notifications keep status `not_sent_channel_disabled` and no job sends anything.
- Settings: `FIREBASE_PROJECT_ID=""`, `FIREBASE_CREDENTIALS_FILE` default `Local-Tools/secrets/firebase-service-account.json`, `PUSH_SEND_MOCK=false`, `PUSH_STRATEGY=per_device` (only value accepted now; `topics` → clear "not built yet" error at startup).
- The key file is never read into logs, Git, API responses or the website. Tokens are never logged in full (first 8 characters only).
- Sign-up needs no login; the token proves ownership. Platforms `web|android|ios`; districts = the 13 Uttarakhand districts or `"all"`; language `en|hi|both` (default `both`); token ≤ 4096 chars; ≤ 200 sign-up changes per hour per sender (keyed hash; raised from 20 by Omar 18 Nov; unchanged re-sign-ups not counted) → 429.
- Unsubscribed rows are deleted immediately. Device gone (Firebase `UNREGISTERED` only; a plain 404 may be a wrong project id) → disabled at once; 5 device-caused failures (HTTP 400), counted once per message per device, → disabled. Outages and setup errors (401/403/404/429/5xx, network) never count against devices. (Changed after the branch review, 18 Nov.) Disabled rows and delivery rows older than 30 days are deleted hourly.
- MOCK notifications are not sent unless `PUSH_SEND_MOCK=true`; then the title starts with `MOCK - TEST ONLY: `.
- Message TTL: 1 h for `fast_alert*`, 6 h otherwise; urgency high. Coordinates rounded to 2 decimals.
- Notification status after delivery: `sent`, `partly_sent`, `failed`, `no_recipients`, `not_sent_channel_disabled`, `mock_logged`.
- A slow or failing push service never blocks report processing or moderator actions (sending only in the worker job).
- Every task: ruff clean, full pytest green, 0 skipped.

## Review Focus

- Same token signed up twice (two tabs, page reload) → one row, updated (Task 2 `test_same_token_updates_not_duplicates`).
- A device in two districts when one alert concerns both → one message, not two (Task 4 `test_one_message_per_device`).
- Firebase answering 429/500 for some devices → those deliveries `failed`, job retried only for them, others not re-sent (Task 4 `test_retry_resends_only_failed_devices`).
- Notification for an incident without a location → only `"all"` devices (Task 4 `test_incident_without_point_goes_to_all_only`).
- Key file missing while `FCM_ENABLED=true` → `demo check` shows `[FAIL]`, nothing crashes, status stays `not_sent_channel_disabled` (Task 5 `test_missing_key_file_is_reported`).

---

### Task 1: Settings, tables (migration 0010)

**Files:** Modify `src/cheqworld/config.py`, `.env.example`, `src/cheqworld/db/tables.py`; Create `migrations/versions/0010_push.py`; Test `tests/test_push_config.py`, `tests/test_db_migrations.py` (add `PUSH = {"push_subscriptions", "push_deliveries"}` row `("0009", PUSH)` and add PUSH to every older row).

**Interfaces — produces:**
- `Settings.firebase_project_id: str = ""`, `firebase_credentials_file: Path | None = None` + property `firebase_credentials_path -> Path` (default `local_tools_dir/"secrets"/"firebase-service-account.json"`), `push_send_mock: bool = False`, `push_strategy: str = "per_device"`.
- `push_subscriptions(id, token text UNIQUE NOT NULL, platform CHECK in web/android/ios, districts text[] NOT NULL, language CHECK in en/hi/both, sender_hash, created_at, last_seen_at, failure_count int default 0, disabled_at, disabled_reason)`; GIN index on districts.
- `push_deliveries(notification_id → notifications CASCADE, subscription_id → push_subscriptions CASCADE, status CHECK in sent/failed/gone, error, attempted_at, PK both)`.

- [ ] **Step 1:** tests `test_push_settings_defaults` (values above; `firebase_credentials_path` ends with `secrets/firebase-service-account.json`) and the migration rows.
- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** `tests/test_push_config.py tests/test_db_migrations.py tests/test_config.py` → PASS (update the check-constraint count: +3).
- [ ] **Step 5:** commit "Push: settings and tables (migration 0010)".

### Task 2: Sign-up API (public)

**Files:** Create `src/cheqworld/api/routes_push.py`; Modify `src/cheqworld/main.py` (include router); Test `tests/test_push_subscriptions.py`.

**Interfaces — produces:** `POST /v1/push/subscriptions` (201 new / 200 updated) and `PUT` (200; 404 if unknown token) with body `PushSubscriptionIn{token: str, platform: Literal["web","android","ios"], districts: list[str] (1–14), language: Literal["en","hi","both"]="both"}` → `{id, platform, districts, language, created_at}` (never echoes the token); `DELETE /v1/push/subscriptions` body `{token}` → 204 (404 if unknown). District names validated against `admin_boundaries` (level 5, Uttarakhand) or `"all"` → 422 listing valid names.

- [ ] **Step 1:** tests `test_sign_up_without_login`, `test_same_token_updates_not_duplicates`, `test_unknown_district_rejected` (422 lists the 13 names), `test_all_districts`, `test_delete_removes_row`, `test_put_unknown_token_404`, `test_token_not_echoed`, `test_too_many_changes_429` (21st change within an hour from one sender), `test_long_token_rejected`.
- [ ] **Step 2:** run → FAIL. **Step 3:** implement (sender hash via `intake.sender_hash`/`client_ip`; count rows with that `sender_hash` and `last_seen_at` in the last hour). **Step 4:** PASS + `tests/test_api_flow.py`.
- [ ] **Step 5:** commit "Push: public sign-up API (no login)".

### Task 3: Firebase sender and message format

**Files:** Create `src/cheqworld/notifications/push.py`; Test `tests/test_push_sender.py`.

**Interfaces — produces:**
- `@dataclass PushMessage(kind, ref_id, title_en, title_hi, body_en, body_hi, label, district, lat, lon, radius_m, url, is_mock)`.
- `def fcm_payload(msg: PushMessage, token: str, language: str) -> dict` — HTTP v1 body: `{"message": {"token", "data": {all fields as strings, "title", "body" chosen by language ("both" = "<en> / <hi>")}, "webpush": {"headers": {"Urgency": "high", "TTL": "3600"|"21600"}}, "android": {"priority": "high", "ttl": "3600s"|"21600s"}}}`; MOCK title prefix when `is_mock`.
- `@dataclass SendResult(status: Literal["sent","gone","failed"], error: str | None)`.
- `class FcmSender` with `__init__(project_id: str, token_provider: Callable[[], str], client: httpx.AsyncClient)` and `async def send(token, payload) -> SendResult` (200 → sent; 404 or error status `UNREGISTERED` → gone; other → failed with short error, no token in it).
- `class FakeSender` (records calls; configurable result per token) for tests and dev.
- `def google_token_provider(path: Path) -> Callable[[], str]` (lazy `google.oauth2.service_account`, scope `https://www.googleapis.com/auth/firebase.messaging`, refreshes when expired).
- `def get_sender(settings) -> FcmSender | None` (None unless `fcm_enabled`, project id set and key file exists).

- [ ] **Step 1:** tests `test_payload_languages`, `test_payload_ttl_by_kind`, `test_mock_title_prefix`, `test_payload_has_no_exact_location` (2 decimals), `test_fcm_sender_results` (httpx `MockTransport`: 200 / 404 / `UNREGISTERED` / 500), `test_get_sender_off_without_key_file`.
- [ ] **Step 2:** FAIL. **Step 3:** implement (google-auth only imported inside `google_token_provider`). **Step 4:** PASS.
- [ ] **Step 5:** commit "Push: Firebase HTTP v1 sender and message format".

### Task 4: Delivery job (who gets what)

**Files:** Create `src/cheqworld/notifications/deliver.py`; Modify `src/cheqworld/notifications/service.py` (queue job), `src/cheqworld/fast_alerts/gate.py` (`record_message` queues job), `src/cheqworld/jobs/worker.py` (`default_handlers` adds `send_notification`), `src/cheqworld/schemas/records.py` (status Literal widened); Test `tests/test_push_delivery.py`.

**Interfaces — consumes:** Task 1 tables, Task 3 `PushMessage`, `fcm_payload`, `get_sender`, `FakeSender`. **Produces:** `SEND_NOTIFICATION = "send_notification"`; `async def queue_delivery(conn, notification_id) -> None` (payload `{"notification_id"}`; no-op unless `fcm_enabled`); `async def recipients(conn, settings, notification_row) -> list[dict]` (strategy `per_device`: enabled subscriptions whose districts contain the target district or `"all"`; one row per device); `async def deliver_job(ctx, job, sender=None)`; `async def message_for(conn, rules, notification_row) -> PushMessage` (fast alerts: alert row; incidents: incident row + district via `risk.service.district_at`).

- [ ] **Step 1:** tests (with `FakeSender` injected via monkeypatching `get_sender`): `test_fast_alert_reaches_district_devices` (Chamoli + "all" get it, Dehradun does not; status `sent`; deliveries rows), `test_one_message_per_device`, `test_incident_publish_reaches_its_district`, `test_incident_without_point_goes_to_all_only`, `test_gone_device_disabled`, `test_five_failures_disable`, `test_retry_resends_only_failed_devices`, `test_mock_not_sent_unless_allowed`, `test_no_recipients_status`, `test_disabled_channel_queues_nothing`.
- [ ] **Step 2:** FAIL. **Step 3:** implement. **Step 4:** PASS + all `tests/test_fast_alert_*.py`, `tests/test_lifecycle_and_auth.py`.
- [ ] **Step 5:** commit "Push: delivery job - district devices, results, retries".

### Task 5: Cleanup, health check, strategy guard

**Files:** Modify `src/cheqworld/notifications/deliver.py` (`async def cleanup_push(conn, now) -> dict`), `src/cheqworld/jobs/worker.py` (hourly), `src/cheqworld/demo.py` (check line "Push (Firebase)"), `src/cheqworld/main.py` (startup refuses `PUSH_STRATEGY` other than `per_device` with "topics (approach B) is not built yet"); Test `tests/test_push_ops.py`.

- [ ] **Step 1:** tests `test_cleanup_deletes_old_disabled_and_deliveries`, `test_demo_check_push_line` (off → INFO; on + key → OK with device count; on + no key → FAIL), `test_missing_key_file_is_reported`, `test_topics_strategy_refused`.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5:** commit "Push: cleanup, health check line, strategy guard".

### Task 6: Docs, sources register, local test page

**Files:** Modify `docs/FRONTEND_GUIDE.md` (section "Push notifications": sign-up calls, payload, loud-only-inside-circle rule, Firebase web values come from the backend owner), `docs/SETUP.md` (Firebase steps, key file location), `docs/DECISIONS.md`, `docs/DATA_FLOW.md`, `config/sources.yaml` (`fcm`: implemented true, pending updated), `docs/openapi.json`; Create `tools/push-test/index.html` + `tools/push-test/firebase-messaging-sw.js` (a local page Omar opens to allow notifications, choose a district and sign up against the local API; Firebase web config pasted into a form, kept in the browser only) and CLI `cheqworld push-test --district <name>` (records a clearly labelled TEST notification and queues delivery).
- [ ] **Step 1:** test `test_push_test_command_sends_to_district` (FakeSender) and `test_sources_register_fcm_implemented`.
- [ ] **Step 2–4:** FAIL → implement → PASS; full suite + ruff.
- [ ] **Step 5:** commit "Push: docs, frontend guide, local test page".

### Task 7: Live check with Omar's Firebase project (after his steps)

- [ ] Omar: Firebase project created, key file in `Local-Tools/secrets/`, `google-auth` download approved.
- [ ] `uv add "google-auth[requests]"` (pinned), full suite.
- [ ] `.env`: `FCM_ENABLED=true`, `FIREBASE_PROJECT_ID=…`; restart worker; `demo check` → push line OK.
- [ ] Omar opens the test page, allows notifications, signs up for a district; `cheqworld push-test --district <it>` → notification appears on his screen; delivery row `sent`.
- [ ] Record result in DECISIONS.md and the resume note; commit.
