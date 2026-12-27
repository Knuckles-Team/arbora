"""People of a provider call connectors by the rights in the store (ARBORA-FLEET-R021.3).

The provider's tokens name no right of arbora, as an installation after ``docs/identity.md``
has them. The same person asks at the MCP door, the HTTP door and through the page.
"""

from __future__ import annotations

import asyncio
import secrets
from typing import Any

import httpx
import pytest

from tests.identity.test_host_commands_real_boot import run_command
from tests.identity.test_provider_sign_in_real_boot import call, enter, installation
from tests.test_real_boot import (
    CONNECTOR,
    HEAVY_BOOT_TEST_TIMEOUT_S,
    _mcp_session,
    _structured,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-FLEET-R021.3"),
]
BASIC = {"groups": ["staff"]}
#: The same person through a client whose tokens name one right only.
CUT = {**BASIC, "scope": "kg:read"}
READ = {"server": CONNECTOR, "tool": "echo", "arguments": {"text": "boot"}}
WRITE = {
    "server": CONNECTOR,
    "tool": "send_message",
    "arguments": {"chat_url": "chat-1", "text": "boot"},
}


def _over_mcp(stack: dict[str, Any], token: str, params: dict[str, Any]) -> Any:
    async def ask() -> Any:
        async with await _mcp_session({**stack, "token": token}) as client:
            asked = {"op": "fleet.call", "params": params}
            return _structured(await client.call_tool("act", asked))

    return asyncio.run(ask())


def _over_http(
    stack: dict[str, Any], token: str, params: dict[str, Any]
) -> tuple[int, Any]:
    answer = httpx.post(
        f"{stack['base_url']}/api/v1/ops/fleet.call",
        json=params,
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": secrets.token_hex(8),
        },
        timeout=60,
    )
    return answer.status_code, answer.json()


def _the_basic_role_works(
    stack: dict[str, Any], provider: Any, browser: Any
) -> dict[str, Any]:
    ada, token = enter(provider, browser, "ada", **BASIC), provider._token("ada", BASIC)
    return {
        "mcp": _over_mcp(stack, token, READ),
        "mcp write": _over_mcp(stack, token, WRITE),
        "http": _over_http(stack, token, READ),
        "http write": _over_http(stack, token, WRITE),
        "page": call(ada, "fleet.call", READ),
        "page write": call(ada, "fleet.call", WRITE),
    }


def _a_cut_token_is_refused(
    stack: dict[str, Any], provider: Any, browser: Any
) -> list[Any]:
    ada, token = enter(provider, browser, "ada", **CUT), provider._token("ada", CUT)
    http, page = _over_http(stack, token, READ), call(ada, "fleet.call", READ)
    assert (http[0], page[0]) == (403, 403), (http, page)
    return [_over_mcp(stack, token, READ), http[1], page[1]]


def test_a_person_calls_a_connector_by_the_rights_in_the_store() -> None:
    settings: dict[str, Any] = {
        "ARBORA_REQUIRED_CLAIM": "groups=staff",
        "ARBORA_EDITOR_CLAIM": "groups=writers",
    }
    with installation(**settings) as (stack, env, provider, browser):
        code, out = run_command(env, "setup")
        assert code == 0, out
        seen = _the_basic_role_works(stack, provider, browser)
        assert seen["mcp"]["ok"] is True, seen["mcp"]
        assert "echo:boot" in str(seen["mcp"]["result"])
        for way in ("http", "page"):
            status, answer = seen[way]
            assert (status, "echo:boot" in str(answer)) == (200, True), (way, answer)
        assert "plan" in seen["mcp write"]["meta"], str(seen["mcp write"]["error"])
        assert seen["mcp write"]["meta"]["plan"]["op"] == "fleet.call"
        assert (seen["http write"][0], seen["page write"][0]) == (428, 428), seen

        for refused in _a_cut_token_is_refused(stack, provider, browser):
            error = refused["error"]
            assert error["code"] == "SCOPE_REQUIRED", refused
            assert error["retryable"] is False
            assert "mcp:delegate" in error["details"]["missing_scopes"]
