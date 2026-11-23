"""`.env.example` documents every setting, and only real settings; tests stay offline."""

import os
import re
import subprocess
import sys

import pytest

from cheqworld.config import PROJECT_ROOT, Settings

EXAMPLE = PROJECT_ROOT / ".env.example"
# Read by docker-compose.yml (database, pgAdmin viewer), not by the app.
COMPOSE_ONLY = {"POSTGRES_PASSWORD", "PGADMIN_EMAIL", "PGADMIN_PASSWORD",
                "PGADMIN_READONLY_DB_PASSWORD"}


def example_keys() -> set[str]:
    """Keys written as `KEY=` or commented out as `# KEY=`."""
    pattern = re.compile(r"^#?\s*([A-Z][A-Z0-9_]*)=")
    return {m.group(1) for line in EXAMPLE.read_text().splitlines()
            if (m := pattern.match(line))}


def test_env_example_lists_every_setting():
    settings = {name.upper() for name in Settings.model_fields}
    assert settings - example_keys() == set()


def test_env_example_has_no_unknown_keys():
    settings = {name.upper() for name in Settings.model_fields}
    assert example_keys() - settings - COMPOSE_ONLY == set()


def test_env_example_loads():
    Settings(_env_file=EXAMPLE)


ONLINE_ENV_FILE = ("SOURCES_ENABLED=usgs_earthquakes,gdelt\nSCHEDULER_ENABLED=true\n"
                   "FIRMS_MAP_KEY=would-go-online\nOSRM_URL=http://127.0.0.1:5001\n")


def test_tests_stay_offline_even_if_env_file_enables_polling(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(ONLINE_ENV_FILE)
    s = Settings(_env_file=env_file)
    assert s.enabled_source_ids == set() and s.scheduler_enabled is False
    assert s.firms_map_key == "" and s.osrm_url == ""


def test_processes_started_by_tests_stay_offline_too(tmp_path):
    (tmp_path / ".env").write_text(ONLINE_ENV_FILE)
    code = ("from cheqworld.config import Settings; s = Settings(); "
            "print(s.sources_enabled, s.scheduler_enabled, bool(s.firms_map_key), s.osrm_url)")
    out = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True,
                         text=True, timeout=60, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
                                                     "PYTHONPATH": str(PROJECT_ROOT / "src")})
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["False", "False"]  # empty sources, polling off, no key, no OSRM


def test_cors_only_for_listed_frontends(pg_url, tmp_path):
    from fastapi.testclient import TestClient

    from cheqworld.main import create_app

    allowed = "http://localhost:3000"
    s = Settings(_env_file=None, database_url=pg_url, media_store_dir=tmp_path,
                 cors_origins=allowed)
    with TestClient(create_app(s)) as client:
        ok = client.options("/v1/alerts", headers={"Origin": allowed,
                                                   "Access-Control-Request-Method": "GET"})
        assert ok.headers.get("access-control-allow-origin") == allowed
        other = client.get("/health", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in other.headers
    with TestClient(create_app(Settings(_env_file=None, database_url=pg_url,
                                        media_store_dir=tmp_path))) as client:
        none = client.get("/health", headers={"Origin": allowed})
        assert "access-control-allow-origin" not in none.headers
    with pytest.raises(ValueError, match="not '\\*'"):
        _ = Settings(_env_file=None, cors_origins="*").cors_origin_list


def test_exported_openapi_is_up_to_date():
    """docs/openapi.json is what the frontend team uses; regenerate with
    `uv run cheqworld export-openapi` whenever routes change."""
    from cheqworld.cli import openapi_json

    saved = (PROJECT_ROOT / "docs" / "openapi.json").read_text(encoding="utf-8")
    assert saved == openapi_json() + "\n", "run: uv run cheqworld export-openapi"


def test_source_notes_current(registry):
    """Notes the frontend shows must describe today's status (fixed 18 Nov 2026)."""
    stale = {"osm_geofabrik": "Approval to download",
             "usgs_earthquakes": "Approval for the first live fetch",
             "nasa_firms": "until real state borders",
             "sachet": "email not yet sent"}   # sent by Omar on 23 Nov 2026
    for source_id, old in stale.items():
        assert old not in (registry[source_id].pending or ""), source_id


def test_alert_rules_cached():
    """Read once, not for every report."""
    from cheqworld.config import PROJECT_ROOT
    from cheqworld.config_files import load_alert_rules
    assert load_alert_rules(PROJECT_ROOT / "config") is load_alert_rules(PROJECT_ROOT / "config")
