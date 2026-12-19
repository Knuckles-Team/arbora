"""Fixtures shared by the A2A tests."""

from __future__ import annotations

import pytest

from tests.a2a._agent_run_delegation import LinkedPrincipals


@pytest.fixture
def linked_subjects(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every verified subject is a linked engine user, as on a deployment with an IdP.

    A run is refused ``PRINCIPAL_UNKNOWN`` when no IdP maps its subject to an engine
    principal (ARBORA-IDENTITY-R026.9); a test that serves a whole app over a fake engine
    names this fixture to stand in for the IdP and the identity broker.
    """
    from arbora.a2a.authority import WorkItemA2AAuthority

    original = WorkItemA2AAuthority.__init__

    def init(self: WorkItemA2AAuthority, *args: object, **kwargs: object) -> None:
        if kwargs.get("principals") is None:
            kwargs["principals"] = LinkedPrincipals()
        original(self, *args, **kwargs)

    monkeypatch.setattr(WorkItemA2AAuthority, "__init__", init)
