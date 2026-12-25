"""Each connector of an arbora-city run answers only to the key of that run (R019.27)."""

from __future__ import annotations

import json
from argparse import Namespace
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from scion_sdk.mcp.listener_key import LISTENER_KEY_SETTING

from arbora.deployment import arbora_city
from arbora.deployment.arbora_city_keys import ListenerKeys
from tests.deployment._arbora_city_support import healthy_probes
from tests.deployment.test_arbora_city_fixture_fleet import _args, engine

__all__ = ["engine"]

pytestmark = pytest.mark.spec("ARBORA-DEPLOY-R019.27")


class _Started:
    """What ``up`` gave to each process it started."""

    def __init__(self) -> None:
        self.launched: list[tuple[list[str], dict[str, str]]] = []
        self.ran: list[dict[str, str]] = []
        self.checked: list[dict[str, str]] = []

    def launch(self, command: Sequence[str], environment: Mapping[str, str]) -> int:
        self.launched.append((list(command), dict(environment)))
        return 1000 + len(self.launched)

    def run(self, _command: Sequence[str], environment: Mapping[str, str]) -> int:
        self.ran.append(dict(environment))
        return 0

    def keys(self) -> list[str]:
        return [env[LISTENER_KEY_SETTING] for _, env in self.launched[:-1]]


def _up(root: Path, engine: Any) -> tuple[_Started, dict[str, Any]]:
    started = _Started()
    healthy = healthy_probes().in_fixture_mode

    def in_fixture_mode(environment: Mapping[str, str]) -> frozenset[str]:
        started.checked.append(dict(environment))
        return healthy(environment)

    probes = healthy_probes(run=started.run, in_fixture_mode=in_fixture_mode)
    arguments: Namespace = _args(root)
    summary = arbora_city.up(
        arguments, engine, hold=False, launcher=started.launch, probes=probes
    )
    return started, summary


def test_arbora_finds_the_key_of_each_connector_under_the_setting_its_entry_names(
    tmp_path: Path, engine: Any
) -> None:
    started, _ = _up(tmp_path / "city", engine)
    config = json.loads((tmp_path / "city/config/mcp_config.json").read_text())
    entries = list(config["mcpServers"].values())
    keys = started.keys()
    assert len(set(keys)) == len(entries) == 35
    _, serving = started.launched[-1]
    for environment in (serving, *started.ran, *started.checked):
        named = [e["listener_key_ref"].removeprefix("env://") for e in entries]
        assert [environment[name] for name in named] == keys
        assert LISTENER_KEY_SETTING not in environment


def test_no_key_is_written_printed_or_part_of_a_command(
    tmp_path: Path, engine: Any, capfd: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "city"
    started, summary = _up(root, engine)
    files = [p.read_text(errors="replace") for p in root.rglob("*") if p.is_file()]
    commands = [" ".join(command) for command, _ in started.launched]
    shown = "\n".join([*files, *commands, json.dumps(summary), *capfd.readouterr()])
    assert files
    assert not [key for key in started.keys() if key in shown]


def test_a_connector_gets_no_key_but_its_own_and_a_new_run_has_new_ones() -> None:
    first, second = ListenerKeys(["a", "b"]), ListenerKeys(["a", "b"])
    assert list(first.for_connector("a")) == [LISTENER_KEY_SETTING]
    values = [*first.for_arbora().values(), *second.for_arbora().values()]
    assert len(set(values)) == 4
    assert not [value for value in values if value in repr(first) + repr(second)]
