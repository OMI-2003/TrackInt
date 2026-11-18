"""Push message format and the Firebase Cloud Messaging sender (step 9C).

The private key file never leaves the server: google-auth turns it into a short-lived access
token (only inside google_token_provider, imported lazily), and only that token is sent to
Google. Device tokens are never logged in full.
"""

import asyncio
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import httpx

from cheqworld.config import Settings

log = logging.getLogger(__name__)

FCM_SEND_URL = "https://fcm.googleapis.com/v1/projects/{project}/messages:send"
FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
MOCK_PREFIX = "MOCK - TEST ONLY: "
FAST_TTL_S, OTHER_TTL_S = 3600, 21600   # an old warning is not useful


@dataclass
class PushMessage:
    kind: str
    ref_id: str | None
    title_en: str
    title_hi: str
    body_en: str
    body_hi: str
    label: str
    district: str | None
    lat: float | None
    lon: float | None
    radius_m: float | None
    url: str
    is_mock: bool


@dataclass
class SendResult:
    status: Literal["sent", "gone", "failed"]
    error: str | None = None
    # True only when the device itself is the problem (e.g. a malformed token). Outages, rate
    # limits and setup mistakes (401/403/404/429/5xx, network) never count against devices.
    device_fault: bool = False


def short(token: str) -> str:
    return token[:8] + "…"


def _pick(en: str, hi: str, language: str) -> str:
    if en == hi:  # text that exists in one form only (incident titles, TEST) is shown once
        return en
    return {"en": en, "hi": hi}.get(language, f"{en} / {hi}")


def fcm_payload(msg: PushMessage, token: str, language: str) -> dict[str, Any]:
    """Firebase HTTP v1 request body. A data message: the website/app decides how to show it
    (loud only inside the circle). All data values are strings (FCM rule)."""
    title = _pick(msg.title_en, msg.title_hi, language)
    if msg.is_mock:
        title = MOCK_PREFIX + title
    ttl = FAST_TTL_S if msg.kind.startswith("fast_alert") else OTHER_TTL_S

    def coord(v: float | None) -> str:
        return "" if v is None else f"{round(v, 2):.2f}"   # about 1 km, never exact

    data = {"kind": msg.kind, "id": msg.ref_id or "", "title": title,
            "body": _pick(msg.body_en, msg.body_hi, language), "label": msg.label,
            "district": msg.district or "", "lat": coord(msg.lat), "lon": coord(msg.lon),
            "radius_m": "" if msg.radius_m is None else str(int(msg.radius_m)),
            "url": msg.url, "is_mock": "true" if msg.is_mock else "false"}
    return {"message": {"token": token, "data": data,
                        "webpush": {"headers": {"Urgency": "high", "TTL": str(ttl)}},
                        "android": {"priority": "high", "ttl": f"{ttl}s"}}}


def _gone(body: dict) -> bool:
    err = body.get("error") or {}
    details = err.get("details") or []
    return any(d.get("errorCode") == "UNREGISTERED" for d in details if isinstance(d, dict))


class FcmSender:
    def __init__(self, project_id: str, token_provider: Callable[[], str],
                 client: httpx.AsyncClient | None = None, timeout_s: float = 20.0):
        self.url = FCM_SEND_URL.format(project=project_id)
        self._token = token_provider
        self._client = client or httpx.AsyncClient(timeout=timeout_s)

    async def send(self, token: str, payload: dict[str, Any]) -> SendResult:
        try:
            access = await asyncio.to_thread(self._token)
            res = await self._client.post(self.url, json=payload,
                                          headers={"Authorization": f"Bearer {access}"})
        except Exception as exc:  # noqa: BLE001 - never crash a fan-out; recorded as failed
            return SendResult("failed", f"{exc.__class__.__name__}")
        if res.status_code == 200:
            return SendResult("sent")
        try:
            body = res.json()
        except ValueError:
            body = {}
        if _gone(body):  # only Firebase's UNREGISTERED means the device is gone
            log.info("Push: device %s no longer exists", short(token))
            return SendResult("gone", "UNREGISTERED")
        err = body.get("error") or {}
        return SendResult("failed", f"HTTP {res.status_code} {err.get('status', '')} "
                                    f"{err.get('message', '')}".strip()[:300],
                          device_fault=res.status_code == 400)

    async def aclose(self) -> None:
        await self._client.aclose()


@dataclass
class FakeSender:
    """For tests and development: records what would be sent."""
    results: dict[str, SendResult] = field(default_factory=dict)
    calls: list[tuple[str, dict]] = field(default_factory=list)

    async def send(self, token: str, payload: dict[str, Any]) -> SendResult:
        self.calls.append((token, payload))
        return self.results.get(token, SendResult("sent"))

    async def aclose(self) -> None:
        return None


def google_token_provider(path: Path) -> Callable[[], str]:
    """Short-lived OAuth access token from the service-account key file (refreshed when it
    expires). google-auth is imported only here, when real sending is switched on."""
    state: dict[str, Any] = {}
    lock = threading.Lock()

    def token() -> str:
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account

        with lock:
            creds = state.get("creds")
            if creds is None:
                creds = service_account.Credentials.from_service_account_file(
                    str(path), scopes=[FCM_SCOPE])
                state["creds"] = creds
            if not creds.valid:
                creds.refresh(Request())
            return creds.token

    return token


def google_library_ready() -> bool:
    """google-auth with its requests transport: `uv add "google-auth[requests]"`."""
    import importlib.util

    return all(importlib.util.find_spec(m) is not None
               for m in ("google.oauth2", "google.auth.transport.requests", "requests"))


def get_sender(settings: Settings) -> FcmSender | None:
    """The real sender, or None when push is off or not configured (then nothing is sent)."""
    path = settings.firebase_credentials_path
    if not (settings.fcm_enabled and settings.firebase_project_id and path.is_file()):
        return None
    if not google_library_ready():
        log.warning('Push is on but google-auth is missing: uv add "google-auth[requests]"')
        return None
    return FcmSender(settings.firebase_project_id, google_token_provider(path),
                     timeout_s=settings.http_timeout_s)
