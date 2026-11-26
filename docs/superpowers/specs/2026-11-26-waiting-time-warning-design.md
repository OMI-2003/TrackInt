# Waiting-time warning – short design

Date: 26 Nov 2026. Approved by Omar ("ya feels right, let's go with this only for the MVP").
Item 3 of 4 of the moderator improvements. LOCAL BRANCH ONLY (`feature/moderator-hints`).

## Why
A report that waits too long must stand out. Help only: nothing is decided or hidden.

## Design
- Backend adds `waiting_minutes` and `waiting_level` (`ok` / `amber` / `red`) to every card of
  `GET /v1/review/tasks` (both modes), `GET /v1/review/unverified` and `GET /v1/review/now`.
  Thresholds in `config/alert_rules.yaml` → `needs_me_now.waiting_levels` (amber 30 min, red 2 h).
  Groups count from their oldest open report (as in "Needs me now"); tasks from `created_at`.
- Moderator page: "⏱ waiting 42 min" line on each card, amber / red edge; shown on every tab
  except Background and Confirmed.
- Health page: the existing "waiting more than 1 hour" warning stays; a new CRITICAL line when
  reports (same sources as that warning) wait more than the red threshold.

## Plan for growth
Thresholds are configuration; a future per-hazard threshold (e.g. faster for cloudburst) is one
more config map read by the same helper.

## Approaches
1. Backend computes the level (picked): one rule for the page and any future moderator app.
2. Page computes it from `created_at`: no API change, but thresholds hard-coded in JS.
