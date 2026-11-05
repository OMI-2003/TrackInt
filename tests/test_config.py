"""`.env.example` documents every setting, and only real settings."""

import re

from cheqworld.config import PROJECT_ROOT, Settings

EXAMPLE = PROJECT_ROOT / ".env.example"
COMPOSE_ONLY = {"POSTGRES_PASSWORD"}  # read by docker-compose.yml, not by the app


def example_keys() -> set[str]:
    """Keys written as `KEY=` or commented out as `# KEY=`."""
    pattern = re.compile(r"^#?\s*([A-Z][A-Z0-9_]*)=")
    return {m.group(1) for line in EXAMPLE.read_text().splitlines()
            if (m := pattern.match(line))}


def test_env_example_lists_every_setting():
    settings = {name.upper() for name in Settings.model_fields}
    assert settings - example_keys() == set()


def test_env_example_has_no_unknown_keys():
    settings = {name.upper() for name in Settings.model_fields}
    assert example_keys() - settings - COMPOSE_ONLY == set()


def test_env_example_loads():
    Settings(_env_file=EXAMPLE)
