"""The tiny profile cold-boots and serves graph reads and writes (ARBORA-HOST-R001.9.2).

Owner-run: the host starts as its own process with the real embedded engine from the installed
``medulla`` package, so this module carries the ``real_boot`` marker and runs in the
end-of-run validation, never in a lane. The setup refuses a configured external endpoint.

The deployment shape is the one ARBORA-DEPLOY-R018.9 sanctions for a local engine: the
endpoint is passed explicitly, and the engine itself comes from the host composition's own
lifecycle — the packaged medulla binary, no-auth by construction under
``ARBORA_AUTH_MODE=none``. Anonymous mode denies every effect by default
(ARBORA-IDENTITY-R004.6), so the config admits exactly the one effect the proof performs.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import MappingProxyType
from typing import Any

import httpx
import msgpack
import pytest

from arbora.core.settings import RuntimeConfig
from arbora.deployment.config_generator import generate_config
from arbora.mcp_server import composition
from arbora.mcp_server.served_engine import EngineAttachments
from tests.test_real_boot import (
    HEAVY_BOOT_TEST_TIMEOUT_S,
    _free_port,
    _listening,
    _terminate,
)

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.spec("ARBORA-HOST-R001.9.2"),
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.skipif(
        not (sys.platform == "linux" and platform.machine() in {"x86_64", "AMD64"}),
        reason="the embedded engine wheel ships linux x86_64 only",
    ),
]

#: Settings that would point the host at a broker, relational store or remote graph store.
EXTERNAL_ENDPOINTS = (
    "GRAPH_SERVICE_ENDPOINTS",
    "KAFKA_BOOTSTRAP_SERVERS",
    "GRAPH_DB_CONNECTION_PROFILE_REF",
    "GRAPH_MIRROR_TARGETS",
)
_INHERITED = {"PATH", "LANG", "LD_LIBRARY_PATH", "PYTHONPATH", "SSL_CERT_FILE"}
BOOT_TIMEOUT_S = 240.0
#: The engine's lifecycle bounds: a generous start bound under host load, and an
#: idle reclamation that outlives every boot bound so the proof never races it.
ENGINE_START_TIMEOUT_S = 120.0
ENGINE_IDLE_SHUTDOWN_S = 1800

#: The one node the proof writes and reads back; the config admits exactly its effect.
NODE_ID = f"tiny-boot:{uuid.uuid4().hex[:12]}"
WRITE_PARAMS: dict[str, Any] = {
    "node_id": NODE_ID,
    "properties_msgpack": list(
        msgpack.packb(
            {"label": "TinyBootProbe", "tenant_marker": "local"}, use_bin_type=True
        )
    ),
}


def _tiny_config() -> dict[str, Any]:
    config = generate_config("tiny")
    configured = [
        key for key in EXTERNAL_ENDPOINTS if config.get(key) not in (None, "", "[]", [])
    ]
    if configured:
        pytest.fail(f"tiny profile configures external endpoints: {configured}")
    return config


def _effect_policy_entry() -> dict[str, str]:
    """The R004.6 operator entry admitting exactly the proof's one effect.

    The digest is the one the invoke pipeline computes: over the validated,
    masked and frozen arguments — the production masking chain over the same
    params the write sends.
    """
    from arbora.api.invoke.privacy import mask_persisted_arguments
    from arbora.core.claims import freeze_claims, params_digest

    masked = mask_persisted_arguments("eg.graph.CreateNodeIfAbsent", dict(WRITE_PARAMS))
    assert masked is not None, "the persisted properties must decode for masking"
    return {
        "op_id": "eg.graph.CreateNodeIfAbsent",
        "target": NODE_ID,
        "action_digest": params_digest(freeze_claims(masked)),
    }


def _ready_once(base_url: str) -> bool:
    """One readiness read: False on a transient transport error.

    A cold boot can outrun a single readiness read; the loop's deadline
    decides readiness, not one poll.
    """
    try:
        return httpx.get(f"{base_url}/health/ready", timeout=10).status_code == 200
    except httpx.TransportError:
        return False


@pytest.fixture(scope="module")
def tiny_host(tmp_path_factory: pytest.TempPathFactory) -> Iterator[httpx.Client]:
    root = tmp_path_factory.mktemp("tiny-boot")
    config_dir = root / "config"
    config_dir.mkdir()
    # The packaged engine the deployment points at: the host composition's own
    # lifecycle (ARBORA-DEPLOY-R018.9), the explicit-endpoint deployment shape.
    settings = RuntimeConfig()
    settings.arbora_auth_mode = "none"
    engine_config = composition.local_engine_config(
        settings,
        port=_free_port(),
        persist_dir=root / "engine-store",
        start_timeout_s=ENGINE_START_TIMEOUT_S,
        idle_shutdown_s=ENGINE_IDLE_SHUTDOWN_S,
        stop_grace_s=20,
    )
    attachments = EngineAttachments()
    endpoint = composition.ensure_local_engine(engine_config, attachments)
    config = {
        **_tiny_config(),
        # The explicit local engine endpoint (R018.9) and the one admitted effect.
        "GRAPH_SERVICE_ENDPOINTS": endpoint.address,
        "ARBORA_AUTH_MODE": "none",
        "ENABLE_WEB_UI": False,
        "MESSAGING_INTAKE_ENABLED": False,
        "identity": json.dumps({"anonymous_effect_policy": [_effect_policy_entry()]}),
    }
    (config_dir / "config.json").write_text(json.dumps(config))
    (config_dir / "mcp_config.json").write_text(json.dumps({"mcpServers": {}}))
    env = {k: v for k, v in os.environ.items() if k in _INHERITED}
    env.update(
        {
            "ARBORA_CONFIG_DIR": str(config_dir),
            "ARBORA_AUTH_MODE": "none",
            "DEPLOYMENT_PROFILE": "tiny",
            "ENGINE_TOPOLOGY": "unified-in-process",
            "HOME": str(root),
            "XDG_CONFIG_HOME": str(root / "xdg-config"),
            "XDG_DATA_HOME": str(root / "xdg-data"),
            "XDG_STATE_HOME": str(root / "xdg-state"),
            "XDG_CACHE_HOME": str(root / "xdg-cache"),
        }
    )
    entry = shutil.which("arbora", path=str(Path(sys.executable).parent))
    assert entry is not None, "the arbora console entry point is not installed"
    port = _free_port()
    log = (root / "arbora.log").open("wb")
    process = subprocess.Popen(
        [
            entry,
            "--transport",
            "streamable-http",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--auth-type",
            "none",
        ],
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + BOOT_TIMEOUT_S
        while time.monotonic() < deadline:
            if process.poll() is not None:
                pytest.fail(
                    "arbora exited during cold boot\n"
                    + (root / "arbora.log").read_text(errors="replace")[-4000:]
                )
            if _listening(port) and _ready_once(base_url):
                break
            time.sleep(2)
        else:
            pytest.fail("the tiny host did not become ready")
        # The local person proves who they are with the secret that only this user can read.
        kept = root / "xdg-data" / "arbora" / "access" / f"secret-{port}"
        proof = {"Authorization": f"Bearer {kept.read_text().strip()}"}
        with httpx.Client(base_url=base_url, headers=proof, timeout=60) as host:
            yield host
    finally:
        _terminate(process)
        log.close()
        composition.stand_down_engine(endpoint, attachments)


def _op(host: httpx.Client, op_id: str, params: dict[str, Any]) -> httpx.Response:
    return host.post(
        f"/api/v1/ops/{op_id}",
        json=params,
        headers={"Idempotency-Key": f"tiny-{uuid.uuid4().hex[:12]}"},
    )


def test_tiny_profile_config_names_no_external_endpoint() -> None:
    config = _tiny_config()
    assert config["DEPLOYMENT_PROFILE"] == "tiny"
    assert config["ENGINE_TOPOLOGY"] == "unified-in-process"


def test_tiny_profile_refuses_a_configured_external_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.deployment import config_generator

    preset = dict(config_generator._PROFILE_PRESETS["tiny"])
    preset["KAFKA_BOOTSTRAP_SERVERS"] = "broker.invalid:9092"
    monkeypatch.setattr(
        config_generator,
        "_PROFILE_PRESETS",
        MappingProxyType({**config_generator._PROFILE_PRESETS, "tiny": preset}),
    )
    with pytest.raises(pytest.fail.Exception, match="external endpoints"):
        _tiny_config()


def _confirmed_write(
    host: httpx.Client, op_id: str, params: dict[str, Any]
) -> httpx.Response:
    """The write flow of a cold engine: preview, confirm with the plan, execute.

    A fresh engine has no clean outcome of the action class, so its autonomy
    verdict requires confirmation (ARBORA-OPS-R867). The preview answers
    ``CONFIRMATION_REQUIRED`` with the ``plan_ref``; the plan then executes once.
    """
    preview = _op(host, op_id, {**params, "require_plan": True})
    assert preview.status_code == 428, preview.text
    refusal = preview.json()["error"]
    assert refusal["code"] == "CONFIRMATION_REQUIRED", preview.text
    return host.post(
        f"/api/v1/ops/{op_id}",
        json={**params, "require_plan": True},
        headers={
            "Idempotency-Key": f"tiny-{uuid.uuid4().hex[:12]}",
            "Arbora-Plan-Ref": refusal["details"]["plan_ref"],
        },
    )


def test_tiny_profile_names_why_an_unconfirmed_write_is_held(
    tiny_host: httpx.Client,
) -> None:
    held = _op(tiny_host, "eg.graph.CreateNodeIfAbsent", WRITE_PARAMS)

    assert held.status_code == 428, held.text
    details = held.json()["error"]["details"]
    assert (details["reason"], details["cause"], details["hint"]) == (
        "autonomy_require_confirmation",
        "uncalibrated",
        "resubmit_with_plan_ref",
    )
    assert details["plan_ref"].startswith("arbora_plan:")
    assert "Arbora-Plan-Ref" in details["next_step"]


def test_tiny_profile_writes_and_reads_one_node(tiny_host: httpx.Client) -> None:
    written = _confirmed_write(tiny_host, "eg.graph.CreateNodeIfAbsent", WRITE_PARAMS)
    assert written.status_code == 200, written.text
    assert written.json()["ok"] is True, written.text
    read = _op(tiny_host, "eg.graph.GetNodeProperties", {"node_id": NODE_ID})
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["ok"] is True, body
    # The engine adds the owning tenant to the node; every written property reads back.
    written_properties = msgpack.unpackb(
        bytes(WRITE_PARAMS["properties_msgpack"]), raw=False
    )
    stored = body["result"]
    assert {key: stored.get(key) for key in written_properties} == written_properties
    assert stored["tenant"].startswith("carrier-tenant:"), body
    absent = _op(
        tiny_host, "eg.graph.GetNodeProperties", {"node_id": NODE_ID + ":absent"}
    )
    assert absent.status_code == 200, absent.text
    assert absent.json()["result"] is None, absent.text
