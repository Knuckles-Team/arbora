"""The relay over the SDK channel client adapter (ARBORA-OPS-R946.2).

Needs the SDK release that ships ``scion_sdk.channel`` (SCION-CONNECTOR-CONTROL-R962.3).
"""

from __future__ import annotations

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.workspace_channels import SdkChannelRelay

pytestmark = pytest.mark.spec("ARBORA-OPS-R946.2")
fake = pytest.importorskip("scion_sdk.testing.channel_fake")


async def test_the_sdk_relay_opens_sends_and_resumes_through_the_adapter() -> None:
    connector = fake.FakeChannelConnector()
    relay = SdkChannelRelay(connector.transport)
    opened = await relay.open(
        kind="terminal",
        principal="principal-a",
        tenant="tenant-a",
        params={},
        resume=None,
    )
    assert opened.secret_bearing and opened.required_scope == "workspace.terminal"
    assert opened.max_message_bytes == 256
    assert await opened.channel.send("ls") == 1
    resumed = await relay.open(
        kind="terminal",
        principal="principal-a",
        tenant="tenant-a",
        params={},
        resume=(opened.channel.session_id, 0),
    )
    assert resumed.channel.session_id == opened.channel.session_id


async def test_an_undeclared_kind_refuses_with_the_sdk_code() -> None:
    relay = SdkChannelRelay(fake.FakeChannelConnector().transport)
    with pytest.raises(OperationRefused) as refused:
        await relay.open(
            kind="dap",
            principal="principal-a",
            tenant="tenant-a",
            params={},
            resume=None,
        )
    assert refused.value.code == "CHANNEL_KIND_UNKNOWN"
