"""Firebase HTTP v1 sender and the push message format (step 9C). No network: Firebase is
replaced by an httpx MockTransport; the access token comes from a test function."""

import asyncio
import json

import httpx

from cheqworld.config import Settings
from cheqworld.notifications.push import (
    FakeSender,
    FcmSender,
    PushMessage,
    SendResult,
    fcm_payload,
    get_sender,
)


def msg(**kw) -> PushMessage:
    base = dict(kind="fast_alert", ref_id="a1", title_en="UNVERIFIED: Flood near Uttarkashi",
                title_hi="असत्यापित: उत्तरकाशी के पास बाढ़", body_en="Being checked. 112.",
                body_hi="जाँच हो रही है। 112.", label="UNVERIFIED", district="Uttarkashi",
                lat=30.72681, lon=78.43549, radius_m=5000, url="/alerts/a1", is_mock=False)
    return PushMessage(**{**base, **kw})


def test_payload_languages():
    en = fcm_payload(msg(), "tok", "en")["message"]
    hi = fcm_payload(msg(), "tok", "hi")["message"]
    both = fcm_payload(msg(), "tok", "both")["message"]
    assert en["token"] == "tok"
    assert en["data"]["title"] == "UNVERIFIED: Flood near Uttarkashi"
    assert hi["data"]["title"] == "असत्यापित: उत्तरकाशी के पास बाढ़"
    assert both["data"]["title"] == ("UNVERIFIED: Flood near Uttarkashi / "
                                     "असत्यापित: उत्तरकाशी के पास बाढ़")
    assert all(isinstance(v, str) for v in both["data"].values())   # FCM data is strings only
    assert both["data"]["radius_m"] == "5000" and both["data"]["district"] == "Uttarkashi"


def test_payload_ttl_by_kind():
    fast = fcm_payload(msg(), "t", "en")["message"]
    inc = fcm_payload(msg(kind="incident"), "t", "en")["message"]
    assert fast["webpush"]["headers"] == {"Urgency": "high", "TTL": "3600"}
    assert fast["android"] == {"priority": "high", "ttl": "3600s"}
    assert inc["webpush"]["headers"]["TTL"] == "21600" and inc["android"]["ttl"] == "21600s"


def test_mock_title_prefix():
    data = fcm_payload(msg(is_mock=True), "t", "en")["message"]["data"]
    assert data["title"].startswith("MOCK - TEST ONLY: ") and data["is_mock"] == "true"


def test_payload_has_no_exact_location():
    data = fcm_payload(msg(), "t", "en")["message"]["data"]
    assert (data["lat"], data["lon"]) == ("30.73", "78.44")
    assert fcm_payload(msg(lat=None, lon=None, radius_m=None), "t", "en")["message"]["data"][
        "lat"] == ""


def _sender(handler) -> FcmSender:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return FcmSender("demo-project", lambda: "ACCESS", client)


def test_fcm_sender_results():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        token = json.loads(request.content)["message"]["token"]
        if token == "ok":
            return httpx.Response(200, json={"name": "projects/demo-project/messages/1"})
        if token == "gone404":
            return httpx.Response(404, json={"error": {"status": "NOT_FOUND"}})
        if token == "unregistered":
            return httpx.Response(400, json={"error": {"status": "INVALID_ARGUMENT", "details": [
                {"errorCode": "UNREGISTERED"}]}})
        return httpx.Response(503, json={"error": {"status": "UNAVAILABLE",
                                                   "message": "try later"}})

    sender = _sender(handler)

    async def go():
        return [await sender.send(tok, fcm_payload(msg(), tok, "en"))
                for tok in ("ok", "gone404", "unregistered", "busy")]
    results = asyncio.run(go())
    # A plain 404 is NOT "gone" (could be a wrong project id): only UNREGISTERED is.
    assert [r.status for r in results] == ["sent", "failed", "gone", "failed"]
    assert "UNAVAILABLE" in results[3].error and "busy" not in results[3].error
    assert str(seen[0].url) == ("https://fcm.googleapis.com/v1/projects/demo-project/"
                                "messages:send")
    assert seen[0].headers["Authorization"] == "Bearer ACCESS"


def test_fake_sender_records():
    fake = FakeSender(results={"bad": SendResult("failed", "boom")})

    async def go():
        return [await fake.send("good", {"x": 1}), await fake.send("bad", {"x": 2})]
    assert [r.status for r in asyncio.run(go())] == ["sent", "failed"]
    assert [t for t, _ in fake.calls] == ["good", "bad"]


def test_get_sender_off_without_key_file(tmp_path, monkeypatch):
    monkeypatch.setattr("cheqworld.notifications.push.google_library_ready", lambda: True)
    base = Settings(_env_file=None, local_tools_dir=tmp_path)
    assert get_sender(base) is None                                   # FCM_ENABLED=false
    on = base.model_copy(update={"fcm_enabled": True, "firebase_project_id": "demo"})
    assert get_sender(on) is None                                     # no key file
    key = tmp_path / "secrets" / "firebase-service-account.json"
    key.parent.mkdir()
    key.write_text("{}")
    assert get_sender(on.model_copy(update={"firebase_project_id": ""})) is None
    assert isinstance(get_sender(on), FcmSender)
