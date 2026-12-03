"""The sandbox binds loopback only (ARBORA-DEPLOY-R019.5)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import pytest

from arbora.deployment import sandbox
from arbora.identity.sandbox_principal import SandboxPrincipalRefusal


@pytest.mark.parametrize(
    "address",
    ["0.0.0.0:8080", "192.0.2.7:9000", "localhost:9", ":::8080", "10.1.1.1:1"],
)
@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
def test_any_non_loopback_bind_refuses_before_a_process_starts(
    address: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(SandboxPrincipalRefusal) as refused:
        sandbox.bind_plan({"engine": "127.0.0.1:1100", "webui": address})
    assert refused.value.code == "SANDBOX_NOT_LOOPBACK"
    assert "webui" in str(refused.value) and address in str(refused.value)

    # The loopback forms both pass.
    plan = sandbox.bind_plan({"a": "127.0.0.1:1", "b": "[::1]:2"})
    assert set(plan) == {"a", "b"}

    # `up` plans every bind before it starts the engine or any process.
    started: list[object] = []

    class Engine:
        def ensure(self, *a: Any, **k: Any) -> Any:
            started.append("engine")
            raise AssertionError("no engine may start")

        def stand_down(self, address: str) -> None: ...

    monkeypatch.setattr(sandbox, "resolve_engine", lambda *a, **k: "pinned")
    monkeypatch.setattr(
        sandbox,
        "render_sandbox",
        lambda **kw: {
            "environment": {},
            "listeners": {"engine": "127.0.0.1:1", "webui": address},
            "co_services": [],
        },
    )

    def launch(*_: object) -> int:
        started.append("process")
        return 1

    args = argparse.Namespace(
        root=str(tmp_path),
        principal="operator",
        second_tenant_principal=None,
        port=19200,
        serving_port=19201,
        webui_port=19202,
    )
    with pytest.raises(SandboxPrincipalRefusal) as up_refused:
        sandbox.up(
            args,
            Engine(),
            hold=False,
            seams=sandbox.Seams(launcher=launch),
        )
    assert up_refused.value.code == "SANDBOX_NOT_LOOPBACK"
    assert started == []


@pytest.mark.real_boot
@pytest.mark.timeout(600)
@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="reads the sockets from /proc"
)
@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
def test_every_listener_of_a_running_sandbox_is_loopback(tmp_path: Path) -> None:
    from tests.deployment.sandbox_stack import booted_sandbox, descendants, listeners

    with booted_sandbox(tmp_path / "sandbox", sandbox._free_port()) as (
        holder,
        summary,
    ):
        sockets = listeners(descendants(holder.pid))
        ports = {port for _, port, _ in sockets}
        assert int(str(summary["address"]).rsplit(":", 1)[1]) in ports
        assert int(str(summary["serving"]).rsplit(":", 1)[1]) in ports
        assert sockets
        for address, port, pid in sockets:
            assert address in {"127.0.0.1", "::1"}, (address, port, pid)
