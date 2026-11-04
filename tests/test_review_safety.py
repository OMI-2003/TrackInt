"""Offline checks for the moderator-concurrency and test-database safety fixes (no database)."""

import asyncio

import pytest
from dbutil import drop_database, require_test_database, truncate_all
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from cheqworld.auth import Actor
from cheqworld.core.enums import LifecycleState, ReviewDecision, Role
from cheqworld.db import repo
from cheqworld.review import service

MOD = Actor(id="mod1", role=Role.MODERATOR)


def sql(query) -> str:
    return str(query.compile(dialect=postgresql.dialect()))


# ---------- Fix 1: row locking ----------

def test_lock_queries_use_select_for_update():
    assert "FOR UPDATE" in sql(repo.review_task_query("t1", lock=True))
    assert "FOR UPDATE" in sql(repo.incident_query("i1", lock=True))
    assert "FOR UPDATE" not in sql(repo.review_task_query("t1"))
    assert "FOR UPDATE" not in sql(repo.incident_query("i1"))


@pytest.fixture
def lock_calls(monkeypatch):
    """Record the `lock` flag of the first read in each service action; return 'not found'."""
    calls: list[tuple[str, bool]] = []

    async def fake_incident(conn, incident_id, *, lock=False):
        calls.append(("incident", lock))
        return None

    async def fake_task(conn, task_id, *, lock=False):
        calls.append(("task", lock))
        return None

    monkeypatch.setattr(repo, "get_incident", fake_incident)
    monkeypatch.setattr(repo, "get_review_task", fake_task)
    return calls


@pytest.mark.parametrize("action", ["transition", "publish", "unpublish", "add_evidence",
                                    "decide"])
def test_every_moderator_action_locks_the_row_it_checks(lock_calls, rules, action):
    calls = {
        "transition": lambda: service.transition(None, rules, "i1", MOD,
                                                 to_state=LifecycleState.UPDATED, reason="x",
                                                 verification_basis=None),
        "publish": lambda: service.publish(None, rules, "i1", MOD),
        "unpublish": lambda: service.unpublish(None, "i1", MOD, "reason"),
        "add_evidence": lambda: service.add_evidence(None, "i1", "e1", MOD, stance="supports",
                                                     note=None),
        "decide": lambda: service.decide(None, rules, "t1", MOD,
                                         decision=ReviewDecision.REJECT, notes=None,
                                         incident_id=None, stance="supports", title=None,
                                         timing_override=None, confirmed_categories=None,
                                         location_override=None),
    }
    with pytest.raises(service.NotFound):
        asyncio.run(calls[action]())
    expected = "task" if action == "decide" else "incident"
    assert lock_calls == [(expected, True)]


# ---------- Fix 3: duplicate evidence -> Conflict (HTTP 409) ----------

def _integrity(message: str) -> IntegrityError:
    return IntegrityError("INSERT ...", {}, Exception(message))


def test_unique_violation_on_evidence_is_recognised():
    dup = _integrity('duplicate key value violates unique constraint '
                     f'"{service.EVIDENCE_UNIQUE}"')
    fk = _integrity('insert or update on table "incident_evidence" violates foreign key '
                    'constraint "fk_incident_evidence_event_id_events"')
    assert service.is_unique_violation(dup, service.EVIDENCE_UNIQUE)
    assert not service.is_unique_violation(fk, service.EVIDENCE_UNIQUE)


def test_conflict_maps_to_http_409():
    from cheqworld.api.routes_moderation import _http

    assert _http(service.Conflict("Event already linked to this incident.")).status_code == 409
    assert _http(service.NotFound("missing")).status_code == 404


# ---------- Fix 2: test helpers refuse non-test databases ----------

@pytest.mark.parametrize("target", [
    "postgresql+asyncpg://cheqworld:pw@localhost:5432/cheqworld_dev",
    "postgresql+asyncpg://cheqworld:pw@localhost:5432/postgres",
    "cheqworld_dev",
])
def test_helpers_refuse_non_test_databases_before_connecting(target):
    # Raises before any connection is attempted (no PostgreSQL needed for this test).
    with pytest.raises(ValueError, match="Refusing"):
        asyncio.run(truncate_all(target))
    with pytest.raises(ValueError, match="Refusing"):
        drop_database(target.rsplit("/", 1)[-1])


def test_guard_accepts_throwaway_test_databases():
    url = "postgresql+asyncpg://u:p@localhost:5432/cheqworld_test_abc123?ssl=disable"
    assert require_test_database(url) == "cheqworld_test_abc123"
