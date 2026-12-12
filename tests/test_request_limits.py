"""App-wide request limits (11 Dec 2026; idea from TraQint's security/limits.py, credit
A. Chakraborty): a per-client token bucket (429 + Retry-After) and a body size cap (413).
/health is never limited. The report intake's own per-sender limits stay as they are."""

from fastapi.testclient import TestClient

from cheqworld.api.limits import TokenBucket, client_key
from cheqworld.main import create_app


def test_bucket_refills_over_time():
    now = [0.0]
    b = TokenBucket(per_minute=2, clock=lambda: now[0])
    assert b.allow("a") and b.allow("a") and not b.allow("a")
    assert b.allow("b")                       # each client has its own bucket
    now[0] = 30.0                             # half a minute = one token back
    assert b.allow("a") and not b.allow("a")


def test_ipv6_clients_share_their_64(settings):
    class R:
        headers = {}
        class client:  # noqa: N801
            host = "2001:db8:1:2:aaaa::1"
    assert client_key(R(), settings) == "2001:db8:1:2::/64"


def test_behind_our_own_proxy_each_visitor_has_a_bucket(settings):
    s = settings.model_copy(update={"rate_limit_per_minute": 2, "trust_proxy_headers": True})
    with TestClient(create_app(s)) as client:
        a = [client.get("/v1/categories", headers={"X-Forwarded-For": "10.0.0.1"}).status_code
             for _ in range(3)]
        b = client.get("/v1/categories", headers={"X-Forwarded-For": "10.0.0.2"}).status_code
    assert a == [200, 200, 429] and b == 200


def test_default_leaves_room_for_several_open_pages():
    from cheqworld.config import Settings
    assert Settings(_env_file=None).rate_limit_per_minute >= 600


def test_too_many_requests_get_429_but_health_never(settings):
    s = settings.model_copy(update={"rate_limit_per_minute": 3})
    with TestClient(create_app(s)) as client:
        codes = [client.get("/v1/categories").status_code for _ in range(4)]
        assert codes[:3] == [200, 200, 200] and codes[3] == 429
        res = client.get("/v1/categories")
        assert res.headers["Retry-After"] == "30"
        assert client.get("/health").status_code == 200


def test_zero_turns_the_limit_off(settings):
    s = settings.model_copy(update={"rate_limit_per_minute": 0})
    with TestClient(create_app(s)) as client:
        assert all(client.get("/v1/categories").status_code == 200 for _ in range(10))


def test_big_bodies_get_413(settings):
    s = settings.model_copy(update={"max_request_mb": 1})
    with TestClient(create_app(s)) as client:
        res = client.post("/v1/reports", content=b"x" * (1024 * 1024 + 10),
                          headers={"Content-Type": "application/octet-stream"})
        assert res.status_code == 413


def test_chunked_bodies_are_counted_too(settings):
    s = settings.model_copy(update={"max_request_mb": 1})
    head = (b'--x\r\nContent-Disposition: form-data; name="file"; filename="a.jpg"\r\n'
            b"Content-Type: image/jpeg\r\n\r\n")

    def chunks():
        yield head
        for _ in range(3):
            yield b"x" * (512 * 1024)
        yield b"\r\n--x--\r\n"
    with TestClient(create_app(s)) as client:
        res = client.post("/v1/reports", content=chunks(),
                          headers={"Content-Type": "multipart/form-data; boundary=x"})
    assert res.status_code == 413
