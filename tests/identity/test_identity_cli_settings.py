"""The identity CLI, deployment names and probe script named by the runbook (ARBORA-IDENTITY-R015)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from arbora.identity import cli
from arbora.identity.deployment_settings import identity_deployment


@pytest.mark.spec("ARBORA-IDENTITY-R015")
def test_unknown_commands_print_usage_and_every_lifecycle_command_is_registered(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert set(cli.PENDING_COMMANDS) <= set(cli.COMMANDS)
    assert cli.main(["nonsense"]) == cli.USAGE_EXIT
    assert json.loads(capsys.readouterr().out)["status"] == "usage"
    assert cli.main([]) == cli.USAGE_EXIT


@pytest.mark.spec("ARBORA-IDENTITY-R015")
def test_deployment_names_are_read_afresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "ARBORA_IDENTITY_ISSUER",
        "ARBORA_IDENTITY_TENANT",
    ):
        monkeypatch.delenv(name, raising=False)
    assert identity_deployment().report() == {
        "ARBORA_IDENTITY_ISSUER": False,
        "ARBORA_IDENTITY_TENANT": False,
    }
    monkeypatch.setenv("ARBORA_IDENTITY_ISSUER", "https://issuer.test")
    monkeypatch.setenv("ARBORA_IDENTITY_TENANT", "t1")
    deployed = identity_deployment()
    assert (deployed.issuer, deployed.tenant) == ("https://issuer.test", "t1")


@pytest.mark.spec("ARBORA-IDENTITY-R015")
def test_probe_output_holds_only_statuses_and_refuses_an_unreachable_deployment(
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = Path(__file__).resolve().parents[2] / "scripts" / "identity_probe.py"
    spec = importlib.util.spec_from_file_location("identity_probe", path)
    assert spec is not None and spec.loader is not None
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    assert probe.main(["--base-url", "http://127.0.0.1:9"]) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and set(out["checks"].values()) == {False}
    assert probe.main(["--base-url", "http://x", "--protocol", "saml"]) == 2
