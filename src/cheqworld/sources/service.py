"""Source status and freshness. Stale/unavailable sources are always reported explicitly."""

from datetime import datetime, timedelta
from typing import Any

from cheqworld.config import Settings
from cheqworld.config_files import NEEDS_ACCEPTANCE, SourceConfig
from cheqworld.core.enums import ConnectorState, Freshness
from cheqworld.core.timeutil import utcnow
from cheqworld.db import Conn, repo

LIVE_ACCESS = {"public_terms_unconfirmed", "public_open_data", "free_key_required",
               "access_request_required"}


def config_problems(source_id: str, settings: Settings) -> list[str]:
    """Missing configuration for implemented live connectors (secrets are never echoed)."""
    problems = []
    if source_id == "sachet" and not settings.sachet_feed_url:
        problems.append("SACHET_FEED_URL is not set")
    if source_id == "nasa_firms" and not settings.firms_map_key:
        problems.append("FIRMS_MAP_KEY is not set")
    if source_id == "osrm" and not settings.osrm_url:
        problems.append("OSRM_URL is not set")
    return problems


def connector_state(cfg: SourceConfig, settings: Settings, runtime: dict | None) -> ConnectorState:
    runtime = runtime or {}
    if not cfg.implemented:
        return ConnectorState.NOT_IMPLEMENTED
    if cfg.access == "self_hosted_software":  # e.g. OSRM: usable once its URL is configured
        if config_problems(cfg.id, settings):
            return ConnectorState.DISABLED
        return ConnectorState.LIVE_VERIFIED if runtime.get("verified_at") \
            else ConnectorState.CONFIGURED_UNVERIFIED
    if cfg.access == "dataset_download":  # e.g. OSM: usable once a dataset has been imported
        return ConnectorState.CONFIGURED_UNVERIFIED if runtime.get("last_import_at") \
            else ConnectorState.DISABLED
    if cfg.access not in LIVE_ACCESS:
        return ConnectorState.NOT_IMPLEMENTED
    if cfg.id not in settings.enabled_source_ids:
        return ConnectorState.DISABLED
    if cfg.licence in NEEDS_ACCEPTANCE and cfg.id not in settings.terms_accepted_source_ids:
        return ConnectorState.TERMS_NOT_ACCEPTED
    if config_problems(cfg.id, settings):
        return ConnectorState.MISCONFIGURED
    if runtime.get("last_error_at") and (
        not runtime.get("last_success_at") or runtime["last_error_at"] > runtime["last_success_at"]
    ):
        return ConnectorState.ERROR
    if runtime.get("verified_at"):
        return ConnectorState.LIVE_VERIFIED
    return ConnectorState.CONFIGURED_UNVERIFIED


def freshness(cfg: SourceConfig, state: ConnectorState, last_success: datetime | None,
              now: datetime) -> Freshness:
    if cfg.access not in LIVE_ACCESS:
        return Freshness.NOT_APPLICABLE
    if state in {ConnectorState.NOT_IMPLEMENTED, ConnectorState.DISABLED,
                 ConnectorState.MISCONFIGURED, ConnectorState.TERMS_NOT_ACCEPTED}:
        return Freshness.UNAVAILABLE
    if last_success is None:
        return Freshness.NEVER_FETCHED
    if cfg.stale_after_minutes and now - last_success > timedelta(minutes=cfg.stale_after_minutes):
        return Freshness.STALE
    if state == ConnectorState.ERROR:
        return Freshness.STALE
    return Freshness.FRESH


async def source_statuses(
    conn: Conn, settings: Settings, registry: dict[str, SourceConfig]
) -> list[dict[str, Any]]:
    now = utcnow()
    runtime = await repo.all_source_runtime(conn)
    out = []
    for cfg in registry.values():
        rt = runtime.get(cfg.id, {})
        state = connector_state(cfg, settings, rt)
        out.append({
            "id": cfg.id,
            "name": cfg.name,
            "name_hi": cfg.name_hi,
            "task": cfg.task,
            "access": cfg.access,
            "state": state,
            "freshness": freshness(cfg, state, rt.get("last_success_at"), now),
            "use_permitted": cfg.id in settings.permitted_source_ids,
            "last_success_at": rt.get("last_success_at"),
            "last_error_at": rt.get("last_error_at"),
            "last_error": rt.get("last_error"),
            "last_mock_run_at": rt.get("last_mock_run_at"),
            "last_import_at": rt.get("last_import_at"),
            "verified_at": rt.get("verified_at"),
            "attribution": cfg.attribution,
            "licence": cfg.licence,
            "licence_checked": cfg.licence_checked,
            "terms_accepted": (cfg.licence not in NEEDS_ACCEPTANCE
                               or cfg.id in settings.terms_accepted_source_ids),
            "pending": cfg.pending,
        })
    return out
