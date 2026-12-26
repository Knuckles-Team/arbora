"""The routes of the A2A door on the served MCP application."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.a2a import mcp as a2a_mcp
from arbora.a2a.service import A2AService
from arbora.core.settings import RuntimeConfig


class _Mcp:
    def __init__(self) -> None:
        self.tools: dict[str, Any] = {}
        self.routes: dict[tuple[str, tuple[str, ...]], Any] = {}

    def tool(self, *, name: str, **_kwargs: Any) -> Any:
        def decorate(function: Any) -> Any:
            self.tools[name] = function
            return function

        return decorate

    def custom_route(self, path: str, *, methods: list[str]) -> Any:
        def decorate(function: Any) -> Any:
            self.routes[(path, tuple(methods))] = function
            return function

        return decorate


@pytest.mark.spec("ARBORA-A2A-R042.1")
def test_the_door_has_one_address_and_its_card_and_adds_no_tool() -> None:
    from tests.a2a._door import SignedIn, door_services
    from tests.a2a.test_application import Authority, Router

    service = A2AService(authority=Authority(), router=Router(), config=RuntimeConfig())
    mcp = _Mcp()
    who: Any = SignedIn()
    a2a_mcp.register_a2a_routes(
        mcp,
        service=service,
        operation_services=door_services(service)[0],
        operation_authenticator=who,
    )
    assert set(mcp.routes) == {
        ("/.well-known/agent-card.json", ("GET",)),
        # The card next to the endpoint it names.
        ("/a2a/.well-known/agent-card.json", ("GET",)),
        ("/a2a", ("POST",)),
    }
    assert mcp.tools == {}
