"""The host asks which operations the engine has; a person has no right to (ARBORA-OPS-R021.4.5.1.2.2)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.application import _application_error
from arbora.api.invoke.pipeline import OperationRefused
from arbora.mcp_server.served_engine import SessionRoutedClient


class _Connection:
    """One pooled client that keeps the operation names it was told, as the real one."""

    def __init__(self, fault: Exception | None = None) -> None:
        self.asked: list[str] = []
        self.fault = fault
        self.known = False
        self.claims: Any = None
        self.work_items = SimpleNamespace(submit=self._submit)

    async def supports(self, method: str) -> bool:
        if self.fault is not None:
            raise self.fault
        if not self.known:
            self.asked.append(self.claims["principal"])
            self.known = True
        return True

    async def _submit(self) -> str:
        return self.claims["principal"]


@pytest.fixture
def routed(monkeypatch: pytest.MonkeyPatch) -> Any:
    from contextlib import contextmanager

    from arbora.mcp_server import served_engine

    @contextmanager
    def scope(client: Any, claims: Any) -> Any:
        before, client.claims = client.claims, claims
        try:
            yield client
        finally:
            client.claims = before

    monkeypatch.setattr(served_engine, "client_scope", scope)

    def person(client: _Connection) -> SessionRoutedClient:
        view = SessionRoutedClient(SimpleNamespace(), "__control__")

        async def bound() -> Any:
            return client, served_engine._claims_context(_claims("person"))

        monkeypatch.setattr(view, "_bound", bound)
        monkeypatch.setattr(
            served_engine,
            "_session_context",
            lambda host: served_engine._claims_context(_claims(host)),
        )
        view.operations_session = lambda: "host"
        return view

    return person


def _claims(principal: str) -> dict[str, Any]:
    return {
        "principal": principal,
        "tenant": "t",
        "audience": "a",
        "agent_id": principal,
        "policy_version": "p",
    }


@pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.2")
async def test_the_host_asks_for_the_operations_once_per_connection(
    routed: Any,
) -> None:
    first, second = _Connection(), _Connection()
    assert await routed(first).work_items.submit() == "person"
    assert await routed(first).work_items.submit() == "person"
    assert first.asked == ["host"]
    assert await routed(second).work_items.submit() == "person"
    assert second.asked == ["host"]


@pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.2")
async def test_an_unread_operation_list_is_unavailable_and_not_a_missing_right(
    routed: Any,
) -> None:
    client = _Connection(PermissionError("health needs service:control"))
    with pytest.raises(OperationRefused) as refused:
        await routed(client).work_items.submit()
    assert refused.value.code == "UNAVAILABLE"
    response = _application_error("1", refused.value)
    assert response is not None and response.status_code == 503
