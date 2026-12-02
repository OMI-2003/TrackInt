# Work Queue Housekeeping Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Honest 24 h failure line in `demo check`, hourly deletion of finished jobs older than 14 days, one retry for GDELT connection drops.

**Architecture:** Two small functions next to `queue_stats()` in `jobs/queue.py` (`recent_failures`, `cleanup_finished`); `demo.py` gets a pure `queue_check()` that builds the line; the worker's existing hourly housekeeping calls `cleanup_finished`; the GDELT connector gets a `_get()` helper that retries once.

**Tech Stack:** Python 3.12, SQLAlchemy Core (async), PostgreSQL, httpx, pytest (anyio).

**Spec:** `docs/superpowers/specs/2026-12-02-queue-housekeeping-design.md`

## Global Constraints
- `/health/ready`, `queue_stats()` and every API response stay unchanged.
- Never delete queued or running jobs; never delete failed/dead `process_report` jobs.
- The `jobs` table (feed run log) is not touched.
- Setting `WORK_QUEUE_KEEP_DAYS`, default 14, minimum 1; documented in `.env.example`.
- GDELT retry only for `httpx.ReadError`, `httpx.ReadTimeout`, `httpx.RemoteProtocolError`; wait 3 s; exactly one extra try.
- Plain English in log/check texts. Run with `UV_PROJECT_ENVIRONMENT=../Local-Tools/venv`.

## Review Focus
- A finished job with `finished_at` NULL (old rows, lease-expired dead rows before finished_at was set): aged by `updated_at` instead — test in Task 2.
- A report submitted >14 days ago whose `process_report` succeeded: after cleanup `GET /v1/reports/{id}` must still say "processed" (it reads events first) — test in Task 2.
- A job that failed 23 h ago vs 25 h ago: only the first counts in the 24 h line — test in Task 1.
- GDELT `ConnectError` (no internet): no retry, the poll fails at once as today — test in Task 3.
- Cleanup errors must not stop the worker: it runs inside the existing housekeeping `try` (no new loop) — checked in review.

---

### Task 1: 24-hour failure line in `demo check`

**Files:**
- Modify: `src/cheqworld/jobs/queue.py` (add `recent_failures` after `queue_stats`)
- Modify: `src/cheqworld/demo.py:323-337` (use `queue_check`)
- Test: `tests/test_worker.py`, `tests/test_demo.py`

**Interfaces:**
- Produces: `async def recent_failures(conn: Conn, hours: int = 24) -> dict[str, int]` returning `{"feed_checks": n, "reports_and_push": m}` — failed + dead jobs whose `coalesce(finished_at, updated_at) >= now() - hours`; `feed_checks` = kind `poll_source`, the rest = `reports_and_push`.
- Produces: `def queue_check(stats: dict, recent: dict[str, int]) -> Check` in `demo.py`.

- [ ] **Step 1: Failing tests**

`tests/test_worker.py::test_recent_failures_counts_last_24_hours_and_splits_feeds`: enqueue 3 `poll_source` jobs and 1 `process_report`-like job (kind `"process_report"`, no raw_item_id), set them via `update(q)` to status failed/dead with `finished_at = now() - 23 h` (2 polls + the report) and one poll with `finished_at = now() - 25 h`; assert `await queue.recent_failures(conn) == {"feed_checks": 2, "reports_and_push": 1}`.

`tests/test_demo.py`:
```python
def test_queue_line_shows_last_24_hours_only():
    stats = {"counts": {"queued": 0, "failed": 275, "dead": 1}, "oldest_ready_age_s": None}
    c = demo.queue_check(stats, {"feed_checks": 8, "reports_and_push": 0})
    assert c.status == demo.OK
    assert c.detail == ("0 job(s) waiting · last 24 h: 8 feed check(s) failed (outside server "
                        "or no internet, tried again at the next interval), 0 report/push "
                        "job(s) failed")

def test_queue_line_warns_when_a_report_or_push_job_failed():
    stats = {"counts": {"queued": 0}, "oldest_ready_age_s": None}
    c = demo.queue_check(stats, {"feed_checks": 0, "reports_and_push": 2})
    assert c.status == demo.WARN and "2 report/push job(s) failed" in c.detail
    assert "worker log" in c.detail

def test_queue_line_still_flags_a_stuck_queue():
    stats = {"counts": {"queued": 4}, "oldest_ready_age_s": 900}
    c = demo.queue_check(stats, {"feed_checks": 0, "reports_and_push": 0})
    assert c.status == demo.FAIL and "oldest 15 min" in c.detail
```
(Use the actual `Check` field names from `demo.py`; if the detail field is named differently, adapt the attribute, not the text.)

- [ ] **Step 2: Run** `CHEQWORLD_REQUIRE_DB=1 uv run pytest tests/test_worker.py tests/test_demo.py -q -k "recent_failures or queue_line"` — expect FAIL (missing names).
- [ ] **Step 3: Implement** `recent_failures` (one grouped `select` with `case(kind == "poll_source")`) and `queue_check` (the stuck-queue FAIL text stays exactly as today; WARN text appends " - see the worker log"). In `_database_checks`, call `recent_failures(conn)` in the same connection block and replace the inline queue lines with `out.append(queue_check(q, recent))`.
- [ ] **Step 4: Run** the same command — PASS; also `uv run pytest tests/test_demo.py -q` — all pass.
- [ ] **Step 5: Commit** `Demo check: work queue line shows failures of the last 24 h, reports apart from feed checks`.

### Task 2: Delete finished jobs older than 14 days (hourly)

**Files:**
- Modify: `src/cheqworld/config.py` (near `worker_lease_minutes`)
- Modify: `src/cheqworld/jobs/queue.py` (add `cleanup_finished`)
- Modify: `src/cheqworld/jobs/worker.py:224-258` (call it in the hourly housekeeping transaction, log the count)
- Modify: `.env.example` (worker section), `docs/DECISIONS.md` (dated line)
- Test: `tests/test_worker.py`, `tests/test_reports_api.py` or the file that already tests `GET /v1/reports/{id}` (find with `grep -rln "reports/{" tests`)

**Interfaces:**
- Produces: `work_queue_keep_days: int = 14` in `Settings` (env `WORK_QUEUE_KEEP_DAYS`), refused below 1 the same way `config.py` already validates other settings (validator raising `ValueError`).
- Produces: `async def cleanup_finished(conn: Conn, keep_days: int) -> int` — deletes rows with status in (succeeded, failed, dead) and `coalesce(finished_at, updated_at) < now() - keep_days`, except `kind == "process_report"` with status failed/dead. Returns rows deleted.

- [ ] **Step 1: Failing tests**

`test_cleanup_finished_removes_only_old_finished_jobs`: create (via enqueue + `update(q)` setting status / finished_at / updated_at):
| kind | status | age | expected |
|---|---|---|---|
| poll_source | succeeded | 15 d | deleted |
| poll_source | failed | 15 d | deleted |
| poll_source | dead, finished_at NULL, updated_at 15 d | — | deleted |
| send_notification | failed | 15 d | deleted |
| process_report | succeeded | 15 d | deleted |
| process_report | failed | 15 d | kept |
| process_report | dead | 15 d | kept |
| poll_source | succeeded | 13 d | kept |
| poll_source | queued (run_after 15 d ago) | — | kept |
| poll_source | running (locked_at 15 d ago) | — | kept |
Assert return value `== 5` and the remaining ids are exactly the 5 kept.

`test_settings_work_queue_keep_days`: `Settings(_env_file=None).work_queue_keep_days == 14`; `Settings(_env_file=None, work_queue_keep_days=0)` raises `ValidationError`.

`test_old_processed_report_still_says_processed_after_cleanup` (in the reports API test file, using its existing client/report helpers): submit a report, process it, age its `process_report` job by 15 d, run `cleanup_finished(conn, 14)`, then `GET /v1/reports/{id}` → `status == "processed"`.

- [ ] **Step 2: Run** these tests — FAIL.
- [ ] **Step 3: Implement** setting, `cleanup_finished`, and in the worker housekeeping block `jobs_removed = await queue.cleanup_finished(conn, ctx.settings.work_queue_keep_days)` inside the existing `async with ctx.engine.begin()`; after the block `if jobs_removed: log.info("Removed %s finished job(s) older than %s days from the work queue", jobs_removed, ctx.settings.work_queue_keep_days)`. `.env.example`: `WORK_QUEUE_KEEP_DAYS=14` with a one-line comment (finished jobs older than this are deleted hourly; failed report jobs are kept). DECISIONS.md: dated 2 Dec 2026 line for the whole housekeeping change (24 h line, 14-day cleanup, GDELT retry; approved by Omar).
- [ ] **Step 4: Run** — PASS; `uv run pytest tests/test_worker.py tests/test_worker_lanes.py -q` all pass.
- [ ] **Step 5: Commit** `Worker: delete finished work queue jobs older than WORK_QUEUE_KEEP_DAYS (14), keep failed report jobs`.

### Task 3: GDELT retries once when its server drops the connection

**Files:**
- Modify: `src/cheqworld/connectors/gdelt.py` (constants near `CATCH_UP_SLOTS`, helper, use it for the index and file `client.get` calls in `fetch_live`)
- Test: `tests/test_gdelt.py`

**Interfaces:**
- Produces: `RETRY_WAIT_S = 3.0`, `RETRYABLE = (httpx.ReadError, httpx.ReadTimeout, httpx.RemoteProtocolError)`, `async def _get(client: httpx.AsyncClient, url: str) -> httpx.Response` — one retry after `await asyncio.sleep(RETRY_WAIT_S)` on `RETRYABLE`; the second error propagates.

- [ ] **Step 1: Failing tests** (monkeypatch `gdelt.RETRY_WAIT_S` to 0; wrap `_server(...)` from the existing tests)
  - `test_a_dropped_connection_is_tried_once_more`: the newest English file raises `httpx.ReadError("drop")` on its first request only → `fetch_live` returns the same 2 items as `test_live_fetch_reads_both_streams_once_and_keeps_only_relevant`; that file was requested exactly 2 times.
  - `test_a_second_drop_fails_the_poll`: that file raises `httpx.ReadTimeout` every time → `pytest.raises(httpx.ReadTimeout)`; requested exactly 2 times.
  - `test_no_internet_is_not_retried`: `lastupdate.txt` raises `httpx.ConnectError` → `pytest.raises(httpx.ConnectError)`; requested exactly 1 time.
- [ ] **Step 2: Run** `uv run pytest tests/test_gdelt.py -q` — the new tests FAIL.
- [ ] **Step 3: Implement** `_get` and replace the two `client.get(...)` calls in `fetch_live`. Update the module docstring with one sentence about the retry.
- [ ] **Step 4: Run** `uv run pytest tests/test_gdelt.py -q` — all PASS.
- [ ] **Step 5: Commit** `GDELT: try a file once more when the server drops the connection`.

### Task 4: Full checks

- [ ] `uv run ruff check .` — clean.
- [ ] `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` — 0 failed, 0 skipped (was 1245 + the new tests).
- [ ] Fresh reviewer on `9511904..HEAD`; fix Critical/Important test-first.
- [ ] Demo: back up the DB to `Local-Tools/backups/cheqworld_dev-20261202-before-queue-cleanup.dump`, add `WORK_QUEUE_KEEP_DAYS=14` to `.env` only if wanted (default already 14), `demo stop --keep-database` + `demo start`, confirm the new queue line and (within an hour) the worker log line; count rows before/after.
