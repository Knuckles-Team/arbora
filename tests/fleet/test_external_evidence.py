"""A connector with stale release evidence is refused by its exact code beside a working external server.

ARBORA-FLEET-R101.13: the class never relaxes the connector's hard evidence, and a
failed check never moves the server to the external class.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from scion_sdk.runner.errors import ReleaseVerificationError

from arbora.core.settings import RuntimeConfig
from arbora.fleet.launch_gate import endpoint_digest
from arbora.fleet.server_class import ServerClass, policy_for
from arbora.fleet.server_registry import (
    RegistryRefused,
    ServerRegistration,
    ServerRegistry,
    ServerRegistryView,
    install_registry_view,
)
from arbora.fleet_tool_call import call_fleet_tool
from tests.fleet.external_support import FakeEngine, mcp_app, serve, tool_server
from tests.fleet.test_fleet_onboarding import eg  # noqa: F401
from tests.fleet.test_multiplexer_transports import _mux, transports  # noqa: F401
from tests.fleet.test_release_gate import (  # noqa: F401
    _edit_installed,
    _launch,
    _open,
    gate,
)

pytestmark = [
    pytest.mark.real_release_gate,
    pytest.mark.spec("ARBORA-FLEET-R101.13"),
]


@pytest.mark.parametrize(
    ("rewrite_record", "code"),
    [(False, "RELEASE_DIGEST_UNREPORTED"), (True, "RELEASE_DIGEST_MISMATCH")],
)
def test_stale_evidence_refuses_the_connector_by_code_and_never_makes_it_external(
    transports: Any,  # noqa: F811
    gate: Any,  # noqa: F811
    tmp_path: Path,
    rewrite_record: bool,
    code: str,
) -> None:
    _onboarding, site = gate
    view = ServerRegistryView()
    registry = ServerRegistry(FakeEngine(), view, config=RuntimeConfig())
    registry.load()
    install_registry_view(view)
    registry.register(
        ServerRegistration.model_validate(
            {
                "name": "fakeconn",
                "transport": "stdio",
                "command": "arbora",
                "kind": "connector",
            }
        ),
        actor="op",
    )
    pending = registry.get("fakeconn")
    assert pending is not None
    digest = endpoint_digest(pending)
    registry.approve_endpoint("fakeconn", digest=digest, actor="op")
    try:
        mux = _mux(tmp_path / "c.json")
        assert asyncio.run(_launch(mux)) is not None  # intact evidence: admitted
        _edit_installed(site, rewrite_record=rewrite_record)

        with pytest.raises(ReleaseVerificationError) as refusal:
            asyncio.run(_open(mux))
        assert refusal.value.code == code
        assert mux.transport.release_refusals == {"fakeconn": code}

        with pytest.raises(RegistryRefused) as conflict:
            registry.admit_external(
                "fakeconn", approved={}, effects={}, unattended=(), actor="op"
            )
        assert conflict.value.code == "SERVER_CLASS_CONFLICT"
        assert policy_for("fakeconn").server_class is ServerClass.CONNECTOR

        app = mcp_app(tool_server())
        with serve(app) as base:
            registry.register(
                ServerRegistration.model_validate(
                    {
                        "name": "ext",
                        "url": f"{base}/mcp",
                        "allowed_private_hosts": ("127.0.0.1",),
                    }
                ),
                actor="op",
            )
            registry.admit_external(
                "ext",
                approved={},
                effects={"echo": "read"},
                unattended=(),
                actor="op",
            )
            result = asyncio.run(
                call_fleet_tool(
                    read_only=False,
                    tool="echo",
                    server="ext",
                    params={"text": "beside"},
                    params_style="kwargs",
                    actor=SimpleNamespace(actor_id="p", tenant_id="t"),
                    config=RuntimeConfig(),
                )
            )
        assert "echo:beside" in str(result)
    finally:
        install_registry_view(None)
