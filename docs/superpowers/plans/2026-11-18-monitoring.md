# Monitoring (live health) - Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Checkbox steps.

**Goal:** One admin-only set of live numbers + plain-English warnings (API for the frontend admin screen) and a built-in page `/monitor` with login, so silent failures are noticed.
**Architecture:** `src/cheqworld/monitoring/service.py` builds a snapshot from tables that already record everything (raw_items, work_queue, jobs, sources runtime, media_files, review_tasks, notifications, push_*, fast_alerts); `GET /v1/admin/monitor?window=1h|24h|7d` (admin); `GET /monitor` serves one self-contained HTML page (no outside libraries) that logs in with the normal login and refreshes every 60 s.
**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core async, PostgreSQL, pytest.
**Spec:** approved by Omar 18 Nov 2026 (spec P0 "inference and cost monitoring - basic": requests, processing time, failures, queue length).

## Global Constraints
- Admin only (moderator → 403, no login → 401); the page itself holds no data until login.
- No new tables, no outside services, Rs 0; MOCK items counted only while MOCK_MODE=true (snapshot says so).
- Snapshot sections and keys exactly: `window`, `generated_at`, `mock_included`, `reports{total, by_type, waiting_review, oldest_waiting_min, background_waiting}` (waiting_review = community reports + official warnings; news/satellite in background_waiting - Omar 18 Nov), `processing{done, avg_s, slowest_s, queued, failed, dead}`, `feeds[{id, name, state, freshness, last_success_at, failures}]`, `models[{method, used, low_confidence, failed}]`, `push{enabled, devices, sent, partly_sent, failed, no_recipients}`, `fast_alerts{created, confirmed, cancelled, active}`, `reviews{decided, auto_closed, avg_decision_min}`, `warnings[{level: warning|critical, text}]`.
- Warnings (plain English): enabled feed not fresh (warning; critical when last success > 3 h); a ready job waiting > 5 min (critical: "worker may be stopped"); urgent review waiting > 15 min, a community report or official warning waiting > 60 min (warning; news/satellite never warn - Omar 18 Nov); report/push jobs failed for good (warning; feed polls excluded - Omar 18 Nov); push on and failure rate > 20 % in the window (warning); dead jobs in the window (warning); free disk below MIN_FREE_DISK_GB (critical).
- Page: plain HTML/CSS/JS inside the backend; light/dark; works at phone width; token kept in memory only (never stored, never in the URL); "Log out" button.

## Review Focus
- A moderator (not admin) gets 403 from the API (Task 1 `test_monitor_admin_only`).
- Empty system (no data) → zeros and no crash (Task 1 `test_monitor_empty_system`).
- Window parameter other than 1h/24h/7d → 422 (Task 1).
- The page never contains numbers or secrets before login (Task 2 `test_monitor_page_has_no_data`).

### Task 1: Snapshot + API
- Tests `tests/test_monitoring.py`: `test_monitor_admin_only`, `test_monitor_empty_system`, `test_monitor_counts_reports_and_processing`, `test_monitor_models_push_fast_alerts`, `test_monitor_warnings` (stopped worker, old urgent task, stale feed), `test_monitor_window_validation`.
### Task 2: Built-in page
- `GET /monitor` (HTML, no auth, no data) + tests `test_monitor_page_has_no_data`, `test_monitor_page_uses_login_and_api`; docs (DEMO.md, SETUP.md, FRONTEND_GUIDE admin section), openapi.json.
