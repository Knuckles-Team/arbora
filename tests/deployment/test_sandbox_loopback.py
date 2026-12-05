"""The sandbox refuses any listener that is not loopback (ARBORA-DEPLOY-R019.5)."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.deployment import sandbox, sandbox_run
from arbora.identity.sandbox_principal import SandboxPrincipalRefusal
from arbora.mcp_server import composition
from arbora.mcp_server.sandbox_cli import CompositionEngine
from tests.deployment._sandbox_support import healthy_probes

LISTENERS = ("engine", "serving", "webui")
WIDE = ["0.0.0.0", "::", "10.0.0.5", "192.168.1.9", "localhost", "example.test", ""]


@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
@pytest.mark.parametrize("address", WIDE)
@pytest.mark.parametrize("listener", LISTENERS)
def test_any_non_loopback_bind_refuses_before_a_process_starts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    listener: str,
    address: str,
) -> None:
    started: list[object] = []
    monkeypatch.setattr(sandbox, "resolve_engine", lambda *a, **k: "pinned")
    monkeypatch.setattr(
        composition,
        "ensure_local_engine",
        lambda config, attachments: started.append(config),
    )

    def launcher(command: Sequence[str], environment: Mapping[str, str]) -> int:
        started.append(command)
        return 1

    root = tmp_path / "sandbox"
    args = argparse.Namespace(
        root=str(root),
        principal="operator",
        second_tenant_principal=None,
        port=19200,
        serving_port=19201,
        webui_port=19202,
    )
    with pytest.raises(SandboxPrincipalRefusal) as refused:
        sandbox.up(
            args,
            CompositionEngine(),
            hold=False,
            launcher=launcher,
            listener_hosts={listener: address},
            probes=healthy_probes(),
        )
    assert refused.value.code == "SANDBOX_NOT_LOOPBACK"
    assert listener in str(refused.value)
    assert address in str(refused.value)
    assert started == []
    assert not root.exists()  # no store, state or run file


@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
def test_the_plan_accepts_both_loopback_forms_and_names_each_listener() -> None:
    plan = sandbox.bind_plan(
        {
            "engine": ("127.0.0.1", 1),
            "webui": ("::1", 2),
            "fixture-bank": ("127.0.0.1", 3),
        }
    )
    assert plan == {
        "engine": "127.0.0.1:1",
        "webui": "[::1]:2",
        "fixture-bank": "127.0.0.1:3",
    }
    with pytest.raises(SandboxPrincipalRefusal, match="fixture-bank") as refused:
        sandbox.bind_plan({"engine": ("127.0.0.1", 1), "fixture-bank": ("0.0.0.0", 3)})  # noqa: S104
    assert refused.value.code == "SANDBOX_NOT_LOOPBACK"


@pytest.mark.spec("ARBORA-DEPLOY-R019.5")
def test_the_sandbox_reads_no_setting_that_widens_a_bind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("ARBORA_HOST", "HOST", "ARBORA_BIND", "WEBUI_HOST"):
        monkeypatch.setenv(name, "0.0.0.0")  # noqa: S104
    monkeypatch.setattr(sandbox, "resolve_engine", lambda *a, **k: "pinned")
    monkeypatch.setattr(
        composition,
        "ensure_local_engine",
        lambda config, attachments: SimpleNamespace(address="127.0.0.1:19210"),
    )
    launched: list[Any] = []

    def launch(command: Sequence[str], environment: Mapping[str, str]) -> int:
        launched.append(command)
        return 7

    args = argparse.Namespace(
        root=str(tmp_path),
        principal="operator",
        second_tenant_principal=None,
        port=19210,
        serving_port=19211,
        webui_port=19212,
    )
    summary = sandbox.up(
        args,
        CompositionEngine(),
        hold=False,
        launcher=launch,
        probes=healthy_probes(),
    )
    assert summary["serving"].startswith("127.0.0.1:")
    assert summary["webui"].startswith("127.0.0.1:")
    assert "0.0.0.0" not in " ".join(map(" ".join, launched))  # noqa: S104
    assert (
        sandbox_run.SandboxRun.resume(tmp_path).state
        is sandbox_run.SandboxState.RUNNING
    )
