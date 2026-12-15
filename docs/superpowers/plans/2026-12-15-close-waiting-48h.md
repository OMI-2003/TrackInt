# Plan: close moderator items waiting longer than 48 h (15 Dec 2026)

Design: `docs/superpowers/specs/2026-12-15-close-waiting-48h-design.md`. Branch
`feature/close-waiting-48h` from main 0356e17.

1. **Tests first** - `tests/test_close_waiting.py` (needs the Docker database):
   setting = 48; 49 h earthquake closed, 47 h kept; future `expires_at` kept, closed after expiry;
   held kept; flagged community report closed + its UNVERIFIED group ended; pushed group kept;
   reopen works; reporter gets 0 points. Run -> fail (no `close_waiting`).
2. **Config** - `review_queue.close_waiting_after_hours: 48` with an English comment.
3. **Code** - `close_waiting` in `src/cheqworld/fast_alerts/queue_tools.py`.
4. **Worker** - call it in the 15-minute housekeeping (`src/cheqworld/jobs/worker.py`).
5. **Docs** - `docs/DECISIONS.md` line (Omar 15 Dec 2026), `docs/PROJECT_STATUS.md` if it lists
   the auto-close rules.
6. **Checks** - `uv run ruff check .`, full `CHEQWORLD_REQUIRE_DB=1 uv run pytest -q` (0 failed,
   0 skipped), fresh review of the branch, fix findings, ask Omar to merge.
