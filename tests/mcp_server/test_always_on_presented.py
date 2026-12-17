"""The door presents the always-on set first (ARBORA-HARNESS-PLUGINS-R022.3)."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastmcp import Client, FastMCP

from arbora.api.mcp.descriptions import INSTRUCTIONS_MAX_CHARS, instructions
from arbora.api.mcp.resources import register_resources
from arbora.core import always_on


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R022.3")
def test_instructions_name_the_set_within_the_bound_and_the_resource_serves_it() -> (
    None
):
    text = instructions("sha256:" + "0" * 64)
    assert len(text) <= INSTRUCTIONS_MAX_CHARS
    for name in always_on.names():
        assert name in text
    assert text.index("using-arbora") < text.index("registry_digest=")

    mcp = FastMCP("probe")
    register_resources(mcp, object(), lambda: None, None)

    async def read() -> list[dict[str, str]]:
        async with Client(mcp) as client:
            body = await client.read_resource("arbora://always-on")
            return json.loads(body[0].text)

    served = asyncio.run(read())
    assert {e["name"] for e in served} == set(always_on.names())
    assert all(e["repository"] and e["why"] for e in served)
