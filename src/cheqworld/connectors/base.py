"""Connector base class and mock-fixture rendering."""

import re
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path
from typing import Protocol

import httpx

from cheqworld.config import Settings
from cheqworld.core.timeutil import shift

FIXTURES_DIR = Path(__file__).parent / "fixtures"
_TOKEN = re.compile(r"\{\{now([+-]\d+[mhd])?(?::([^}]+))?\}\}")


def render_fixture(template: str, now: datetime) -> str:
    """Replace {{now}}, {{now+6h}}, {{now-1h:%Y-%m-%d}} tokens so mock data is always current."""

    def repl(m: re.Match[str]) -> str:
        dt = shift(now, m.group(1)) if m.group(1) else now
        fmt = m.group(2)
        return dt.strftime(fmt) if fmt else dt.isoformat(timespec="seconds")

    return _TOKEN.sub(repl, template)


def load_fixture(name: str, now: datetime) -> str:
    return render_fixture((FIXTURES_DIR / name).read_text(encoding="utf-8"), now)


class ConnectorError(RuntimeError):
    """Raised for provider failures. Messages must never contain secrets."""


class FetchState(Protocol):
    """What a connector may know about earlier runs (provided by jobs/runner.py)."""

    async def etag_for(self, url: str) -> str | None:
        """ETag saved after the last complete run, to send as If-None-Match."""

    def remember_etag(self, url: str, etag: str | None, status: int) -> None:
        """Saved only once every item of this run has been stored."""

    async def has_fetched(self, url: str) -> bool:
        """True if this URL was downloaded and stored in an earlier complete run."""

    def report(self, key: str, value: int) -> None:
        """Add a count to the run summary (e.g. rejected_documents), shown in the jobs log."""


class Connector(ABC):
    source_id: str
    uses_fetch_state: bool = False  # True: fetch_live(..., state=FetchState)
    hazard_kind: str | None = None   # e.g. "earthquake": items of all such sources are matched
    # "events": items go through the report pipeline (events, review, map). "facts": forecast /
    # model numbers stored in the facts table (conditions/), never a review item.
    produces: str = "events"

    @abstractmethod
    async def fetch_live(self, client: httpx.AsyncClient, settings: Settings, now: datetime):
        """Return a list of RawItem from the real provider."""

    @abstractmethod
    def fetch_mock(self, settings: Settings, now: datetime):
        """Return a list of RawItem (is_mock=True) from bundled, clearly-labelled fixtures."""
