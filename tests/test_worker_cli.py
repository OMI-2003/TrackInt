"""The `cheqworld worker` command, run as a real separate process against the test database."""

import json
import os
import signal
import subprocess
import sys
import time

from apiutil import event_id_for
from fastapi.testclient import TestClient

from cheqworld.config import PROJECT_ROOT
from cheqworld.main import create_app

TEXT = {"report_type": "text", "text": "Landslide near Joshimath, road blocked right now",
        "lat": "30.555", "lon": "79.565", "timing_hint": "LIVE"}


def worker_command(settings, *args: str, **popen) -> subprocess.Popen:
    env = {**os.environ, "DATABASE_URL": settings.database_url,
           "MEDIA_STORE_DIR": str(settings.media_dir), "WORKER_POLL_SECONDS": "0.2",
           "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.Popen([sys.executable, "-m", "cheqworld.cli", "worker", *args],
                            cwd=PROJECT_ROOT, env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **popen)


def submit(settings, n: int) -> list[str]:
    with TestClient(create_app(settings)) as client:
        return [client.post("/v1/reports", data={**TEXT, "text": f"{TEXT['text']} #{i}"})
                .json()["report_id"] for i in range(n)]


def test_worker_drain_processes_waiting_reports_and_exits(settings):
    report_ids = submit(settings, 2)
    proc = worker_command(settings, "--drain")
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 0, err
    assert json.loads(out) == {"processed": 2, "succeeded": 2}
    assert all(event_id_for(settings, r) for r in report_ids)

    again = worker_command(settings, "--drain")  # nothing left: exits cleanly with 0 processed
    out, err = again.communicate(timeout=60)
    assert again.returncode == 0 and json.loads(out) == {"processed": 0}, err


def test_worker_runs_until_stopped(settings):
    proc = worker_command(settings)
    try:
        [report_id] = submit(settings, 1)
        deadline = time.monotonic() + 30
        while event_id_for(settings, report_id) is None:  # the running worker picks it up
            assert time.monotonic() < deadline, "worker did not process the report"
            assert proc.poll() is None, proc.stderr.read()
            time.sleep(0.2)
        proc.send_signal(signal.SIGTERM)  # what `docker stop` / Ctrl+C sends
        _, err = proc.communicate(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, err
    assert "started" in err and "stopped" in err
    assert "source polling off" in err  # never polls providers during tests, whatever .env says
