"""Local demo on Omar's Mac:  cheqworld demo start | check | stop  (docs/DEMO.md).

`start`  switches on the database and map routing (Docker), then the API and the background
         worker, and waits until each one really answers.
`check`  prints one line per part with OK / WARNING / PROBLEM. It reads only local things (Docker,
         the database, the API, the routing service, model files); it never calls an outside
         provider, so it is safe to run at any time.
`stop`   stops the API and the worker (the job in progress finishes first), then the Docker
         services unless --keep-database is given.

Local only: the API listens on 127.0.0.1, so no other computer can reach it. Nothing here changes
`.env` or the database contents; migrations are never run automatically.
"""

import asyncio
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from cheqworld.config import PROJECT_ROOT, Settings

# DEMO_API_PORT (12 Dec 2026): another program may hold 8000; set it in the shell for start,
# check and stop alike, e.g. `DEMO_API_PORT=8010 uv run cheqworld demo start`.
API_HOST, API_PORT = "127.0.0.1", int(os.environ.get("DEMO_API_PORT") or 8000)
API_URL = f"http://{API_HOST}:{API_PORT}"

POSTGRES, OSRM = "cheqworld-postgres", "cheqworld-osrm"
VALHALLA = "cheqworld-valhalla"
# Dehradun -> Rishikesh: a short route that must exist in the Uttarakhand routing data.
OSRM_PROBE = "/route/v1/driving/78.0322,30.3165;78.2676,30.0869?overview=false"

FEED_NAMES = {"sachet": "Official warnings (SACHET)", "nasa_firms": "Satellite fires (NASA)",
              "usgs_earthquakes": "Earthquakes (USGS)", "gdelt": "News (GDELT)",
              "emsc_earthquakes": "Earthquakes (EMSC)", "gdacs": "Disaster alerts (GDACS)",
              "open_meteo_forecast": "Weather forecast (Open-Meteo)",
              "open_meteo_flood": "River forecast (GloFAS)",
              "imd_district_warning": "Official warnings (IMD districts)"}

OK, WARN, FAIL, INFO = "ok", "warning", "problem", "info"
MARK = {OK: "[ OK ]", WARN: "[WARN]", FAIL: "[FAIL]", INFO: "[INFO]"}


@dataclass
class Check:
    status: str
    name: str
    detail: str


class DemoError(RuntimeError):
    """A clear, one-line reason why the demo could not start or stop."""


# ----------------------------------------------------------------------------- small helpers

def run_dir(settings: Settings) -> Path:
    """Logs of the API and worker started by `demo start` (outside Git)."""
    return settings.local_tools_dir / "demo-run"


def _run(cmd: list[str], timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=timeout)


def docker_running() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return _run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=20) \
            .returncode == 0
    except subprocess.TimeoutExpired:
        return False


def container_state(name: str) -> str:
    """'healthy', 'running', 'exited', ... or 'missing'."""
    res = _run(["docker", "inspect", "-f",
                "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}",
                name], timeout=20)
    return res.stdout.strip() if res.returncode == 0 else "missing"


def osrm_data_present(settings: Settings) -> bool:
    """OSRM's road data, region.osrm* (since 16 Dec 2026: Uttarakhand + Delhi / Chandigarh /
    western UP, built from north-region.osm.pbf; docs/PROVIDERS.md)."""
    return any((settings.local_tools_dir / "osrm").glob("region.osrm*"))


def valhalla_data_present(settings: Settings) -> bool:
    """Valhalla's road data, built once from the region map file (docs/PROVIDERS.md)."""
    folder = settings.local_tools_dir / "valhalla"
    return (folder / "valhalla_tiles.tar").exists() or (folder / "valhalla_tiles").is_dir()


def start_valhalla(settings: Settings) -> None:
    """Start the route-around engine if configured. Optional (journeys fall back to OSRM), so a
    problem here only prints a warning and the demo carries on (review 2 Dec 2026)."""
    if not settings.valhalla_url:
        return
    if not valhalla_data_present(settings):
        _say("    route-around (Valhalla): skipped, road data missing in Local-Tools/valhalla")
        return
    if container_state(VALHALLA) != "running" and _run(
            ["docker", "compose", "--profile", "routing", "up", "-d", "valhalla"]).returncode != 0:
        _say("    route-around (Valhalla): could not start the container; journeys use OSRM")
        return
    probe = settings.valhalla_url.rstrip("/") + "/status"
    if not _wait(lambda: (r := _get(probe)) is not None and r.status_code == 200, 120, 2):
        _say("    route-around (Valhalla): did not answer within 120 s; journeys use OSRM")
        return
    _say("    route-around (Valhalla): ready")


def valhalla_check(settings: Settings) -> Check:
    """Journey planner (2 Dec 2026): Valhalla lets suggested routes go around hazards. Without
    it journeys still work through OSRM, but only list the hazards on the way."""
    name = "Route-around (Valhalla)"
    if not settings.valhalla_url:
        return Check(INFO, name, "switched off (VALHALLA_URL empty): journeys use OSRM and only "
                                 "show hazards on the way")
    if not valhalla_data_present(settings):
        return Check(WARN, name, "road data missing in Local-Tools/valhalla (docs/PROVIDERS.md); "
                                 "journeys use OSRM")
    r = _get(settings.valhalla_url.rstrip("/") + "/status")
    if r is not None and r.status_code == 200:
        return Check(OK, name, "answers: suggested routes can go around reported road blocks")
    return Check(FAIL, name, "no answer: `cheqworld demo start` (journeys fall back to OSRM)")


def port_in_use(host: str = API_HOST, port: int = API_PORT) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex((host, port)) == 0


def _launcher(argv: list[str]) -> bool:
    """`uv run ...` only starts the real process; count and stop that one, not uv."""
    return bool(argv) and Path(argv[0]).name == "uv"


def is_api_command(argv: list[str]) -> bool:
    if _launcher(argv):
        return False
    return "cheqworld.main:app" in argv and any(Path(a).name == "uvicorn" for a in argv)


def is_worker_command(argv: list[str]) -> bool:
    """`cheqworld worker` or `python -m cheqworld.cli worker` (not `--drain`, which ends alone)."""
    if _launcher(argv) or "--drain" in argv or "worker" not in argv:
        return False
    before = argv[:argv.index("worker")]
    return any(Path(a).name == "cheqworld" or a == "cheqworld.cli" for a in before)


def find_processes(match: Callable[[list[str]], bool]) -> list[int]:
    """This user's processes whose command line matches (e.g. the API or the worker)."""
    res = _run(["ps", "-x", "-o", "pid=,command="], timeout=20)
    found = []
    for line in res.stdout.splitlines():
        pid, _, command = line.strip().partition(" ")
        if pid.isdigit() and int(pid) != os.getpid() and match(command.split()):
            found.append(int(pid))
    return found


def _get(url: str, timeout: float = 5) -> httpx.Response | None:
    try:
        return httpx.get(url, timeout=timeout)
    except httpx.HTTPError:
        return None


def _wait(predicate: Callable[[], bool], seconds: float, step: float = 1.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return predicate()


def _say(msg: str) -> None:
    print(msg, flush=True)


# ------------------------------------------------------------------------------------- start

def _prepare_log(log_path: Path, max_bytes: int = 5_000_000) -> None:
    """Keep a log under `max_bytes`: a bigger one is moved to `<name>.1` (replacing an older
    one) before a fresh start (23 Nov 2026: one night with the database off wrote 12 MB)."""
    if log_path.exists() and log_path.stat().st_size > max_bytes:
        log_path.replace(log_path.with_name(log_path.name + ".1"))


def _spawn(cmd: list[str], log_path: Path) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    _prepare_log(log_path)
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"\n===== started {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
        log.flush()
        proc = subprocess.Popen(cmd, cwd=PROJECT_ROOT, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)
    return proc.pid


def _database_revision(settings: Settings) -> tuple[str | None, str | None]:
    from cheqworld.db import create_engine, database_status
    from cheqworld.main import migration_head

    async def go():
        engine = create_engine(settings)
        try:
            return (await database_status(engine))["revision"]
        finally:
            await engine.dispose()

    return asyncio.run(go()), migration_head()


def start(settings: Settings) -> None:
    if not docker_running():
        raise DemoError("Docker Desktop is not running. Open it, wait for the whale icon to stop "
                        "moving, then run `cheqworld demo start` again.")

    _say("1/5 Database (PostgreSQL) ...")
    if container_state(POSTGRES) != "healthy":
        if _run(["docker", "compose", "up", "-d", "postgres"]).returncode != 0:
            raise DemoError("Could not start the database container (docker compose up -d "
                            "postgres). Is Docker Desktop fully started?")
        if not _wait(lambda: container_state(POSTGRES) == "healthy", 90, 2):
            raise DemoError("The database did not become ready within 90 seconds.")
    current, head = _database_revision(settings)
    if current != head:
        raise DemoError(f"The database is at migration {current}, the code expects {head}. Make "
                        "a backup, then run `cheqworld migrate` (never done automatically).")
    _say(f"    ready (migration {current})")

    _say("2/5 Map routing (OSRM) ...")
    if not settings.osrm_url:
        _say("    skipped: OSRM_URL is not set in .env (routes will say 'not configured')")
    elif not osrm_data_present(settings):
        _say("    skipped: routing data missing in Local-Tools/osrm (docs/PROVIDERS.md)")
    else:
        if container_state(OSRM) != "running":
            if _run(["docker", "compose", "--profile", "routing", "up", "-d", "osrm"]) \
                    .returncode != 0:
                raise DemoError("Could not start the routing container (osrm).")
        probe = settings.osrm_url.rstrip("/") + OSRM_PROBE
        if not _wait(lambda: (r := _get(probe)) is not None and r.status_code == 200, 60, 2):
            raise DemoError("Map routing did not answer within 60 seconds.")
        _say("    ready")
    start_valhalla(settings)

    logs = run_dir(settings)
    _say("3/5 API ...")
    if find_processes(is_api_command) or port_in_use():
        r = _get(f"{API_URL}/health")
        if r is None or r.status_code != 200 or "pipeline_version" not in r.text:
            raise DemoError(f"Port {API_PORT} is used by another program. Close it, then try "
                            "again.")
        _say("    already running")
    else:
        _spawn(api_command(settings), logs / "api.log")
        if not _wait(lambda: (r := _get(f"{API_URL}/health/ready")) is not None
                     and r.status_code == 200, 60):
            raise DemoError(f"The API did not become ready within 60 seconds. See "
                            f"{logs / 'api.log'}")
        _say("    ready")

    _say("4/5 Background worker ...")
    if find_processes(is_worker_command):
        _say("    already running")
    else:
        pid = _spawn([sys.executable, "-m", "cheqworld.cli", "worker"], logs / "worker.log")
        time.sleep(3)
        if pid not in find_processes(is_worker_command):
            raise DemoError(f"The worker stopped right after starting. See "
                            f"{logs / 'worker.log'}")
        _say("    running")

    _say("5/5 Health check ...")
    checks = run_checks(settings)
    print_checks(checks)
    _say(f"\nOpen {API_URL}/docs in the browser. Logs: {logs}")


# -------------------------------------------------------------------------------------- stop

def _terminate(pids: list[int], seconds: float) -> list[int]:
    """SIGTERM (the worker finishes its current job), then SIGKILL whatever is still alive."""
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    def alive() -> list[int]:
        out = []
        for pid in pids:
            try:
                os.waitpid(pid, os.WNOHANG)  # collect it if it is our own child that ended
            except ChildProcessError:
                pass
            try:
                os.kill(pid, 0)
                out.append(pid)
            except ProcessLookupError:
                pass
        return out

    _wait(lambda: not alive(), seconds, 0.5)
    for pid in (left := alive()):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    return left


def stop(settings: Settings, keep_database: bool = False) -> None:
    for name, match, wait_s in (("Background worker", is_worker_command, 60),
                                ("API", is_api_command, 20)):
        pids = find_processes(match)
        if not pids:
            _say(f"{name}: was not running")
            continue
        forced = _terminate(pids, wait_s)
        _say(f"{name}: stopped" + (" (had to be forced)" if forced else ""))
    if keep_database:
        _say("Database and map routing: left running (--keep-database)")
        return
    if not docker_running():
        _say("Docker is not running: nothing more to stop")
        return
    res = _run(["docker", "compose", "--profile", "routing", "stop", "osrm", "valhalla",
                "postgres"])
    _say("Database and map routing: stopped" if res.returncode == 0
         else "Database and map routing: could not be stopped (see `docker compose ps`)")


# ------------------------------------------------------------------------------------- check

def queue_check(stats: dict, recent: dict[str, int]) -> Check:
    """The work queue line: jobs waiting, and failures of the last 24 h only (2 Dec 2026: the
    all-time total looked alarming while everything worked). A failed report / push job is a
    warning; a failed feed check is normal (outside server or no internet, tried again)."""
    age = stats["oldest_ready_age_s"]
    waiting = stats["counts"].get("queued", 0)
    if age is not None and age > 300:
        return Check(FAIL, "Work queue", f"{waiting} job(s) waiting, oldest "
                                         f"{round(age / 60)} min: is the worker running?")
    detail = (f"{waiting} job(s) waiting · last 24 h: {recent['feed_checks']} feed check(s) "
              "failed (outside server or no internet, tried again at the next interval), "
              f"{recent['reports_and_push']} report/push job(s) failed")
    if recent["reports_and_push"]:
        return Check(WARN, "Work queue", detail + " - see the worker log")
    return Check(OK, "Work queue", detail)


async def _database_checks(settings: Settings) -> list[Check]:
    from sqlalchemy import func, select

    from cheqworld.config_files import load_sources
    from cheqworld.db import create_engine, database_status
    from cheqworld.db import tables as t
    from cheqworld.jobs.queue import queue_stats, recent_failures
    from cheqworld.main import migration_head
    from cheqworld.sources.service import source_statuses

    engine = create_engine(settings)
    try:
        try:
            status = await database_status(engine)
        except Exception as exc:  # noqa: BLE001 - reported as a line, not a crash
            return [Check(FAIL, "Database", f"not reachable ({exc.__class__.__name__}). "
                                            "Is Docker on? Try `cheqworld demo start`.")]
        head = migration_head()
        out = [Check(OK, "Database", f"PostGIS {status['postgis']}, migration "
                                     f"{status['revision']}") if status["revision"] == head
               else Check(FAIL, "Database", f"migration {status['revision']}, code expects "
                                            f"{head}: back up, then `cheqworld migrate`")]
        async with engine.connect() as conn:
            q = await queue_stats(conn)
            recent = await recent_failures(conn)
            sources = await source_statuses(conn, settings, load_sources(settings.config_dir))
            mock = {}
            for table in (t.raw_items, t.incidents):
                mock[table.name] = (await conn.execute(select(func.count()).select_from(table)
                                    .where(table.c.is_mock.is_(True)))).scalar_one()
        out.append(queue_check(q, recent))
        out.extend(_feed_checks(settings, sources))
        out.append(await _push_check(settings, engine))
        out.append(Check(INFO, "Sample (MOCK) data",
                         f"{mock['raw_items']} reports, {mock['incidents']} incidents"
                         if mock["raw_items"] else
                         "none loaded (`cheqworld demo load-samples`)" if settings.mock_mode else
                         "none (real data only, MOCK_MODE=false)"))
        return out
    finally:
        await engine.dispose()


async def _push_check(settings: Settings, engine) -> Check:
    """Push (Firebase): off, working (with the number of signed-up devices) or misconfigured.
    Only says whether the key file exists; never reads or prints it."""
    from sqlalchemy import func, select

    from cheqworld.db import tables as t

    name = "Push (Firebase)"
    if not settings.fcm_enabled:
        return Check(INFO, name, "switched off (FCM_ENABLED)")
    if not settings.firebase_project_id:
        return Check(FAIL, name, "FCM_ENABLED is on but FIREBASE_PROJECT_ID is empty")
    if not settings.firebase_credentials_path.is_file():
        return Check(FAIL, name, "FCM_ENABLED is on but the key file is missing in "
                                 "Local-Tools/secrets (docs/SETUP.md)")
    from cheqworld.notifications.push import google_library_ready

    if not google_library_ready():
        return Check(FAIL, name, "library google-auth missing: run `uv sync` "
                                 "(it is in pyproject.toml)")
    if settings.push_strategy != "per_device":
        return Check(FAIL, name, f"PUSH_STRATEGY={settings.push_strategy} is not built yet "
                                 "(approach B); use per_device")
    ps = t.push_subscriptions
    async with engine.connect() as conn:
        devices = (await conn.execute(select(func.count()).select_from(ps).where(
            ps.c.disabled_at.is_(None)))).scalar_one()
    return Check(OK, name, f"on, project {settings.firebase_project_id}, {devices} device(s) "
                           "signed up")


def _ago(delta) -> str:
    minutes = round(delta.total_seconds() / 60)
    return f"{minutes} min ago" if minutes < 120 else f"{minutes / 60:.0f} h ago"


def _feed_checks(settings: Settings, sources: list[dict]) -> list[Check]:
    from cheqworld.core.timeutil import utcnow

    out = []
    for s in sources:
        if s["id"] not in settings.enabled_source_ids:
            continue
        last = s["last_success_at"]
        ago = _ago(utcnow() - last) if last else "never"
        name = f"Feed: {FEED_NAMES.get(s['id'], s['name'])}"
        state, fresh = str(s["state"]), str(s["freshness"])
        if state == "error":
            out.append(Check(FAIL, name,
                             f"last try failed; last good data {ago}"))
        elif fresh == "fresh":
            out.append(Check(OK, name, f"last good data {ago}"))
        else:
            out.append(Check(WARN, name, f"{fresh}; last good data {ago}"))
    if not settings.scheduler_enabled:
        out.append(Check(WARN, "Feeds", "SCHEDULER_ENABLED is false: feeds are not polled"))
    return out


def _tesseract_check(settings: Settings) -> Check:
    if not settings.ocr_enabled:
        return Check(INFO, "Photo reading (Tesseract)", "switched off (OCR_ENABLED)")
    exe = shutil.which(settings.tesseract_cmd)
    if exe is None:
        return Check(FAIL, "Photo reading (Tesseract)", "tesseract program not found")
    res = subprocess.run([exe, "--tessdata-dir", str(settings.tessdata_path), "--list-langs"],
                         capture_output=True, text=True, timeout=20)
    langs = set(res.stdout.split())
    missing = set(settings.ocr_languages.split("+")) - langs
    if missing:
        return Check(FAIL, "Photo reading (Tesseract)",
                     f"language data missing: {', '.join(sorted(missing))}")
    return Check(OK, "Photo reading (Tesseract)", f"on, languages {settings.ocr_languages}")


def _model_files_check(name: str, enabled: bool, switch: str, folder: Path,
                       required: tuple[str, ...]) -> Check:
    if not enabled:
        return Check(INFO, name, f"switched off ({switch})")
    missing = [f for f in required if not (folder / f).is_file()]
    if missing:
        return Check(FAIL, name, f"model files missing in {folder}: {', '.join(missing)}")
    return Check(OK, name, "on, model files present")


def model_checks(settings: Settings) -> list[Check]:
    return [
        _tesseract_check(settings),
        _model_files_check("Report type (mDeBERTa)", settings.category_model_enabled,
                           "CATEGORY_MODEL_ENABLED", settings.category_model_path,
                           ("config.json", "model.safetensors")),
        _model_files_check("Voice to text (Whisper)", settings.stt_enabled, "STT_ENABLED",
                           settings.stt_model_path, ("config.json", "model.bin")),
        _model_files_check("Picture understanding (SigLIP 2)", settings.picture_model_enabled,
                           "PICTURE_MODEL_ENABLED", settings.picture_model_path,
                           ("config.json", "model.safetensors")),
    ]


def _filter_check(settings: Settings) -> Check:
    """Report filter (approved 19 Nov 2026; config/screening.yaml). A broken word-list file is a
    problem: every community report would be held as 'held_filter_error' (20 Nov 2026)."""
    from cheqworld.screening.service import check_config

    if not settings.screening_enabled:
        return Check(INFO, "Report filter", "off (SCREENING_ENABLED)")
    if problem := check_config(settings.config_dir):
        return Check(FAIL, "Report filter",
                     f"config/screening.yaml is broken - every report is held: {problem}")
    return Check(INFO, "Report filter",
                 "on - held (not shown): abuse, threats, rumours, community blame, nonsense, no "
                 "hazard, copy campaigns; flagged (shown, please check): community or party "
                 "words, chain messages, doubtful AI scores")


def api_bind_host(settings: Settings) -> str:
    """Where the API listens: this Mac only, or every network (Wi-Fi) when DEMO_WIFI_ACCESS."""
    return "0.0.0.0" if settings.demo_wifi_access else API_HOST


def api_command(settings: Settings) -> list[str]:
    return [sys.executable, "-m", "uvicorn", "cheqworld.main:app",
            "--host", api_bind_host(settings), "--port", str(API_PORT)]


def wifi_address() -> str | None:
    """This Mac's address on the local network (None when offline)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))   # documentation address: no packet is sent
            return s.getsockname()[0]
    except OSError:
        return None


RESTART = "run `cheqworld demo stop` then `cheqworld demo start`"


def wifi_check(settings: Settings) -> Check:
    address = wifi_address()
    open_on_wifi = address is not None and port_in_use(address)
    if not settings.demo_wifi_access:
        if open_on_wifi:
            return Check(WARN, "Wi-Fi access", f"off in .env, but the running API is still open "
                         f"on Wi-Fi: {RESTART}")
        return Check(INFO, "Wi-Fi access", "off - only this Mac can reach the API")
    if address is None:
        return Check(WARN, "Wi-Fi access", "ON in .env, but this Mac has no Wi-Fi address "
                     "(not connected?)")
    if not open_on_wifi:
        return Check(WARN, "Wi-Fi access", f"ON in .env, but the API does not answer at "
                     f"http://{address}:{API_PORT}: {RESTART}")
    if settings.trust_proxy_headers:
        return Check(WARN, "Wi-Fi access", "ON with TRUST_PROXY_HEADERS=true: anyone on the Wi-Fi "
                     "could fake their address; set TRUST_PROXY_HEADERS=false")
    return Check(INFO, "Wi-Fi access",
                 f"ON - computers on the same Wi-Fi can use http://{address}:{API_PORT} "
                 "(plain http; log in as admin only on this Mac; switch DEMO_WIFI_ACCESS off "
                 "after the demo, then restart)")


def settings_checks(settings: Settings) -> list[Check]:
    permitted = ", ".join(sorted(settings.permitted_source_ids)) or "none"
    out = [
        # Part E (Omar 20 Nov 2026): the built-in pages.
        Check(INFO, "Pages", f"moderator http://{API_HOST}:{API_PORT}/moderator · demo "
              f"http://{API_HOST}:{API_PORT}/demo · health http://{API_HOST}:{API_PORT}/monitor"),
        wifi_check(settings),
        Check(INFO, "Sample data shown", "yes (MOCK_MODE=true)" if settings.mock_mode
              else "no (MOCK_MODE=false)"),
        Check(INFO, "Outside sources shown to the public", permitted
              + " (SOURCES_USE_PERMITTED)"),
        Check(INFO, "Browser apps allowed (CORS)", settings.cors_origins or "none"),
        # Part A (approved 19 Nov 2026, spec change): show-at-once switch.
        Check(INFO, "Show reports at once",
              "on - every usable report appears as UNVERIFIED until a moderator decides"
              if settings.unverified_display_enabled
              else "off (UNVERIFIED_DISPLAY_ENABLED)"),
        _filter_check(settings),
    ]
    free_gb = shutil.disk_usage(settings.local_tools_dir if settings.local_tools_dir.exists()
                                else PROJECT_ROOT).free / 1024**3
    out.append(Check(OK if free_gb >= settings.min_free_disk_gb else FAIL, "Free disk space",
                     f"{free_gb:.0f} GB (uploads stop below {settings.min_free_disk_gb:g} GB)"))
    return out


def run_checks(settings: Settings) -> list[Check]:
    checks: list[Check] = []
    docker = docker_running()
    checks.append(Check(OK, "Docker Desktop", "running") if docker
                  else Check(FAIL, "Docker Desktop", "not running: open Docker Desktop"))
    database, *rest = asyncio.run(_database_checks(settings))
    checks.append(database)

    if not settings.osrm_url:
        checks.append(Check(INFO, "Map routing (OSRM)", "not configured (OSRM_URL empty)"))
    else:
        r = _get(settings.osrm_url.rstrip("/") + OSRM_PROBE)
        checks.append(Check(OK, "Map routing (OSRM)", "answers (Dehradun -> Rishikesh)")
                      if r is not None and r.status_code == 200
                      else Check(FAIL, "Map routing (OSRM)", "no answer: `cheqworld demo start`"))
    checks.append(valhalla_check(settings))

    r = _get(f"{API_URL}/health/ready")
    if r is not None and r.status_code == 200:
        checks.append(Check(OK, "API", f"ready at {API_URL}/docs"))
    else:
        checks.append(Check(FAIL, "API", "not answering: `cheqworld demo start`"))
    workers = find_processes(is_worker_command)
    checks.append(Check(OK, "Background worker", f"running ({len(workers)})") if workers
                  else Check(FAIL, "Background worker", "not running: `cheqworld demo start`"))

    checks.extend(rest)
    checks.extend(model_checks(settings))
    checks.extend(settings_checks(settings))
    return checks


def print_checks(checks: list[Check]) -> None:
    width = max(len(c.name) for c in checks)
    for c in checks:
        print(f"{MARK[c.status]} {c.name.ljust(width)}  {c.detail}")
    problems = sum(c.status == FAIL for c in checks)
    warnings = sum(c.status == WARN for c in checks)
    if problems:
        print(f"\n{problems} problem(s): fix the [FAIL] lines first (docs/DEMO.md, 'If something "
              "is wrong').")
    else:
        print("\nAll parts working" + (f" ({warnings} warning(s) - usually a slow or late outside "
                                        "feed; the demo still works)." if warnings else "."))
