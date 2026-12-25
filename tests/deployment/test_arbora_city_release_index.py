"""Only arbora-city may read releases from a loopback index (ARBORA-DEPLOY-R019.13)."""

from __future__ import annotations

import argparse
import ast
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.access.action_policy import ActionPolicies
from arbora.deployment import arbora_city, production_ops
from arbora.fleet import onboarding, onboarding_capture, onboarding_service
from arbora.fleet.release_record import (
    PACKAGE_INDEX,
    PackageIndex,
    ReleaseRecordRefused,
)
from arbora.identity.arbora_city_principal import ArboraCityPrincipalRefusal
from arbora.mcp_server.arbora_city_cli import CompositionEngine
from tests.deployment._arbora_city_support import healthy_probes

LOCAL = "http://127.0.0.1:8099/pypi"
REMOTE = ["http://example.test/pypi", "https://example.test/pypi", "http://10.0.0.5/p"]
pytestmark = pytest.mark.spec("ARBORA-DEPLOY-R019.13")


def _arguments(root: Path, index: str | None) -> argparse.Namespace:
    argv = ["--root", str(root), "up", "--port", "19300", "--serving-port", "19301"]
    argv += ["--webui-port", "19302"]
    return arbora_city._arguments([*argv, "--release-index", index] if index else argv)


@pytest.mark.parametrize("index", [LOCAL, None])
def test_up_hands_the_index_only_to_the_fleet_onboarding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, index: str | None
) -> None:
    ran: list[list[str]] = []
    children: list[dict[str, str]] = []

    def launcher(_command: Any, environment: Any) -> int:
        children.append(dict(environment))
        return 1000 + len(children)

    def run(command: Any, _environment: Any) -> int:
        ran.append(list(command))
        return 0

    monkeypatch.setattr(arbora_city, "resolve_engine", lambda *a, **k: "pinned")
    engine = SimpleNamespace(
        ensure=lambda *a, **k: SimpleNamespace(address="127.0.0.1:19300"),
        stand_down=lambda address: None,
    )
    arbora_city.up(
        _arguments(tmp_path / "arbora-city", index),
        engine,
        hold=False,
        launcher=launcher,
        probes=healthy_probes(run=run),
    )

    flags = ["--arbora-city-release-index", LOCAL] if index else []
    assert ran[0][4] == "provision-semantic-content" and LOCAL not in ran[0]
    assert ran[1][4] == "onboard-fleet" and ran[1][7:] == ["--arbora-city", *flags]
    # No child reads the address from its environment.
    assert children and not any(LOCAL in env.values() for env in children)


@pytest.mark.parametrize("index", REMOTE)
def test_an_index_off_loopback_refuses_before_a_process_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, index: str
) -> None:
    started: list[object] = []

    def launch(*call: object) -> int:
        started.append(call)
        return 1

    monkeypatch.setattr(arbora_city, "resolve_engine", lambda *a, **k: "pinned")
    with pytest.raises(ArboraCityPrincipalRefusal, match="ARBORA_CITY_NOT_LOOPBACK"):
        arbora_city.up(
            _arguments(tmp_path / "arbora-city", index),
            CompositionEngine(),
            hold=False,
            launcher=launch,
            probes=healthy_probes(),
        )
    assert started == [] and not (tmp_path / "arbora-city").exists()
    with pytest.raises(ReleaseRecordRefused, match="RELEASE_INDEX_NOT_LOOPBACK"):
        PackageIndex.on_loopback(index)


def _onboard(monkeypatch: pytest.MonkeyPatch, *argv: str) -> PackageIndex:
    """The index of the recorder that one ``onboard-fleet`` command line builds."""
    built: list[Any] = []

    async def one_pass(pass_: Any, _endpoints: Any, **_kwargs: Any) -> Any:
        built.append(pass_.release_recorder)
        return SimpleNamespace(failed={}, as_dict=lambda **_kw: {})

    class Host:
        @contextmanager
        def open(self) -> Iterator[tuple[Any, Any]]:
            compute = SimpleNamespace(
                for_graph=lambda _graph: SimpleNamespace(async_client=None)
            )
            session = SimpleNamespace(actor=None, graph="tenant-one")
            yield session, SimpleNamespace(graph_compute=compute)

        def renewer(self, session: Any) -> Callable[[], Any]:
            return lambda: session

        def action_policies(self, session: Any, engine: Any) -> ActionPolicies:
            return ActionPolicies()

    monkeypatch.setattr(onboarding, "onboard_fleet", one_pass)
    monkeypatch.setattr(
        onboarding_capture, "configured_fleet_endpoints", lambda **_kwargs: ()
    )
    monkeypatch.setattr(onboarding_capture, "self_served_connectors", lambda: ())
    args = production_ops._parser().parse_args(["onboard-fleet", *argv])
    production_ops._run(args, Host())
    return built[0].index


def test_production_onboarding_keeps_the_public_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("ARBORA_RELEASE_INDEX", "PIP_INDEX_URL", "UV_INDEX_URL"):
        monkeypatch.setenv(name, LOCAL)
    assert _onboard(monkeypatch).base_url == PACKAGE_INDEX
    assert _onboard(monkeypatch, "--arbora-city").base_url == PACKAGE_INDEX
    local = _onboard(monkeypatch, "--arbora-city", "--arbora-city-release-index", LOCAL)
    assert local.base_url == LOCAL
    # Outside the arbora-city profile the address refuses.
    with pytest.raises(production_ops.ProductionOperationError, match="--arbora-city"):
        _onboard(monkeypatch, "--arbora-city-release-index", LOCAL)


def test_the_serving_process_builds_its_recorder_with_no_index() -> None:
    """The background onboarding takes no address, so the default holds: the public index."""
    tree = ast.parse(Path(onboarding_service.__file__).read_text(encoding="utf-8"))
    recorders = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "ReleaseRecorder"
    ]
    assert recorders and all(not (c.args or c.keywords) for c in recorders)
    assert PackageIndex().base_url == PACKAGE_INDEX == "https://pypi.org/pypi"
