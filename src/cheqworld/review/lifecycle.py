"""Incident lifecycle state machine (candidate -> preliminary -> verified -> ... ).

Rules:
- Only a human moderator/admin can move an incident to VERIFIED, with a written basis and at
  least one linked evidence item. API or model output alone can never verify.
- Every transition is recorded in the incident history and the audit log.
"""

from cheqworld.auth import Actor
from cheqworld.core.enums import LifecycleState as S
from cheqworld.core.enums import Role

TRANSITIONS: dict[S, set[S]] = {
    S.CANDIDATE: {S.PRELIMINARY, S.RETRACTED, S.EXPIRED},
    S.PRELIMINARY: {S.VERIFIED, S.UPDATED, S.CORRECTED, S.RESOLVED, S.EXPIRED, S.RETRACTED},
    S.VERIFIED: {S.UPDATED, S.CORRECTED, S.RESOLVED, S.EXPIRED, S.RETRACTED},
    S.UPDATED: {S.VERIFIED, S.UPDATED, S.CORRECTED, S.RESOLVED, S.EXPIRED, S.RETRACTED},
    S.CORRECTED: {S.VERIFIED, S.UPDATED, S.CORRECTED, S.RESOLVED, S.EXPIRED, S.RETRACTED},
    S.RESOLVED: {S.UPDATED, S.CORRECTED, S.RETRACTED},
    S.EXPIRED: {S.UPDATED, S.CORRECTED, S.RETRACTED},
    S.RETRACTED: {S.CORRECTED},
}


class TransitionError(ValueError):
    pass


def check_transition(
    current: S | str,
    target: S | str,
    actor: Actor,
    reason: str,
    evidence_count: int,
    verification_basis: str | None = None,
) -> None:
    current, target = S(current), S(target)
    if target not in TRANSITIONS[current]:
        raise TransitionError(f"Cannot move incident from '{current}' to '{target}'.")
    if not reason or not reason.strip():
        raise TransitionError("A reason is required for every state change.")
    if actor.kind != "human" or actor.role not in {Role.MODERATOR, Role.ADMIN}:
        raise TransitionError("Only a human moderator or admin can change incident state.")
    if target == S.VERIFIED:
        if evidence_count < 1:
            raise TransitionError("Verification needs at least one linked evidence item.")
        if not verification_basis or len(verification_basis.strip()) < 10:
            raise TransitionError(
                "Verification needs a written basis describing the human check performed."
            )
