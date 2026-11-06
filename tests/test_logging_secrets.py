"""Request URLs (which can contain API keys, e.g. the FIRMS MAP_KEY) never reach the logs."""

import logging

import httpx
import pytest

from cheqworld.cli import configure_logging

SECRET = "SECRET-MAP-KEY-123"
URL = f"https://firms.example.invalid/api/area/csv/{SECRET}/VIIRS_SNPP_NRT/77.5,28.7,81.1,31.5/1"


class Capture(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@pytest.fixture
def captured():
    """Capture everything that reaches the root logger; restore logger levels afterwards."""
    root, handler = logging.getLogger(), Capture()
    saved = {name: logging.getLogger(name).level for name in ("httpx", "httpcore", "")}
    root.addHandler(handler)
    # Under pytest the root logger already has handlers, so basicConfig() does not lower its
    # level; set INFO here as the real `cheqworld` command does via basicConfig.
    root.setLevel(logging.INFO)
    yield handler.lines
    root.removeHandler(handler)
    for name, level in saved.items():
        logging.getLogger(name).setLevel(level)


def request_once() -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        client.get(URL)


def test_cli_logging_never_writes_request_urls(captured):
    configure_logging("%(message)s")
    logging.getLogger("cheqworld").info("our own message still shows")
    request_once()
    assert any("our own message still shows" in line for line in captured)
    assert not any(SECRET in line for line in captured)


def test_without_the_protection_the_key_would_be_logged(captured):
    """Proves the check above is meaningful: httpx at INFO writes the full URL."""
    configure_logging("%(message)s")
    logging.getLogger("httpx").setLevel(logging.INFO)
    request_once()
    assert any(SECRET in line for line in captured)
