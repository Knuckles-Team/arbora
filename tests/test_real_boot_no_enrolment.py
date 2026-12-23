"""No door of a booted arbora lists or runs an enrolment of a second factor.

Arbora does not accept the engine's factor as a proof in this version, so it offers
nobody to enrol one (ARBORA-IDENTITY-R006.3).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from arbora.api.ops import identity_mfa
from tests.test_real_boot import (
    _booted_stack,
    _mcp_session,
    _structured,
    pytestmark,
)

__all__ = ["pytestmark"]

ENROLMENT = tuple(op.id for op in identity_mfa.operations())


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    with _booted_stack(extra_token_roles=("identity:self", "identity:admin")) as booted:
        yield booted


@pytest.mark.spec("ARBORA-IDENTITY-R006.3")
async def test_no_door_offers_an_enrolment(stack: dict[str, Any]) -> None:
    assert len(ENROLMENT) == 7
    api = f"{stack['base_url']}/api/v1"
    headers = {
        "Authorization": f"Bearer {stack['token']}",
        "Idempotency-Key": uuid.uuid4().hex,
    }
    listed = httpx.get(f"{api}/openapi.json", headers=headers, timeout=60)
    assert listed.status_code == 200 and "/ops/" in listed.text
    assert "identity.self.mfa" not in listed.text

    def post(op_id: str) -> tuple[int, str]:
        url = f"{api}/ops/{op_id}"
        answer = httpx.post(url, json={}, headers=headers, timeout=60)
        return answer.status_code, answer.text

    unknown = post("identity.self.no_such_operation")
    assert unknown[0] in {404, 405}
    for op_id in ENROLMENT:
        assert post(op_id) == unknown, "it answers as an operation that does not exist"

    for step in ("enroll", "confirm"):
        browser = f"{stack['base_url']}/auth/mfa/totp/{step}"
        assert httpx.post(browser, json={}, headers=headers).status_code in {404, 405}

    async with await _mcp_session(stack) as client:
        found = _structured(
            await client.call_tool("find", {"intent": "enroll an authenticator app"})
        )
        assert found["ok"] is True
        assert "identity.self.mfa" not in json.dumps(found["result"])
        for op_id in ENROLMENT:
            for tool in ("ask", "manage"):
                asked = _structured(
                    await client.call_tool(
                        tool, {"op": op_id, "params": {}}, raise_on_error=False
                    )
                )
                assert asked["ok"] is False, (tool, op_id, asked)
                assert asked["error"]["code"] == "UNKNOWN_OP", asked
