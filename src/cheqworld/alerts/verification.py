"""Verified and Non-verified alerts (Omar 16 Dec 2026; config `verification` in alert_rules.yaml).

Verified at once: items from a verified source (official warnings, measured earthquakes).
UNVERIFIED until the moderator confirms them: people's reports and every other feed item, unless a
2nd independent feed source reports a shared hazard nearby ("two_sources")."""

from __future__ import annotations

from cheqworld.config_files import AlertRules


def is_verified_source(rules: AlertRules, source_id: str) -> bool:
    """True when items of this source are Verified on their own (IMD, SACHET, USGS, EMSC)."""
    return source_id in rules.verification["verified_sources"]
