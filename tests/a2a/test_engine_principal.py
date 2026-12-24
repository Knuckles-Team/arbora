"""The engine principal a run's delegation names (ARBORA-IDENTITY-R026.9)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.engine_principal import PRINCIPAL_UNKNOWN, EnginePrincipals
from arbora.core.a2a_errors import A2ADelegationUnavailable
from arbora.security.people import PersonRefused


def _session(subject: str, person_id: str = "") -> Any:
    actor = SimpleNamespace(actor_id=subject, person_id=person_id)
    return SimpleNamespace(actor=actor, tenant="acme")


class _Links:
    def __init__(self, **linked: str) -> None:
        self.linked = linked
        self.asked: list[str] = []

    async def __call__(self, subject: str) -> str | None:
        self.asked.append(subject)
        return self.linked.get(subject)


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
async def test_a_person_is_the_id_that_the_door_gave_and_nobody_is_asked() -> None:
    links = _Links()
    principals = EnginePrincipals(links)
    assert await principals.resolve(_session("usr:0b1f", "usr:0b1f")) == "usr:0b1f"
    assert links.asked == []


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
async def test_a_service_needs_an_existing_link() -> None:
    principals = EnginePrincipals(_Links(reports="usr:77"))
    assert await principals.resolve(_session("reports")) == "usr:77"
    with pytest.raises(A2ADelegationUnavailable) as refused:
        await principals.resolve(_session("mallory"))
    assert refused.value.reason == PRINCIPAL_UNKNOWN


@pytest.mark.spec("ARBORA-IDENTITY-R026.9")
async def test_an_engine_that_does_not_answer_refuses_with_its_code() -> None:
    async def down(_subject: str) -> str | None:
        raise PersonRefused("IDENTITY_UNAVAILABLE")

    with pytest.raises(A2ADelegationUnavailable) as refused:
        await EnginePrincipals(down).resolve(_session("reports"))
    assert refused.value.reason == "IDENTITY_UNAVAILABLE"
