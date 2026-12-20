"""The engine principal a run's delegation names (ARBORA-IDENTITY-R026.9)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.engine_principal import PRINCIPAL_UNKNOWN, EnginePrincipals
from arbora.core.a2a_errors import A2ADelegationUnavailable

LINKED = {"outcome": "ok", "principal_id": "usr:0b1f"}
DENIED = {"outcome": "bad"}


class _Broker:
    """An identity broker: a linked subject answers its one id, others are refused."""

    def __init__(self, linked: dict[str, str]) -> None:
        self.linked = linked
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, op: Any) -> Any:
        self.calls.append(dict(op))
        subject = op["request"]["subject"]
        if subject in self.linked:
            return {"outcome": "ok", "principal_id": self.linked[subject]}
        return DENIED


def _session(subject: str, *, expires: float | None, ref: str = "s1") -> Any:
    actor = SimpleNamespace(
        actor_id=subject,
        roles=("reader",),
        groups=(),
        session_ref=ref,
        credential_expires_at=expires,
    )
    return SimpleNamespace(actor=actor, tenant="acme")


class _Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
async def test_a_linked_subject_gets_the_same_engine_id_with_one_login_per_token() -> (
    None
):
    """The engine id, never the subject, comes back; a token logs in once."""
    broker = _Broker({"alice@idp": "usr:0b1f"})
    principals = EnginePrincipals(broker, idp_id="idp", clock=_Clock(100.0))
    session = _session("alice@idp", expires=500.0)

    first = await principals.resolve(session)
    second = await principals.resolve(session)

    assert first == second == "usr:0b1f"
    assert first != "alice@idp"
    assert len(broker.calls) == 1
    assert broker.calls[0]["request"]["idp_id"] == "idp"
    assert broker.calls[0]["request"]["claims"] == {"roles": ["reader"]}

    await principals.resolve(_session("alice@idp", expires=500.0, ref="s2"))
    assert len(broker.calls) == 2


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
async def test_an_unlinked_subject_the_engine_refuses_fails_closed() -> None:
    """An unknown caller is refused with a coded error and nothing is kept."""
    broker = _Broker({})
    principals = EnginePrincipals(broker, idp_id="idp", clock=_Clock(100.0))

    with pytest.raises(A2ADelegationUnavailable) as refused:
        await principals.resolve(_session("mallory@idp", expires=500.0))

    assert refused.value.reason == PRINCIPAL_UNKNOWN
    with pytest.raises(A2ADelegationUnavailable):
        await principals.resolve(_session("mallory@idp", expires=500.0))
    assert len(broker.calls) == 2


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
async def test_the_held_principal_expires_with_the_token() -> None:
    """Past the token's expiry the engine is asked again; no expiry holds nothing."""
    clock = _Clock(100.0)
    broker = _Broker({"alice@idp": "usr:0b1f"})
    principals = EnginePrincipals(broker, idp_id="idp", clock=clock)
    session = _session("alice@idp", expires=200.0)

    await principals.resolve(session)
    clock.now = 199.0
    await principals.resolve(session)
    assert len(broker.calls) == 1
    clock.now = 200.0
    await principals.resolve(session)
    assert len(broker.calls) == 2

    open_ended = _session("alice@idp", expires=None, ref="s9")
    await principals.resolve(open_ended)
    await principals.resolve(open_ended)
    assert len(broker.calls) == 4
