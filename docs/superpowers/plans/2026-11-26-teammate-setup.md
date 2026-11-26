# Teammate setup – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** a teammate on Mac or Windows (WSL) gets a working backend copy with two commands.
**Architecture:** new module `src/cheqworld/teammate.py` (env, models, map data, setup
orchestration reusing `demo` helpers and the existing importers); two CLI commands.
**Tech Stack:** Python, httpx, gzip, Docker compose, Alembic.
**Spec:** `docs/superpowers/specs/2026-11-26-teammate-setup-design.md`

## Global Constraints
- Never overwrite an existing `.env`; never print secrets.
- Model files verified by SHA-256 before use; pinned revisions only.
- Database with data and an old migration: refuse, never migrate automatically.

## Review Focus
- Interrupted download -> no half file left under the final name (`.part` then rename).
- Wrong checksum -> file deleted, clear message, non-zero exit.
- `setup` run twice -> no duplicate imports, same secret kept.
- `.env` exists but `INTAKE_HASH_SECRET=` empty -> filled, other lines untouched.
- Database already has boundaries -> import skipped.

### Task 1: `teammate.py` + CLI (tests: `tests/test_teammate.py`)
Interfaces: `ensure_env(root: Path) -> list[str]`; `MODEL_FILES: tuple[ModelFile, ...]`
(`path`, `url`, `size`, `sha256`); `download_models(models_dir: Path, *, client=None,
say=print) -> dict[str, int]` (`downloaded`, `present`); `SetupError`;
`async import_map_data_if_empty(engine, *, boundaries: Path, places: Path) -> list[str]`;
`setup(settings) -> None`. CLI: `setup`, `download-models`.
- [ ] tests first (env new/existing/empty secret; download ok/skip/bad checksum via
  httpx.MockTransport; manifest matches the settings' model folders; map import once;
  setup without Docker explains; seed files exist and are gzip GeoJSON) -> fail -> implement
  -> pass -> commit.

### Task 2: guide + docs
`docs/TEAMMATE_SETUP.md`, README link, SETUP.md prerequisites line, `seed-data/osm/NOTICE.md`
(ODbL credit), DECISIONS line. Commit. Then ruff + full pytest, fresh review, fix, merge
(pre-approved by Omar), push, after-merge routine.
