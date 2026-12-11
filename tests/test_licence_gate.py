"""Licence gate (11 Dec 2026, idea from TraQint's adapter contract): every implemented live
source names its licence; gated / non-commercial sources are never fetched unless their id is
in SOURCES_TERMS_ACCEPTED. Public display still needs SOURCES_USE_PERMITTED (unchanged)."""

from cheqworld.config import Settings
from cheqworld.config_files import LICENCES, load_sources
from cheqworld.connectors.registry import CONNECTORS
from cheqworld.core.enums import ConnectorState, Freshness
from cheqworld.core.timeutil import utcnow
from cheqworld.jobs.scheduler import RUNNABLE
from cheqworld.sources.service import LIVE_ACCESS, connector_state, freshness


def test_every_connector_names_a_known_licence(registry):
    for sid in CONNECTORS:
        assert registry[sid].access in LIVE_ACCESS, sid
        assert registry[sid].licence in LICENCES, sid
        assert registry[sid].licence_checked, sid   # date the terms were read
    for new in ("emsc_earthquakes", "gdacs", "open_meteo_forecast", "open_meteo_flood"):
        assert new in CONNECTORS


def test_gated_source_waits_for_terms(registry, tmp_path):
    cfg = registry["open_meteo_forecast"]
    assert cfg.licence == "non_commercial"
    off = Settings(sources_enabled="open_meteo_forecast", sources_terms_accepted="")
    on = Settings(sources_enabled="open_meteo_forecast",
                  sources_terms_accepted="open_meteo_forecast")
    assert connector_state(cfg, off, {}) == ConnectorState.TERMS_NOT_ACCEPTED
    assert ConnectorState.TERMS_NOT_ACCEPTED not in RUNNABLE
    assert freshness(cfg, ConnectorState.TERMS_NOT_ACCEPTED, None, utcnow()) == \
        Freshness.UNAVAILABLE
    assert connector_state(cfg, on, {}) == ConnectorState.CONFIGURED_UNVERIFIED


def test_disabled_comes_before_terms(registry):
    cfg = registry["open_meteo_forecast"]
    assert connector_state(cfg, Settings(sources_enabled=""), {}) == ConnectorState.DISABLED


def test_open_sources_need_no_acceptance(registry):
    s = Settings(sources_enabled="usgs_earthquakes,emsc_earthquakes", sources_terms_accepted="")
    for sid in ("usgs_earthquakes", "emsc_earthquakes"):
        assert registry[sid].licence in {"open", "attribution"}
        assert connector_state(registry[sid], s, {}) == ConnectorState.CONFIGURED_UNVERIFIED


def test_licence_loaded_from_yaml(tmp_path):
    (tmp_path / "sources.yaml").write_text(
        "version: 1\nsources:\n  - id: x\n    name: X\n    source_type: publisher\n"
        "    access: public_open_data\n    implemented: true\n    licence: gated\n"
        "    licence_checked: 2026-12-11\n", encoding="utf-8")
    cfg = load_sources(tmp_path)["x"]
    assert cfg.licence == "gated" and str(cfg.licence_checked) == "2026-12-11"
