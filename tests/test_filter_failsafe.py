"""Filter fixes Task 2 (approved by Omar 20 Nov 2026): when the report filter itself fails, the
report is HELD (`held_filter_error`) and still reaches the moderator - never lost, never public.
A broken config/screening.yaml is named clearly (start-up log, `demo check`)."""

import shutil

import pytest
import yaml
from test_fast_alert_gate import alerts, report, task_of

from cheqworld.config import PROJECT_ROOT
from cheqworld.config_files import ScreeningConfigError, load_screening
from cheqworld.screening.service import check_config


@pytest.fixture
def ug(fa):
    return fa.model_copy(update={"unverified_display_enabled": True})


@pytest.fixture
def broken_dir(tmp_path):
    cfg = tmp_path / "config"
    shutil.copytree(PROJECT_ROOT / "config", cfg)
    data = yaml.safe_load((cfg / "screening.yaml").read_text(encoding="utf-8"))
    del data["lists"]["abuse"]
    (cfg / "screening.yaml").write_text(yaml.safe_dump(data, allow_unicode=True),
                                        encoding="utf-8")
    load_screening.cache_clear()
    yield cfg
    load_screening.cache_clear()


def test_filter_error_holds_report(ug, monkeypatch):
    async def broken(*a, **kw):
        raise RuntimeError("filter broke")
    monkeypatch.setattr("cheqworld.ingestion.pipeline.screen_report", broken)
    rid = report(ug, "Landslide near the village, road blocked")
    task = task_of(ug, rid)
    assert "held_filter_error" in task["reasons"]
    assert alerts(ug) == []


def test_broken_config_holds_report(ug, broken_dir):
    s = ug.model_copy(update={"config_dir": broken_dir})
    rid = report(s, "Landslide near the village, road blocked")
    assert "held_filter_error" in task_of(s, rid)["reasons"]
    assert alerts(s) == []


def test_load_screening_names_missing_key(broken_dir):
    with pytest.raises(ScreeningConfigError, match="abuse"):
        load_screening(broken_dir)


def test_check_config(broken_dir):
    assert check_config(PROJECT_ROOT / "config") is None
    assert "abuse" in check_config(broken_dir)


def test_demo_check_reports_broken_filter_config(settings, broken_dir):
    from cheqworld.demo import FAIL, settings_checks

    line = next(c for c in settings_checks(settings.model_copy(update={"config_dir": broken_dir}))
                if c.name == "Report filter")
    assert line.status == FAIL and "abuse" in line.detail
