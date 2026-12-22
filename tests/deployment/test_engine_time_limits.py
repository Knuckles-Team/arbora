"""ARBORA-DEPLOY-R016.1: every deployment gives the engine time to start and to stop."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

from arbora.core.settings import RuntimeConfig
from arbora.mcp_server import composition
from arbora.mcp_server.composition import (
    EngineAttachments,
    EngineRefusal,
    LocalEngineConfig,
    ensure_local_engine,
    local_engine_config,
)
from tests.deployment.test_helm_daemon_sidecar import _deployment
from tests.deployment.test_helm_extensions import _render
from tests.fleet.external_support import free_port

pytestmark = pytest.mark.spec("ARBORA-DEPLOY-R016.1")

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
START_S, STOP_S, DRAIN_S = 5400, 1800, 90
IMAGE = {"image": {"digest": "sha256:" + "d" * 64}}


def _start_limit(container: dict[str, Any]) -> int:
    probe = container["startupProbe"]
    return probe["failureThreshold"] * probe["periodSeconds"]


def _pod(documents: list[dict[str, Any]], kind: str) -> dict[str, Any]:
    return next(d for d in documents if d["kind"] == kind)["spec"]["template"]["spec"]


def _settings(documents: list[dict[str, Any]]) -> dict[str, str]:
    maps = [d for d in documents if d["kind"] == "ConfigMap"]
    return next(m for m in maps if m["metadata"]["name"].endswith("-arbora"))["data"]


def test_the_sidecar_engine_starts_before_arbora_is_probed(tmp_path: Path) -> None:
    pod = _deployment(_render(tmp_path, {"arbora": IMAGE}))["spec"]["template"]["spec"]
    (engine,) = [c for c in pod["initContainers"] if c["name"] == "engine"]
    assert engine["restartPolicy"] == "Always"  # arbora starts when its probe passed
    assert _start_limit(engine) == START_S
    assert "livenessProbe" not in engine
    assert pod["terminationGracePeriodSeconds"] == STOP_S + DRAIN_S
    (arbora,) = pod["containers"]
    # Liveness asks arbora only. A stopping or restarting engine does not fail it.
    assert arbora["livenessProbe"]["httpGet"]["path"] == "/health"


def test_a_child_engine_gets_the_same_time_from_arbora(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    values = {"arbora": IMAGE, "engine": {"placement": "child"}}
    documents = _render(tmp_path, values)
    pod = _deployment(documents)["spec"]["template"]["spec"]
    assert _start_limit(pod["containers"][0]) == START_S
    assert pod["terminationGracePeriodSeconds"] == STOP_S + DRAIN_S
    for name in ("ENGINE_START_TIMEOUT_S", "ENGINE_STOP_GRACE_S"):
        monkeypatch.setenv(name, _settings(documents)[name])
    config = local_engine_config(RuntimeConfig())
    assert (config.start_timeout_s, config.stop_grace_s) == (START_S, STOP_S)


def test_the_shared_engine_has_its_own_limits(tmp_path: Path) -> None:
    tls = {"tls": {"secretName": "fixture-engine-tls"}}
    values = {"topology": "out-of-process-shared", "arbora": IMAGE, "engine": tls}
    documents = _render(tmp_path, values)
    engine = _pod(documents, "StatefulSet")
    assert _start_limit(engine["containers"][0]) == START_S
    assert engine["terminationGracePeriodSeconds"] == STOP_S
    assert _pod(documents, "Deployment")["terminationGracePeriodSeconds"] == DRAIN_S


def test_a_value_changes_the_rendered_limits(tmp_path: Path) -> None:
    engine = {"startLimitSeconds": 603, "stopLimitSeconds": 120}
    documents = _render(tmp_path, {"arbora": IMAGE, "engine": engine})
    pod = _deployment(documents)["spec"]["template"]["spec"]
    assert _start_limit(pod["initContainers"][0]) == 605  # whole probe periods
    assert pod["terminationGracePeriodSeconds"] == 120 + DRAIN_S


@pytest.mark.parametrize("path", ["compose/compose.yaml", "swarm/stack.yml"])
def test_the_container_files_give_the_engine_its_time(path: str) -> None:
    service = yaml.safe_load((DEPLOY / path).read_text())["services"]["arbora"]
    assert service["stop_grace_period"] == f"{STOP_S + DRAIN_S}s"
    assert service["healthcheck"]["start_period"] == f"{START_S}s"
    lines = (DEPLOY / "compose/arbora-runtime.env").read_text().splitlines()
    shared = dict(line.split("=", 1) for line in lines if line[:1].isalpha())
    settings = {**shared, **service["environment"]}
    assert settings["ENGINE_START_TIMEOUT_S"] == str(START_S)
    assert settings["ENGINE_STOP_GRACE_S"] == str(STOP_S)


def test_swarm_asks_for_life_only() -> None:
    text = (DEPLOY / "swarm/stack.yml").read_text()
    check = yaml.safe_load(text)["services"]["arbora"]["healthcheck"]["test"][-1]
    assert "/health'" in check and "/health/ready" not in check


def _child(monkeypatch: pytest.MonkeyPatch, code: str) -> None:
    """Let arbora start ``code`` in place of an engine."""

    def spawn(_endpoint: Any, _config: Any) -> subprocess.Popen[bytes]:
        return subprocess.Popen([sys.executable, "-c", code])

    monkeypatch.setattr(composition, "_spawn_engine", spawn)


def _config(**limits: float) -> LocalEngineConfig:
    return LocalEngineConfig(port=free_port(), **limits)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("import time; time.sleep(0.5); raise SystemExit(3)", 3),
        ("import os, time; time.sleep(0.5); os.kill(os.getpid(), 9)", -9),
    ],
)
def test_a_child_engine_that_dies_while_it_starts_is_noticed_at_once(
    monkeypatch: pytest.MonkeyPatch, code: str, status: int
) -> None:
    _child(monkeypatch, code)
    begun = time.monotonic()
    with pytest.raises(EngineRefusal, match=f"exited with status {status} while"):
        ensure_local_engine(_config(start_timeout_s=START_S), EngineAttachments())
    assert time.monotonic() - begun < 60  # not the 90 minutes of the limit


def test_a_child_engine_that_stops_slowly_keeps_the_first_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    slow = "import signal, time; signal.signal(15, lambda *_: None); time.sleep(4)"
    _child(monkeypatch, slow + "; time.sleep(4)")
    config = _config(start_timeout_s=2, stop_grace_s=0.5)
    with pytest.raises(EngineRefusal, match="did not answer within 2 seconds"):
        ensure_local_engine(config, EngineAttachments())
    assert "is still stopping" in caplog.text
