import pytest

from cheqworld.auth import SYSTEM_ACTOR, Actor, hash_key, parse_api_keys
from cheqworld.core.enums import LifecycleState as S
from cheqworld.core.enums import Role
from cheqworld.review.lifecycle import TransitionError, check_transition

MOD = Actor(id="mod1", role=Role.MODERATOR)


def test_valid_transition():
    check_transition(S.PRELIMINARY, S.UPDATED, MOD, "new info", evidence_count=1)


def test_invalid_transition():
    with pytest.raises(TransitionError):
        check_transition(S.RETRACTED, S.VERIFIED, MOD, "x", evidence_count=1)


def test_system_can_never_verify():
    with pytest.raises(TransitionError):
        check_transition(S.PRELIMINARY, S.VERIFIED, SYSTEM_ACTOR, "model says so", 3,
                         "model confidence 0.99")


def test_verify_needs_basis_and_evidence():
    with pytest.raises(TransitionError):
        check_transition(S.PRELIMINARY, S.VERIFIED, MOD, "ok", evidence_count=0,
                         verification_basis="Called district control room at 14:05")
    with pytest.raises(TransitionError):
        check_transition(S.PRELIMINARY, S.VERIFIED, MOD, "ok", evidence_count=2,
                         verification_basis=None)
    check_transition("preliminary", "verified", MOD, "ok", evidence_count=2,
                     verification_basis="Called district control room at 14:05")


def test_parse_api_keys_ignores_placeholders():
    digest = hash_key("secret")
    keys = parse_api_keys(f"moderator:alice:{digest},admin:x:REPLACE_WITH_SHA256_HASH")
    assert keys == {digest: Actor(id="alice", role=Role.MODERATOR)}


def test_parse_api_keys_rejects_bad_format():
    with pytest.raises(ValueError, match="role:actor_id:sha256hex"):
        parse_api_keys("moderator:alice")
