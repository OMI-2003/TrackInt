"""A fact = one number from a forecast or model source (11 Dec 2026; idea from TraQint's
cell_facts, credit A. Chakraborty): what, where (a configured place), how much, for which time
window. Facts never become review items or alerts by themselves; rules read them."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class Fact:
    kind: str            # rain_mm_24h, snow_cm_24h, gust_kmh_max, river_now_m3s, ...
    place_key: str       # a key of config/conditions.yaml points or rivers
    value: float
    unit: str
    window_start: datetime
    window_end: datetime
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FactBatch:
    payload: Any         # the provider's raw answer, kept so every advisory can be re-derived
    facts: list[Fact]
