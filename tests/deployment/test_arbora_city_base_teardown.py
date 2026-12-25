"""Base connectors start bounded and leave nothing behind (ARBORA-DEPLOY-R019.14, R019.16)."""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.deployment import arbora_city
from arbora.deployment.arbora_city_fleet import BaseEntry, load_arbora_city_profile
from arbora.deployment.arbora_city_packages import (
    PackagesRefused,
    PackagesUnavailable,
)
from arbora.deployment.arbora_city_run import RUN_STATE_FILE, ArboraCityRun
from arbora.deployment.arbora_city_run import ArboraCityState as S
from arbora.identity.arbora_city_principal import ArboraCityPrincipalRefusal
from arbora.mcp_server import composition
from arbora.mcp_server.arbora_city_cli import CompositionEngine
from tests.deployment._arbora_city_support import NOTHING_REMAINS, healthy_probes

NOTES = BaseEntry(
    server="notes-mcp",
    package="notes",
    version="1.2.3",
    start="notes.server:main",
    tools=("notes_read", "notes_write"),
    settings={"NOTES_ROOT": "{folder}", "NOTES_LABEL": "run={label}"},
    repositories=2,
    cleanup="notes.server:remove",
)


def _args(root: Path) -> argparse.Namespace:
    return argparse.Namespace(
        root=str(root),
        principal="operator",
        second_tenant_principal=None,
        port=19400,
        serving_port=19401,
        webui_port=19402,
    )


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> CompositionEngine:
    shipped = load_arbora_city_profile()
    profile = dataclasses.replace(
        shipped, connectors=shipped.connectors | {NOTES.server}, base=(NOTES,)
    )
    monkeypatch.setattr(arbora_city, "load_arbora_city_profile", lambda **_: profile)
    monkeypatch.setattr(arbora_city, "resolve_engine", lambda *a, **k: "pinned")
    monkeypatch.setattr(
        composition,
        "ensure_local_engine",
        lambda config, attachments: SimpleNamespace(address=f"127.0.0.1:{config.port}"),
    )
    monkeypatch.setattr(composition, "stand_down_engine", lambda *a: None)
    return CompositionEngine()


def _probes(tmp_path: Path, **overrides: Any) -> arbora_city.StackProbes:
    probes = healthy_probes()
    tools = {**probes.catalog_tools(""), NOTES.server: 2}
    fields = {
        "catalog_tools": lambda url: tools,
        "proven_releases": lambda url: frozenset(tools),
        "packages": lambda index: tmp_path,
    }
    return dataclasses.replace(probes, **{**fields, **overrides})


def _up(root: Path, engine: CompositionEngine, **given: Any) -> dict[str, Any]:
    given = {"launcher": lambda *_: 7, "probes": _probes(root.parent), **given}
    return arbora_city.up(_args(root), engine, hold=False, **given)


@pytest.mark.spec("ARBORA-DEPLOY-R019.14")
def test_a_base_child_gets_no_credential_of_the_person(
    tmp_path: Path, engine: CompositionEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (
        "XDG_DATA_HOME",
        "KUBECONFIG",
        "SSH_AUTH_SOCK",
        "GITHUB_TOKEN",
        "DOCKER_HOST",
    ):
        monkeypatch.setenv(name, "/the/persons/own")
    launched: list[tuple[list[str], dict[str, str]]] = []

    def launcher(command: Sequence[str], environment: Mapping[str, str]) -> int:
        launched.append((list(command), arbora_city.child_environment(environment)))
        return 7

    root = tmp_path / "arbora-city"
    summary = _up(root, engine, launcher=launcher)
    [(command, environment)] = [
        item for item in launched if "notes.server:main" in item[0]
    ]
    files = root / "base" / "notes-mcp" / "files"
    home = root / "base" / "notes-mcp" / "home"
    assert environment["HOME"] == str(home) and environment["NOTES_ROOT"] == str(files)
    assert environment["MCP_ENABLED_TOOLS"] == "notes_read,notes_write"
    assert environment["PYTHONPATH"] == str(tmp_path)
    assert "/the/persons/own" not in environment.values()
    assert command[command.index("--host") + 1] == "127.0.0.1"
    for folder in (files, home):
        assert folder.stat().st_mode & 0o777 == 0o700
    for number in (1, 2):
        log = ["git", "-C", str(files / f"demo-{number}"), "log", "--format=%an"]
        done = subprocess.run(log, capture_output=True, text=True, check=True)
        assert done.stdout.strip() == "arbora-city"
        remotes = [*log[:3], "remote"]
        assert subprocess.run(remotes, capture_output=True, check=True).stdout == b""
    # The serving process never gets the packages of the connectors.
    assert "NOTES_ROOT" not in launched[-1][1]
    assert summary["health"]["fleet"]["origins"]["notes-mcp"] == "base"
    assert summary["health"]["fleet"]["fixture_only"] is False
    config = json.loads((root / "config" / "mcp_config.json").read_text())
    assert "notes-mcp" in config["mcpServers"] and len(config["mcpServers"]) == 36


@pytest.mark.spec("ARBORA-DEPLOY-R019.16")
def test_down_cleans_by_the_label_of_the_run_and_keeps_the_record_until_done(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    root = tmp_path / "arbora-city"
    _up(root, engine)
    record = json.loads((root / arbora_city.STATE_FILE).read_text())
    ran: list[tuple[list[str], dict[str, str]]] = []
    answers = iter([1, 0])

    def cleanup(command: Sequence[str], environment: Mapping[str, str]) -> int:
        ran.append((list(command), dict(environment)))
        return next(answers)

    ending: dict[str, Any] = {
        "terminate": lambda pid: None,
        "proof": NOTHING_REMAINS,
        "cleanup": cleanup,
    }
    with pytest.raises(ArboraCityPrincipalRefusal) as left:
        arbora_city.down(_args(root), engine, **ending)
    label = record["cleanup"][0]["label"]
    assert left.value.code == "ARBORA_CITY_TEARDOWN_INCOMPLETE"
    assert label in str(left.value) and "notes-mcp" in str(left.value)
    assert ArboraCityRun.resume(root).state is S.FAILED
    assert (root / arbora_city.STATE_FILE).exists() and (root / "base").is_dir()

    assert arbora_city.down(_args(root), engine, **ending)
    assert ran[0] == ran[1] and ran[0][0][-1] == "notes.server:remove"
    assert ran[0][1]["NOTES_LABEL"] == f"run={label}"
    assert not (root / "base").exists()
    assert not (root / arbora_city.STATE_FILE).exists()


@pytest.mark.spec("ARBORA-DEPLOY-R019.16")
@pytest.mark.parametrize("state", [S.STARTING, S.RUNNING, S.STOPPING, S.FAILED])
def test_a_killed_run_is_cleaned_by_the_next_up_and_nothing_else_is_touched(
    tmp_path: Path, engine: CompositionEngine, state: S
) -> None:
    root = tmp_path / "arbora-city"
    _up(root, engine)
    path = root / arbora_city.STATE_FILE
    record = json.loads(path.read_text())
    first_label, store = record["cleanup"][0]["label"], Path(record["store"])
    # The holder was killed: its number now belongs to another process, and so does the
    # number of one connector, while the process of the serving arbora still runs.
    record["started"][str(record["pid"])] = "1"
    record["processes"] = [os.getpid(), 4242]
    record["started"] |= {str(os.getpid()): "1", "4242": ""}
    path.write_text(json.dumps(record))
    (root / RUN_STATE_FILE).write_text(json.dumps({"state": state.value}))

    stopped: list[int] = []
    cleaned: list[str] = []

    def cleanup(command: Sequence[str], environment: Mapping[str, str]) -> int:
        cleaned.append(environment["NOTES_LABEL"])
        return 0

    _up(
        root,
        engine,
        ending=arbora_city.Ending(stopped.append, NOTHING_REMAINS, cleanup),
    )
    assert stopped == [4242]
    assert cleaned == [f"run={first_label}"] and not store.exists()
    assert ArboraCityRun.resume(root).state is S.RUNNING
    again = json.loads(path.read_text())["cleanup"][0]["label"]
    assert again != first_label


@pytest.mark.spec("ARBORA-DEPLOY-R019.16")
def test_a_live_run_is_never_cleaned(tmp_path: Path, engine: CompositionEngine) -> None:
    root = tmp_path / "arbora-city"
    _up(root, engine)
    with pytest.raises(ArboraCityPrincipalRefusal, match="already up"):
        _up(root, engine)
    assert ArboraCityRun.resume(root).state is S.RUNNING


@pytest.mark.spec("ARBORA-DEPLOY-R019.15")
def test_without_an_index_the_run_starts_without_base_connectors_and_says_so(
    tmp_path: Path, engine: CompositionEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_network(index: str | None) -> Path:
        raise PackagesUnavailable("notes 1.2.3: ConnectError")

    summary = _up(tmp_path / "a", engine, probes=_probes(tmp_path, packages=no_network))
    assert "notes-mcp" not in summary["fleet"] and len(summary["fleet"]) == 35
    err = capsys.readouterr().err
    assert "ARBORA_CITY_PACKAGES_UNAVAILABLE" in err
    assert "starting without notes-mcp" in err

    def another_digest(index: str | None) -> Path:
        raise PackagesRefused("notes 1.2.3 has another digest")

    with pytest.raises(ArboraCityPrincipalRefusal) as refused:
        _up(tmp_path / "b", engine, probes=_probes(tmp_path, packages=another_digest))
    assert refused.value.code == "ARBORA_CITY_PACKAGES_REFUSED"
    assert not (tmp_path / "b").exists()


@pytest.mark.spec("ARBORA-DEPLOY-R019.14")
def test_a_base_connector_that_does_not_listen_or_serve_refuses_and_is_named(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    fixtures = healthy_probes().catalog_tools
    with pytest.raises(ArboraCityPrincipalRefusal, match=r"notes-mcp \(missing\)"):
        _up(tmp_path / "a", engine, probes=_probes(tmp_path, catalog_tools=fixtures))
    with pytest.raises(ArboraCityPrincipalRefusal, match=r"notes-mcp \(down\)"):
        ports: list[int] = []

        def listening(port: int) -> bool:
            ports.append(port)
            return len(set(ports)) != 36  # the 35 fixtures answer, the next does not

        _up(tmp_path / "b", engine, probes=_probes(tmp_path, listening=listening))
