"""Definitions are read from a pack the SDK built (ARBORA-FLEET-R002.3, R002.5).

The pack is captured from a served MCP connector by ``scion_sdk``; the reader takes the
tool body the SDK publishes (``input_schema`` and the ``Version:`` line of
``SCION-CONNECTOR-CONTROL-R014.3``), not a shape of its own.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastmcp import FastMCP
from scion_sdk.artifacts.pack import build_content_pack
from scion_sdk.artifacts.tools import ToolArtifactKind
from scion_sdk.mcp.versioning import tool_version
from scion_sdk.ports.session import TransportEndpoint
from scion_sdk.transports.mcp import McpTransport

from arbora.api.domain.fleet.definitions import DefinitionRefused
from arbora.fleet.definition_admission import definitions_from_pack


def _pack(connector: FastMCP[Any]) -> Any:
    async def build() -> Any:
        endpoint = TransportEndpoint(in_process=connector)
        async with McpTransport().session(endpoint) as session:
            return await build_content_pack(
                session, connector="probe", kinds=(ToolArtifactKind(),)
            )

    return asyncio.run(build())


@pytest.mark.spec("ARBORA-FLEET-R002.3")
def test_a_versioned_sdk_tool_is_admitted_with_its_schema_and_version() -> None:
    server: FastMCP[Any] = FastMCP("probe")

    @server.tool()
    @tool_version("1.2.3")
    async def echo(text: str) -> str:
        """Return the text."""
        return text

    found = definitions_from_pack("probe", _pack(server))
    definition = found["tool:probe/echo"]
    assert definition.version == "1.2.3"
    assert definition.input_schema["properties"] == {"text": {"type": "string"}}
    assert definition.input_schema["required"] == ["text"]


@pytest.mark.spec("ARBORA-FLEET-R002.6")
def test_an_sdk_tool_that_declares_no_version_is_refused() -> None:
    server: FastMCP[Any] = FastMCP("probe")

    @server.tool()
    async def echo(text: str) -> str:
        """Return the text."""
        return text

    with pytest.raises(DefinitionRefused) as raised:
        definitions_from_pack("probe", _pack(server))
    assert raised.value.code == "DEFINITION_VERSION_REQUIRED"


@pytest.mark.spec("ARBORA-FLEET-R002.10")
def test_an_entry_without_a_version_takes_the_version_of_its_release() -> None:
    server: FastMCP[Any] = FastMCP("probe")

    @server.tool()
    async def echo(text: str) -> str:
        """Return the text."""
        return text

    @server.tool()
    @tool_version("1.2.3")
    async def stamped(text: str) -> str:
        """Return the text."""
        return text

    found = definitions_from_pack("probe", _pack(server), release="0.4.2rc1")
    own, taken = found["tool:probe/stamped"], found["tool:probe/echo"]
    assert (own.version, own.version_source) == ("1.2.3", "declared")
    assert (taken.version, taken.version_source) == ("0.4.2", "release")
