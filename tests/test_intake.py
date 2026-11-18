"""Safe intake: sender limits, repeats, spam signal, blocks, file checks, disk guard, privacy."""

import asyncio
from datetime import timedelta

import pytest
from apiutil import ADMIN_KEY, MOD, drain_worker
from apiutil import run_db as _run
from fastapi.testclient import TestClient
from sqlalchemy import select

from cheqworld import intake
from cheqworld.core.timeutil import utcnow
from cheqworld.db import tables as t
from cheqworld.main import create_app
from cheqworld.storage.local import content_matches

ADMIN = {"X-API-Key": ADMIN_KEY}
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200


def app_for(settings, **changes):
    return create_app(settings.model_copy(update={"trust_proxy_headers": True,
                                                  "intake_hash_secret": "test-secret",
                                                  **changes}))


def send(client, text="Landslide near Joshimath, road blocked", ip="10.0.0.1", **form):
    return client.post("/v1/reports", data={"report_type": "text", "text": text, **form},
                       headers={"X-Forwarded-For": ip})


def rows(settings, table):
    async def q(conn):
        return [dict(r) for r in (await conn.execute(select(table))).mappings()]
    return asyncio.run(_run(settings, q))


# ---------------------------------------------------------------------- pure functions

@pytest.mark.parametrize("ext, head", [
    (".jpg", JPEG), (".png", b"\x89PNG\r\n\x1a\n...."), (".webp", b"RIFF\x00\x00\x00\x00WEBPVP8"),
    (".heic", b"\x00\x00\x00\x18ftypheic"), (".mp3", b"ID3\x04"), (".mp3", b"\xff\xfb\x90"),
    (".m4a", b"\x00\x00\x00\x20ftypM4A "), (".mp4", b"\x00\x00\x00\x18ftypisom"),
    (".wav", b"RIFF\x00\x00\x00\x00WAVEfmt"), (".ogg", b"OggS\x00"), (".amr", b"#!AMR\n"),
    (".webm", b"\x1a\x45\xdf\xa3"), (".pdf", b"%PDF-1.7"), (".docx", b"PK\x03\x04"),
    (".txt", "उत्तराखंड में भूस्खलन".encode()),
])
def test_real_file_contents_are_recognised(ext, head):
    assert content_matches(ext, head)


@pytest.mark.parametrize("ext, head", [
    (".jpg", b"MZ\x90\x00 this is a windows program"), (".png", JPEG),
    (".pdf", b"<html>not a pdf</html>"), (".txt", b"abc\x00\x01binary"), (".exe", b"MZ"),
])
def test_files_pretending_to_be_another_type_are_refused(ext, head):
    assert not content_matches(ext, head)


def test_sender_hash_is_keyed_and_never_the_ip(settings):
    s = settings.model_copy(update={"intake_hash_secret": "k1"})
    h = intake.sender_hash("10.0.0.1", s)
    assert len(h) == 32 and "10.0.0.1" not in h
    assert h == intake.sender_hash("10.0.0.1", s)
    assert h != intake.sender_hash("10.0.0.1", s.model_copy(update={"intake_hash_secret": "k2"}))


def test_link_spam_signal(settings):
    assert intake.spam_signals("see https://a.example http://b.example www.c.example", settings) \
        == []
    assert intake.spam_signals("x https://a https://b https://c www.d", settings) == [
        intake.SPAM_LINKS_REASON]


# ----------------------------------------------------------------------------- API rules

def test_sixth_report_in_ten_minutes_waits_but_other_senders_do_not(settings):
    with TestClient(app_for(settings)) as client:
        codes = [send(client, text=f"Report number {i} landslide").status_code for i in range(5)]
        assert codes == [202] * 5
        sixth = send(client, text="Report number 6 landslide")
        assert sixth.status_code == 429
        assert "call 112" in sixth.json()["detail"]
        assert 0 < int(sixth.headers["Retry-After"]) <= 600
        assert send(client, text="Another person reports", ip="10.0.0.2").status_code == 202
    stored = rows(settings, t.report_senders)
    assert len(stored) == 6 and all("10.0.0" not in r["sender_hash"] for r in stored)


def test_daily_limit(settings):
    with TestClient(app_for(settings, report_limit_per_window=100,
                            report_limit_per_day=3)) as client:
        codes = [send(client, text=f"Flood update {i}").status_code for i in range(4)]
    assert codes == [202, 202, 202, 429]


def test_same_report_again_is_not_stored_twice(settings):
    with TestClient(app_for(settings)) as client:
        first = send(client).json()
        again = send(client)
        assert again.status_code == 200
        assert again.json()["status"] == "already_received"
        assert again.json()["report_id"] == first["report_id"]
        other = send(client, ip="10.0.0.9")  # same words from someone else: a new report
        assert other.status_code == 202
    assert len(rows(settings, t.raw_items)) == 2


def test_link_spam_goes_to_the_back_of_the_queue(settings):
    with TestClient(app_for(settings)) as client:
        rid = send(client, text="Cheap offers https://a.x https://b.x https://c.x https://d.x "
                                "landslide Joshimath").json()["report_id"]
    drain_worker(settings)
    [task] = rows(settings, t.review_tasks)
    assert task["priority"] == "low" and intake.SPAM_LINKS_REASON in task["reasons"]
    assert rid


def test_admin_blocks_and_unblocks_a_sender(settings):
    with TestClient(app_for(settings)) as client:
        rid = send(client, text="Fake alarm spam").json()["report_id"]
        body = {"reason": "Repeated fake reports"}
        assert client.post(f"/v1/reports/{rid}/block-sender", json=body,
                           headers=MOD).status_code == 403  # admins only
        blocked = client.post(f"/v1/reports/{rid}/block-sender", json=body, headers=ADMIN)
        assert blocked.status_code == 200
        refused = send(client, text="More spam")
        assert refused.status_code == 429  # same polite message as the limit
        assert "block" not in refused.json()["detail"].lower()
        assert send(client, text="Real report", ip="10.0.0.3").status_code == 202

        assert client.delete(f"/v1/reports/{rid}/block-sender", headers=ADMIN).status_code \
            == 200
        assert send(client, text="Now allowed again").status_code == 202
        assert client.delete(f"/v1/reports/{rid}/block-sender", headers=ADMIN).status_code \
            == 404
        assert client.post("/v1/reports/unknown/block-sender", json=body,
                           headers=ADMIN).status_code == 404
    [b] = [r for r in rows(settings, t.audit_log) if r["action"] == "sender.blocked"]
    assert b["details"]["days"] == 7


def test_fake_and_oversized_files_are_refused(settings):
    with TestClient(app_for(settings, max_photo_mb=1)) as client:
        fake = client.post("/v1/reports", data={"report_type": "photo"},
                           files={"file": ("road.jpg", b"MZ\x90 not a picture", "image/jpeg")})
        assert fake.status_code == 422 and "not a real .jpg" in fake.json()["detail"]
        big = client.post("/v1/reports", data={"report_type": "photo"},
                          files={"file": ("road.jpg", JPEG + b"\x00" * (1024 * 1024),
                                          "image/jpeg")})
        assert big.status_code == 422 and "1 MB" in big.json()["detail"]
        ok = client.post("/v1/reports", data={"report_type": "photo"},
                         files={"file": ("road.jpg", JPEG, "image/jpeg")})
        assert ok.status_code == 202


def test_low_disk_refuses_files_but_not_text(settings):
    with TestClient(app_for(settings, min_free_disk_gb=10**9)) as client:
        photo = client.post("/v1/reports", data={"report_type": "photo"},
                            files={"file": ("road.jpg", JPEG, "image/jpeg")})
        assert photo.status_code == 503 and "as text" in photo.json()["detail"]
        assert send(client).status_code == 202


def test_cleanup_deletes_old_sender_hashes_and_ended_blocks(settings):
    with TestClient(app_for(settings)) as client:
        old = send(client, text="Old report").json()["report_id"]
        new = send(client, text="New report").json()["report_id"]

    async def go(conn):
        rs = t.report_senders
        await conn.execute(rs.update().where(rs.c.raw_item_id == old)
                           .values(received_at=utcnow() - timedelta(days=31)))
        await conn.execute(t.blocked_senders.insert().values(
            sender_hash="x" * 32, blocked_until=utcnow() - timedelta(minutes=1),
            blocked_by="omar"))
        return await intake.cleanup(conn, settings, utcnow())
    assert asyncio.run(_run(settings, go)) == {"sender_hashes_deleted": 1,
                                               "expired_blocks_deleted": 1,
                                               "push_signup_records_deleted": 0}
    assert [r["raw_item_id"] for r in rows(settings, t.report_senders)] == [new]
    assert len(rows(settings, t.raw_items)) == 2  # the reports themselves are untouched
