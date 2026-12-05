"""A reachable server is served whether or not its pack was admitted.

ARBORA-FLEET-R096: tool serving and ontology admission are independent. The
rejection code the engine gave is the server's pack status, never hidden.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from arbora.fleet.catalog_composition import rejection_codes
from arbora.fleet.catalog_sources import CombinedFleetSource

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-FLEET-R096")]


def _source(probe):
    async def verified():
        return SimpleNamespace(servers=())

    async def live():
        return probe

    async def sdk():
        return ()

    return CombinedFleetSource(verified=verified, live=live, sdk=sdk)


def _info(*names, error=None):
    info = {"tools": [{"name": n, "inputSchema": {"type": "object"}} for n in names]}
    if error:
        info["error"] = error
    return info


async def test_probed_server_without_a_pack_is_served_under_caller_credentials() -> (
    None
):
    source = _source({"keycloak-mcp": _info("list_realms", "delete_realm")})
    items = await source()
    tools = {i.name: i for i in items if i.kind == "tool"}
    assert set(tools) == {"list_realms", "delete_realm"}
    for item in tools.values():
        assert item.credential_mode == "delegated"
        assert item.subject_id is None
        assert item.executor_scopes == frozenset()
        assert item.effect_override is None
    assert source.unadmitted_served == frozenset({"keycloak-mcp"})


async def test_unreachable_server_is_not_served() -> None:
    source = _source({"down": _info("a", error="refused"), "empty": {}})
    assert await source() == ()
    assert source.unadmitted_served == frozenset()


def test_rejection_code_is_the_engines_own_or_the_exception_type() -> None:
    codes = rejection_codes(
        {
            "a": "OnboardingStepRefused: ConnectorPack import of 'a' was rejected: ONTOLOGY_ORPHAN::1 class",
            "b": "ValidationError: 1 validation error for tagged-union",
            "c": "something odd",
        }
    )
    assert codes == {"a": "ONTOLOGY_ORPHAN", "b": "ValidationError", "c": "UNKNOWN"}
