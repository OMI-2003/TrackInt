"""Staff accounts: password hashing, login, lockout, sessions, admin management, CLI."""

import asyncio
import json
import os
import subprocess
import sys
from datetime import timedelta

import pytest
from apiutil import MOD
from apiutil import run_db as _run
from fastapi.testclient import TestClient
from sqlalchemy import select

from cheqworld import staff
from cheqworld.config import PROJECT_ROOT
from cheqworld.core.timeutil import utcnow
from cheqworld.db import tables as t
from cheqworld.main import create_app

ADMIN_PW = "correct horse battery"
MOD_PW = "river bank landslide 42"


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def add_user(settings, username="omar", role="admin", password=ADMIN_PW):
    return asyncio.run(_run(settings, lambda conn: staff.create_user(
        conn, username, username.title(), role, password)))


def login(client, username="omar", password=ADMIN_PW):
    return client.post("/v1/auth/login", json={"username": username, "password": password})


def audit_actions(settings) -> list[tuple[str, str]]:
    async def q(conn):
        a = t.audit_log
        rows = await conn.execute(select(a.c.action, a.c.actor_id).order_by(a.c.at))
        return [(r.action, r.actor_id) for r in rows]
    return asyncio.run(_run(settings, q))


# ---------------------------------------------------------------------- pure functions

def test_password_hash_roundtrip_and_format():
    h = staff.hash_password(ADMIN_PW)
    assert h.startswith("scrypt$32768$8$1$") and ADMIN_PW not in h
    assert staff.verify_password(ADMIN_PW, h)
    assert not staff.verify_password(ADMIN_PW + "x", h)
    assert not staff.verify_password(ADMIN_PW, "garbage")
    assert staff.hash_password(ADMIN_PW) != h  # random salt


@pytest.mark.parametrize("name", ["om", "Omar Khan", "1omar", "o" * 33, "omar!"])
def test_bad_usernames_are_refused(name):
    with pytest.raises(staff.StaffError):
        staff.check_username(name)


def test_password_rules():
    assert staff.check_username("  Omar ") == "omar"
    with pytest.raises(staff.StaffError, match="12"):
        staff.check_password("short", "omar")
    with pytest.raises(staff.StaffError, match="username"):
        staff.check_password("omarkhan1234", "omarkhan1234")


# ------------------------------------------------------------------------------ API flow

def test_login_me_moderator_route_and_logout(settings):
    add_user(settings)
    with TestClient(create_app(settings)) as client:
        assert login(client, password="wrong password 1").status_code == 401
        assert login(client, username="nobody").json()["detail"] == "Wrong username or password."
        res = login(client, username="  OMAR ")
        assert res.status_code == 200, res.text
        body = res.json()
        token = body["token"]
        assert token.startswith("cws_") and body["user"]["role"] == "admin"
        assert "password_hash" not in body["user"]

        me = client.get("/v1/auth/me", headers=bearer(token)).json()
        assert me["username"] == "omar" and me["account"] == "staff"
        assert client.get("/v1/review/tasks", headers=bearer(token)).status_code == 200
        assert client.get("/v1/review/tasks").status_code == 401
        assert client.get("/v1/review/tasks", headers=bearer("cws_made_up")).status_code == 401
        # Script keys still work alongside logins.
        assert client.get("/v1/review/tasks", headers=MOD).status_code == 200

        assert client.post("/v1/auth/logout", headers=bearer(token)).json() == {
            "logged_out": True}
        assert client.get("/v1/review/tasks", headers=bearer(token)).status_code == 401
    actions = audit_actions(settings)
    assert ("staff.login", "omar") in actions and ("staff.logout", "omar") in actions
    assert ("staff.login_failed", "system") in actions  # only for a real account


def test_five_wrong_passwords_lock_the_account(settings):
    add_user(settings)
    with TestClient(create_app(settings)) as client:
        codes = [login(client, password=f"wrong password {i}").status_code for i in range(5)]
        assert codes == [401, 401, 401, 401, 429]
        locked = login(client)  # even the right password waits for the lock to end
        assert locked.status_code == 429 and "locked until" in locked.json()["detail"]
    assert ("staff.locked", "system") in audit_actions(settings)

    async def after_lock(conn):
        later = utcnow() + timedelta(minutes=16)
        return await staff.login(conn, settings, "omar", ADMIN_PW, now=later)
    assert asyncio.run(_run(settings, after_lock)).ok


def test_session_expires(settings):
    add_user(settings)

    async def go(conn):
        result = await staff.login(conn, settings, "omar", ADMIN_PW)
        soon = await staff.actor_for_token(conn, result.token)
        later = await staff.actor_for_token(conn, result.token,
                                            now=utcnow() + timedelta(hours=12, minutes=1))
        return soon, later
    soon, later = asyncio.run(_run(settings, go))
    assert soon is not None and soon.id == "omar" and later is None


def test_admin_adds_disables_and_resets_a_moderator(settings):
    add_user(settings)
    with TestClient(create_app(settings)) as client:
        admin = bearer(login(client).json()["token"])
        made = client.post("/v1/staff", headers=admin, json={
            "username": "Priya", "display_name": "Priya S", "role": "moderator",
            "password": MOD_PW})
        assert made.status_code == 201 and made.json()["username"] == "priya"
        assert client.post("/v1/staff", headers=admin, json={
            "username": "priya", "password": MOD_PW}).status_code == 422  # exists
        assert client.post("/v1/staff", headers=admin, json={
            "username": "ravi", "password": "short"}).status_code == 422

        mod = bearer(login(client, "priya", MOD_PW).json()["token"])
        assert client.get("/v1/review/tasks", headers=mod).status_code == 200
        assert client.get("/v1/staff", headers=mod).status_code == 403  # admins only
        assert [u["username"] for u in client.get("/v1/staff", headers=admin).json()] == [
            "omar", "priya"]

        off = client.patch("/v1/staff/priya", headers=admin, json={"is_active": False})
        assert off.status_code == 200 and off.json()["is_active"] is False
        assert client.get("/v1/review/tasks", headers=mod).status_code == 401  # logged out
        assert login(client, "priya", MOD_PW).status_code == 401

        client.patch("/v1/staff/priya", headers=admin, json={"is_active": True})
        reset = client.post("/v1/staff/priya/reset-password", headers=admin,
                            json={"new_password": "a brand new password"})
        assert reset.status_code == 200
        assert login(client, "priya", MOD_PW).status_code == 401
        assert login(client, "priya", "a brand new password").status_code == 200
        assert client.patch("/v1/staff/ghost", headers=admin,
                            json={"is_active": False}).status_code == 404


def test_the_last_admin_cannot_be_switched_off_or_demoted(settings):
    add_user(settings)
    with TestClient(create_app(settings)) as client:
        admin = bearer(login(client).json()["token"])
        for change in ({"is_active": False}, {"role": "moderator"}):
            res = client.patch("/v1/staff/omar", headers=admin, json=change)
            assert res.status_code == 409 and "last active admin" in res.json()["detail"]
        assert client.patch("/v1/staff/omar", headers=admin,
                            json={"role": "system"}).status_code == 422


def test_change_own_password_ends_other_logins(settings):
    add_user(settings)
    with TestClient(create_app(settings)) as client:
        first = bearer(login(client).json()["token"])
        second = bearer(login(client).json()["token"])
        assert client.post("/v1/auth/change-password", headers=first, json={
            "current_password": "not it at all", "new_password": MOD_PW}).status_code == 403
        ok = client.post("/v1/auth/change-password", headers=first, json={
            "current_password": ADMIN_PW, "new_password": MOD_PW})
        assert ok.status_code == 200
        assert client.get("/v1/auth/me", headers=first).status_code == 200  # this login stays
        assert client.get("/v1/auth/me", headers=second).status_code == 401
        assert login(client, password=MOD_PW).status_code == 200


def test_cli_creates_an_account_without_printing_the_password(settings):
    env = {**os.environ, "DATABASE_URL": settings.database_url,
           "CHEQWORLD_NEW_PASSWORD": ADMIN_PW, "PYTHONDONTWRITEBYTECODE": "1"}
    run = [sys.executable, "-m", "cheqworld.cli"]
    made = subprocess.run([*run, "create-staff", "omar", "--role", "admin",
                           "--display-name", "Omar"], cwd=PROJECT_ROOT, env=env,
                          capture_output=True, text=True, timeout=60)
    assert made.returncode == 0, made.stderr
    out = json.loads(made.stdout)
    assert out["username"] == "omar" and out["role"] == "admin"
    assert ADMIN_PW not in made.stdout + made.stderr and "scrypt" not in made.stdout
    again = subprocess.run([*run, "create-staff", "omar"], cwd=PROJECT_ROOT, env=env,
                           capture_output=True, text=True, timeout=60)
    assert again.returncode == 1 and "already exists" in again.stderr
    listed = subprocess.run([*run, "list-staff"], cwd=PROJECT_ROOT, env=env,
                            capture_output=True, text=True, timeout=60)
    assert [u["username"] for u in json.loads(listed.stdout)] == ["omar"]
    assert ("staff.created", "cli") in audit_actions(settings)
