"""config/conditions.yaml: forecast points, river points, thresholds and EN/HI texts."""

from functools import lru_cache
from pathlib import Path
from typing import Any

from cheqworld.config_files import load_yaml


@lru_cache(maxsize=4)
def _load(path: str, mtime: float) -> dict[str, Any]:
    data = load_yaml(Path(path))
    data["places"] = {p["key"]: {**p, "kind": "town"} for p in data["points"]}
    data["places"].update({r["key"]: {**r, "kind": "river"} for r in data["rivers"]})
    return data


def load_conditions(config_dir: Path) -> dict[str, Any]:
    path = config_dir / "conditions.yaml"
    return _load(str(path), path.stat().st_mtime)
