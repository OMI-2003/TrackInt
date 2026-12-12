"""Step 9B local demo: sample data (through the real pipeline, worker and review rules) and the
`cheqworld demo` start / check / stop helpers. Nothing here starts Docker or calls the internet."""

import asyncio
import os
import subprocess
import sys
from datetime import timedelta

import pytest
from apiutil import MOD, drain_worker
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_boundaries import AS_OF, FEATURES, write_seq

from cheqworld import demo, mock_seed
from cheqworld.config import PROJECT_ROOT
from cheqworld.config_files import load_taxonomy
from cheqworld.core.timeutil import utcnow
from cheqworld.db import create_engine
from cheqworld.db import tables as t
from cheqworld.geo.boundaries import import_boundaries
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.main import create_app


def run(settings, fn):
    async def go():
        engine = create_engine(settings)
        try:
            return await fn(PipelineContext(engine=engine, settings=settings,
                                            taxonomy=load_taxonomy(settings.config_dir)))
        finally:
            await engine.dispose()
    return asyncio.run(go())


def count(settings, table, **where) -> int:
    async def go(ctx):
        q = select(func.count()).select_from(table)
        for col, value in where.items():
            q = q.where(table.c[col] == value)
        async with ctx.engine.connect() as conn:
            return (await conn.execute(q)).scalar_one()
    return run(settings, go)


@pytest.fixture
def mock_settings(settings, tmp_path):
    """Mock mode on, made-up district squares ("Dehradun" lon 78-79, "Chamoli" lon 79-80)."""
    s = settings.model_copy(update={"mock_mode": True})
    run(s, lambda ctx: import_boundaries(ctx.engine, write_seq(tmp_path / "b.geojsonseq",
                                                               FEATURES), AS_OF))
    return s


def media_files(settings) -> list:
    return [p for p in settings.media_dir.rglob("*") if p.is_file()]


def test_samples_show_every_step_and_risk_levels(mock_settings):
    s = mock_settings
    loaded = run(s, lambda ctx: mock_seed.seed(ctx, with_incidents=True))
    assert loaded == {"places": 11, "facilities": 7, "reports": len(mock_seed.REPORTS),
                      "files_queued": 5, "incidents": 2}
    assert len(media_files(s)) == 5
    # The files wait for the background worker, like real uploads.
    assert count(s, t.work_queue, status="queued", kind="process_report") == 5
    assert {j["status"] for j in drain_worker(s)} == {"succeeded"}
    assert count(s, t.events, is_mock=True) == len(mock_seed.REPORTS)
    assert count(s, t.events, is_mock=False) == 0

    with TestClient(create_app(s)) as client:
        body = client.get("/v1/risk/districts").json()
        levels = {d["district"]: d["level"] for d in body["districts"]}
        # Joshimath landslide verified -> Chamoli HIGH; Rudraprayag rain preliminary -> MEDIUM
        # (Rudraprayag lies inside the made-up "Dehradun" square in this test).
        assert levels == {"Chamoli": "high", "Dehradun": "medium"}

        incidents = client.get("/v1/incidents", headers=MOD).json()
        assert sorted(i["state"] for i in incidents) == ["preliminary", "verified"]
        assert all(i["title"].startswith("[MOCK]") and i["is_mock"] for i in incidents)
        assert all(i["published"] for i in incidents)

        tasks = client.get("/v1/review/tasks", headers=MOD).json()
        # Two were decided by the sample script; the rest wait for Omar.
        assert len(tasks) == len(mock_seed.REPORTS) - 2
        events = client.get("/v1/events", headers=MOD, params={"limit": 100}).json()

    by_text = {(e["text"]["original"] or ""): e for e in events}
    hindi = next(e for k, e in by_text.items() if "जोशीमठ के पास अभी" in k)
    assert hindi["extra"]["possible_same_events"]                     # same landslide
    spam = next(e for k, e in by_text.items() if "Win money" in k)
    assert "possible_spam_links" in spam["review"]["reasons"]
    assert spam["review"]["priority"] == "low"
    assert all(e["is_mock"] for e in events)

    audit = asyncio.run(_audit_actors(s))
    assert mock_seed.MOCK_ACTOR.id in audit                          # clearly named in history


async def _audit_actors(settings) -> set[str]:
    engine = create_engine(settings)
    try:
        async with engine.connect() as conn:
            return set((await conn.execute(select(t.audit_log.c.actor_id))).scalars())
    finally:
        await engine.dispose()


def test_samples_without_incidents_leave_everything_for_review(mock_settings):
    loaded = run(mock_settings, lambda ctx: mock_seed.seed(ctx))
    assert loaded["incidents"] == 0
    assert count(mock_settings, t.incidents) == 0


def test_loading_twice_adds_nothing_and_remove_deletes_only_mock(mock_settings):
    s = mock_settings
    with TestClient(create_app(s)) as client:  # one real report that must survive
        real = client.post("/v1/reports", data={"report_type": "text",
                                                "text": "Real report: tree fallen on road"})
        assert real.status_code == 202
    run(s, lambda ctx: mock_seed.seed(ctx, with_incidents=True))
    again = run(s, lambda ctx: mock_seed.seed(ctx, with_incidents=True))
    assert again["reports"] == 0 and again["incidents"] == 0
    drain_worker(s)

    removed = run(s, lambda ctx: mock_seed.clear(ctx.engine, s.media_dir))
    assert removed["raw_items"] == len(mock_seed.REPORTS) and removed["incidents"] == 2
    assert removed["media_files_deleted"] == 5 and media_files(s) == []
    assert count(s, t.raw_items, is_mock=True) == 0
    assert count(s, t.work_queue, kind="process_report") == 1        # the real report's job
    assert count(s, t.raw_items, is_mock=False) == 1


def test_mock_towns_are_not_added_over_real_map_data(mock_settings):
    from cheqworld.db import repo
    from cheqworld.schemas.common import GeoPoint, SourceRef
    from cheqworld.schemas.records import Place

    osm = SourceRef(id="osm_geofabrik", name="OpenStreetMap", type="recognized_org")
    real = Place(place_key="osm:1", name="Rishikesh", names_lower=["rishikesh"], kind="town",
                 location=GeoPoint.from_latlon(30.109, 78.292), district="Dehradun", source=osm)

    async def add(ctx):
        async with ctx.engine.begin() as conn:
            await repo.upsert_places(conn, [real])
    run(mock_settings, add)
    loaded = run(mock_settings, lambda ctx: mock_seed.seed(ctx))
    assert loaded["places"] == 0 and loaded["facilities"] == 7
    assert count(mock_settings, t.places, is_mock=True) == 0


def test_load_samples_refuses_without_mock_mode(settings):
    env = {**os.environ, "DATABASE_URL": settings.database_url, "MOCK_MODE": "false"}
    proc = subprocess.run([sys.executable, "-m", "cheqworld.cli", "demo", "load-samples"],
                          cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode != 0
    assert "MOCK_MODE=false" in proc.stderr


# ------------------------------------------------------------------- start / stop / check

@pytest.mark.parametrize("command, api, worker", [
    ("/v/bin/python /v/bin/uvicorn cheqworld.main:app --port 8000", True, False),
    ("/v/bin/python -m uvicorn cheqworld.main:app --host 127.0.0.1", True, False),
    ("uv run uvicorn cheqworld.main:app", False, False),           # launcher, not the server
    ("/v/bin/python /v/bin/cheqworld worker", False, True),
    ("/v/bin/python -m cheqworld.cli worker", False, True),
    ("/v/bin/python /v/bin/cheqworld worker --drain", False, False),
    ("uv run cheqworld worker", False, False),
    ("/v/bin/python /v/bin/cheqworld demo check", False, False),
    ("vim worker.py", False, False),
])
def test_process_matching(command, api, worker):
    argv = command.split()
    assert demo.is_api_command(argv) is api
    assert demo.is_worker_command(argv) is worker


def test_start_without_docker_explains_what_to_do(settings, monkeypatch):
    monkeypatch.setattr(demo, "docker_running", lambda: False)
    with pytest.raises(demo.DemoError, match="Open it"):
        demo.start(settings)


def test_terminate_stops_a_process():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert demo._terminate([proc.pid], 10) == []
        assert proc.wait(timeout=5) is not None
    finally:
        if proc.poll() is None:
            proc.kill()


def test_check_lists_every_part_and_flags_what_is_down(settings, monkeypatch, capsys):
    s = settings.model_copy(update={"sources_enabled": "usgs_earthquakes",
                                    "osrm_url": "http://127.0.0.1:1"})
    monkeypatch.setattr(demo, "docker_running", lambda: True)
    monkeypatch.setattr(demo, "_get", lambda url, timeout=5: None)  # API + OSRM not answering
    monkeypatch.setattr(demo, "find_processes", lambda match: [])
    checks = demo.run_checks(s)
    status = {c.name: c.status for c in checks}
    assert status["Database"] == demo.OK
    assert status["API"] == demo.FAIL and status["Background worker"] == demo.FAIL
    assert status["Map routing (OSRM)"] == demo.FAIL
    assert status["Feed: Earthquakes (USGS)"] == demo.WARN               # never fetched
    assert status["Photo reading (Tesseract)"] == demo.INFO              # switched off in tests
    assert status["Sample (MOCK) data"] == demo.INFO
    names = [c.name for c in checks]
    assert names.index("API") < names.index("Work queue")               # running parts first
    demo.print_checks(checks)
    out = capsys.readouterr().out
    assert "[FAIL] API" in out and "problem(s)" in out


def test_feed_lines(settings):
    now = utcnow()
    s = settings.model_copy(update={"sources_enabled": "usgs_earthquakes,gdelt,sachet",
                                    "scheduler_enabled": True})
    rows = [
        {"id": "usgs_earthquakes", "name": "x", "state": "live_verified", "freshness": "fresh",
         "last_success_at": now - timedelta(minutes=3)},
        {"id": "gdelt", "name": "x", "state": "error", "freshness": "stale",
         "last_success_at": now - timedelta(hours=5)},
        {"id": "sachet", "name": "x", "state": "configured_unverified",
         "freshness": "stale", "last_success_at": now - timedelta(hours=3)},
        {"id": "imd", "name": "x", "state": "disabled", "freshness": "unavailable",
         "last_success_at": None},                                         # not enabled: no line
    ]
    lines = {c.name: (c.status, c.detail) for c in demo._feed_checks(s, rows)}
    assert lines == {
        "Feed: Earthquakes (USGS)": (demo.OK, "last good data 3 min ago"),
        "Feed: News (GDELT)": (demo.FAIL, "last try failed; last good data 5 h ago"),
        "Feed: Official warnings (SACHET)": (demo.WARN, "stale; last good data 3 h ago"),
    }


def test_model_checks_report_missing_files(settings, tmp_path):
    s = settings.model_copy(update={"stt_enabled": True, "stt_model_dir": tmp_path / "none",
                                    "category_model_enabled": False})
    lines = {c.name: c for c in demo.model_checks(s)}
    assert lines["Voice to text (Whisper)"].status == demo.FAIL
    assert "model.bin" in lines["Voice to text (Whisper)"].detail
    assert lines["Report type (mDeBERTa)"].status == demo.INFO


def test_demo_help_lists_the_commands():
    proc = subprocess.run([sys.executable, "-m", "cheqworld.cli", "demo", "--help"],
                          cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=60)
    for word in ("start", "check", "stop", "load-samples", "remove-samples"):
        assert word in proc.stdout


def test_docs_page_has_an_authorize_button(settings):
    """Browsers' API pages never send a plain "Authorization" parameter, so the login token
    must be a security scheme: /docs then shows "Authorize" and sends it everywhere."""
    with TestClient(create_app(settings)) as client:
        spec = client.get("/openapi.json").json()
        schemes = spec["components"]["securitySchemes"]
        assert schemes["Login token"] == {
            "type": "http", "scheme": "bearer",
            "description": schemes["Login token"]["description"]}
        assert schemes["API key (scripts)"]["in"] == "header"
        tasks = spec["paths"]["/v1/review/tasks"]["get"]
        assert {"Login token": []} in tasks["security"]
        assert not any(p["name"].lower() == "authorization" for p in tasks.get("parameters", []))
        assert "security" not in spec["paths"]["/v1/alerts"]["get"]          # public

        login = client.post("/v1/auth/login", json={"username": "x", "password": "y"})
        assert login.status_code == 401
        assert client.get("/v1/review/tasks", headers={"Authorization": "Bearer nope"}
                          ).status_code == 401
        assert client.get("/v1/review/tasks", headers=MOD).status_code == 200


def test_samples_trigger_fast_alerts_when_enabled(mock_settings, monkeypatch):
    """With fast alerts on, the samples show them: the Joshimath landslide (English report,
    then the Hindi report, notice photo, PDF and voice notes join the same alert) and the
    Uttarkashi flash flood. Everything else stays with the moderator only."""
    from conftest import AgreeingModel

    s = mock_settings.model_copy(update={"fast_alerts_enabled": True})
    monkeypatch.setattr("cheqworld.ingestion.pipeline.get_category_model",
                        lambda _s: AgreeingModel())
    run(s, lambda ctx: mock_seed.seed(ctx))
    drain_worker(s)
    with TestClient(create_app(s)) as client:
        items = [a for a in client.get("/v1/alerts").json()["alerts"]
                 if a["kind"] == "unverified_report"]
    assert sorted(a["hazard"] for a in items) == ["flood", "landslide"]
    landslide = next(a for a in items if a["hazard"] == "landslide")
    assert landslide["report_count"] >= 2 and landslide["is_mock"] is True
    assert all(a["label"].startswith("MOCK DATA - NOT A REAL ALERT. UNVERIFIED") for a in items)


def test_show_at_once_switch_line(settings):
    """Part A (19 Nov 2026): demo check says whether reports are shown at once (UNVERIFIED)."""
    from cheqworld.demo import settings_checks

    def line(s):
        return next(c for c in settings_checks(s) if c.name.startswith("Show reports at once"))
    off = line(settings)
    assert off.detail == "off (UNVERIFIED_DISPLAY_ENABLED)"
    on = line(settings.model_copy(update={"unverified_display_enabled": True}))
    assert on.detail.startswith("on - every usable report appears as UNVERIFIED")


def test_report_filter_line(settings):
    """Report filter (19 Nov 2026): demo check says whether suspicious reports are held."""
    from cheqworld.demo import settings_checks

    def line(s):
        return next(c for c in settings_checks(s) if c.name == "Report filter")
    assert line(settings).detail.startswith("on - held (not shown): abuse, threats, rumours")
    assert "flagged (shown, please check)" in line(settings).detail
    off = line(settings.model_copy(update={"screening_enabled": False}))
    assert off.detail == "off (SCREENING_ENABLED)"


def test_samples_fill_the_public_map(mock_settings):
    """Part E Task 0 (23 Nov 2026): after `demo load-samples` with "show at once" on, the public
    map has UNVERIFIED reports and a verified incident (on 20 Nov the feed was empty)."""
    s = mock_settings.model_copy(update={"unverified_display_enabled": True})
    run(s, lambda ctx: mock_seed.seed(ctx, with_incidents=True))
    drain_worker(s)
    with TestClient(create_app(s)) as client:
        kinds = [a["kind"] for a in client.get("/v1/alerts").json()["alerts"]]
    assert kinds.count("unverified_report") >= 3, kinds
    assert "moderated_incident" in kinds


def test_demo_check_lists_the_pages(settings):
    """Part E (Omar 20 Nov 2026): demo check shows where the moderator and demo pages are."""
    from cheqworld.demo import settings_checks

    line = next(c for c in settings_checks(settings) if c.name == "Pages")
    for url in ("http://127.0.0.1:8000/moderator", "http://127.0.0.1:8000/demo",
                "http://127.0.0.1:8000/monitor"):
        assert url in line.detail


def test_sample_line_with_mock_mode_off_does_not_offer_load_samples(settings, monkeypatch):
    """Step 1 (23 Nov 2026): with MOCK_MODE=false, `load-samples` is refused, so the check must
    not suggest it; it says the demo runs on real data only."""
    monkeypatch.setattr(demo, "docker_running", lambda: True)
    monkeypatch.setattr(demo, "_get", lambda url, timeout=5: None)
    monkeypatch.setattr(demo, "find_processes", lambda match: [])
    real = settings.model_copy(update={"mock_mode": False})
    line = next(c for c in demo.run_checks(real) if c.name == "Sample (MOCK) data")
    assert line.detail == "none (real data only, MOCK_MODE=false)"


def test_api_listens_on_this_mac_only_by_default(settings):
    """26 Nov 2026 (Omar): the API stays local unless Wi-Fi access is switched on."""
    assert settings.demo_wifi_access is False
    assert demo.api_bind_host(settings) == "127.0.0.1"


def test_wifi_access_opens_the_api_to_the_local_network(settings):
    """26 Nov 2026 (Omar): DEMO_WIFI_ACCESS=true lets the frontend team's laptops on the same
    Wi-Fi reach the API (plain http, demo only)."""
    s = settings.model_copy(update={"demo_wifi_access": True})
    assert demo.api_bind_host(s) == "0.0.0.0"


def test_api_command_uses_the_bind_host(settings):
    """Review 26 Nov: `demo start` really hands the Wi-Fi host to uvicorn."""
    cmd = demo.api_command(settings.model_copy(update={"demo_wifi_access": True}))
    assert cmd[cmd.index("--host") + 1] == "0.0.0.0"
    cmd = demo.api_command(settings)
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1"


def wifi_line(s):
    return next(c for c in demo.settings_checks(s) if c.name == "Wi-Fi access")


def test_demo_check_says_whether_wifi_access_is_on(settings, monkeypatch):
    monkeypatch.setattr(demo, "wifi_address", lambda: "192.168.1.49")
    monkeypatch.setattr(demo, "port_in_use", lambda host=demo.API_HOST, port=8000: True)
    on = settings.model_copy(update={"demo_wifi_access": True})
    line = wifi_line(on)
    assert line.status == demo.INFO and line.detail.startswith("ON")
    assert "http://192.168.1.49:8000" in line.detail

    monkeypatch.setattr(demo, "port_in_use", lambda host=demo.API_HOST, port=8000:
                        host == demo.API_HOST)
    line = wifi_line(settings)
    assert line.status == demo.INFO and line.detail.startswith("off")


def test_demo_check_warns_when_the_running_api_does_not_match_the_setting(settings, monkeypatch):
    """Review 26 Nov: changing DEMO_WIFI_ACCESS needs `demo stop` + `demo start`."""
    monkeypatch.setattr(demo, "wifi_address", lambda: "192.168.1.49")
    monkeypatch.setattr(demo, "port_in_use", lambda host=demo.API_HOST, port=8000:
                        host == demo.API_HOST)       # API answers on this Mac only
    line = wifi_line(settings.model_copy(update={"demo_wifi_access": True}))
    assert line.status == demo.WARN and "demo stop" in line.detail

    monkeypatch.setattr(demo, "port_in_use", lambda host=demo.API_HOST, port=8000: True)
    line = wifi_line(settings)                        # setting off, API still open on Wi-Fi
    assert line.status == demo.WARN and "demo stop" in line.detail


def test_demo_check_without_a_wifi_address(settings, monkeypatch):
    monkeypatch.setattr(demo, "wifi_address", lambda: None)
    line = wifi_line(settings.model_copy(update={"demo_wifi_access": True}))
    assert line.status == demo.WARN and "no Wi-Fi" in line.detail


def test_wifi_access_with_proxy_headers_is_flagged(settings, monkeypatch):
    """Review 26 Nov: on an open network X-Forwarded-For could be faked."""
    monkeypatch.setattr(demo, "wifi_address", lambda: "192.168.1.49")
    monkeypatch.setattr(demo, "port_in_use", lambda host=demo.API_HOST, port=8000: True)
    line = wifi_line(settings.model_copy(update={"demo_wifi_access": True,
                                                 "trust_proxy_headers": True}))
    assert line.status == demo.WARN and "TRUST_PROXY_HEADERS" in line.detail


# ------------------------------------------------- work queue line (2 Dec 2026, last 24 h only)

def test_queue_line_shows_last_24_hours_only():
    stats = {"counts": {"queued": 0, "failed": 275, "dead": 1}, "oldest_ready_age_s": None}
    c = demo.queue_check(stats, {"feed_checks": 8, "reports_and_push": 0})
    assert c.status == demo.OK and c.name == "Work queue"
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


# ------------------------------------------- Valhalla route-around (journey planner, 2 Dec 2026)

class _Answer:
    def __init__(self, code):
        self.status_code = code


def valhalla_settings(settings, tmp_path, url="http://127.0.0.1:8002", built=True):
    tools = tmp_path / "tools"
    (tools / "valhalla").mkdir(parents=True)
    if built:
        (tools / "valhalla" / "valhalla_tiles.tar").write_bytes(b"x")
    return settings.model_copy(update={"valhalla_url": url, "local_tools_dir": tools})


def test_valhalla_line_when_switched_off(settings, tmp_path):
    c = demo.valhalla_check(valhalla_settings(settings, tmp_path, url=""))
    assert c.status == demo.INFO and "VALHALLA_URL" in c.detail


def test_valhalla_line_when_data_is_missing(settings, tmp_path):
    c = demo.valhalla_check(valhalla_settings(settings, tmp_path, built=False))
    assert c.status == demo.WARN and "Local-Tools/valhalla" in c.detail


def test_valhalla_line_when_not_answering_or_ready(settings, tmp_path, monkeypatch):
    s = valhalla_settings(settings, tmp_path)
    monkeypatch.setattr(demo, "_get", lambda url, timeout=5: None)
    assert demo.valhalla_check(s).status == demo.FAIL
    seen = []
    monkeypatch.setattr(demo, "_get", lambda url, timeout=5: seen.append(url) or _Answer(200))
    c = demo.valhalla_check(s)
    assert c.status == demo.OK and seen == ["http://127.0.0.1:8002/status"]
    assert c.name == "Route-around (Valhalla)"


def test_check_lists_the_valhalla_line(settings, monkeypatch):
    monkeypatch.setattr(demo, "docker_running", lambda: True)
    monkeypatch.setattr(demo, "_get", lambda url, timeout=5: None)
    monkeypatch.setattr(demo, "find_processes", lambda match: [])
    names = [c.name for c in demo.run_checks(settings)]
    assert names.index("Map routing (OSRM)") + 1 == names.index("Route-around (Valhalla)")


def test_compose_runs_valhalla_only_on_this_mac():
    import yaml
    compose = yaml.safe_load((PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    v = compose["services"]["valhalla"]
    assert v["profiles"] == ["routing"] and v["container_name"] == "cheqworld-valhalla"
    assert all(str(p).startswith("127.0.0.1:") for p in v["ports"])
    assert "@sha256:" in v["image"]                                   # pinned like OSRM


def test_stop_also_stops_valhalla(settings, monkeypatch):
    ran = []
    monkeypatch.setattr(demo, "find_processes", lambda match: [])
    monkeypatch.setattr(demo, "docker_running", lambda: True)
    monkeypatch.setattr(demo, "_run", lambda cmd, **kw: ran.append(cmd) or
                        subprocess.CompletedProcess(cmd, 0, "", ""))
    demo.stop(settings)
    assert any("valhalla" in cmd for cmd in ran)


def test_a_valhalla_problem_never_stops_the_demo(settings, tmp_path, monkeypatch, capsys):
    """Review 2 Dec 2026: Valhalla is optional (journeys fall back to OSRM), so a missing image
    or a slow start only prints a warning; the API and worker still start."""
    s = valhalla_settings(settings, tmp_path)
    monkeypatch.setattr(demo, "container_state", lambda name: "missing")
    monkeypatch.setattr(demo, "_run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", ""))
    demo.start_valhalla(s)
    assert "could not start" in capsys.readouterr().out
    monkeypatch.setattr(demo, "_run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", ""))
    monkeypatch.setattr(demo, "_wait", lambda *a, **k: False)
    demo.start_valhalla(s)
    assert "did not answer" in capsys.readouterr().out


def test_demo_port_can_be_moved_when_8000_is_taken():
    """12 Dec 2026: another program held port 8000; DEMO_API_PORT moves the demo (default 8000)."""
    import importlib
    import os
    import subprocess
    import sys
    code = "import cheqworld.demo as d; print(d.API_PORT, d.API_URL)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         env={**os.environ, "DEMO_API_PORT": "8010"}, check=True).stdout.split()
    assert out == ["8010", "http://127.0.0.1:8010"]
    import cheqworld.demo as d
    importlib.reload(d)
    assert d.API_PORT == int(os.environ.get("DEMO_API_PORT") or 8000)
