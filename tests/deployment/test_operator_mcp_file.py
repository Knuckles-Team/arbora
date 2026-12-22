"""The operator's MCP file is mounted read-only, or not at all (ARBORA-FLEET-R101.36)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from arbora.deployment import render
from tests.deployment.test_helm_extensions import _render

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.36")

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
FOLDER = "/etc/arbora/mcp"
FILE = f"{FOLDER}/mcp_config.json"
SETTING = "ARBORA_MCP_CONFIG_FILE"


def _chart(tmp_path: Path, **arbora: Any) -> tuple[dict[str, Any], dict[str, str]]:
    """The pod of arbora and its environment."""
    image = {"digest": "sha256:" + "b" * 64}
    documents = _render(tmp_path, {"arbora": {"image": image, **arbora}})
    found = {
        d["kind"]: d
        for d in documents
        if d["metadata"]["name"] == "fixture-arbora-arbora"
    }
    pod = found["Deployment"]["spec"]["template"]["spec"]
    return pod, found["ConfigMap"]["data"]


def test_the_chart_mounts_the_file_read_only(tmp_path: Path) -> None:
    pod, settings = _chart(
        tmp_path, mcpConfig={"secretName": "my-servers", "secretKey": "servers.json"}
    )
    assert settings[SETTING] == FILE
    mounts = pod["containers"][0]["volumeMounts"]
    (mount,) = [m for m in mounts if m["name"] == "mcp-config"]
    assert mount == {"name": "mcp-config", "mountPath": FOLDER, "readOnly": True}
    (volume,) = [v for v in pod["volumes"] if v["name"] == "mcp-config"]
    assert volume["secret"] == {
        "secretName": "my-servers",
        "defaultMode": 0o440,
        "items": [{"key": "servers.json", "path": "mcp_config.json"}],
    }
    assert not [c for c in pod.get("initContainers", ()) if "mcp-config" in str(c)]


def test_without_a_file_the_chart_sets_and_mounts_nothing(tmp_path: Path) -> None:
    pod, settings = _chart(tmp_path)
    assert SETTING not in settings and "mcp-config" not in str(pod)


def _service(path: str) -> dict[str, Any]:
    document = yaml.safe_load((DEPLOY / path).read_text(encoding="utf-8"))
    service: dict[str, Any] = document["services"]["arbora"]
    return service


def test_the_stack_and_compose_mount_the_file_read_only() -> None:
    stack = _service("swarm/stack.mcp.yml")
    assert stack["environment"] == {SETTING: FILE}
    (config,) = stack["configs"]  # Swarm mounts a config read-only
    assert (config["target"], config["mode"]) == (FILE, 0o444)
    compose = _service("compose/compose.mcp.yaml")
    assert compose["environment"] == {SETTING: FILE}
    (bind,) = compose["volumes"]
    assert (bind["target"], bind["read_only"]) == (FILE, True)
    assert bind["bind"] == {"create_host_path": False}


class _Filled(dict[str, Any]):
    """A topology with a plain value for each key that a test does not name."""

    def __missing__(self, key: str) -> str:
        return f"/{key}/x"


def _rendered_pod() -> dict[str, Any]:
    gateway = _Filled(name="arbora", metric=_Filled(mode="none"))
    topology = _Filled(nodes=[], workloads={"gateway": gateway})
    documents = yaml.safe_load_all(render._render(topology))
    (found,) = [d for d in documents if d and d["kind"] == "Deployment"]
    pod: dict[str, Any] = found["spec"]["template"]["spec"]
    return pod


def _named(entries: list[dict[str, Any]], name: str) -> dict[str, Any]:
    (found,) = [entry for entry in entries if entry["name"] == name]
    return found


def test_the_rendered_deployment_reads_the_file_from_a_read_only_mount() -> None:
    pod = _rendered_pod()
    (container,) = pod["containers"]
    settings = {entry["name"]: entry["value"] for entry in container["env"]}
    assert settings[SETTING] == FILE and "MCP_CONFIG" not in settings
    mount = _named(container["volumeMounts"], "mcp-config")
    assert mount == {"name": "mcp-config", "mountPath": FOLDER, "readOnly": True}
    (item,) = _named(pod["volumes"], "mcp-config")["configMap"]["items"]
    assert item["path"] == "mcp_config.json"
    # The seed of the writable folder holds no copy that somebody could take for the file.
    assert "mcp_config.json" not in str(pod["initContainers"])


@pytest.mark.parametrize("path", ["swarm/stack.yml", "compose/compose.yaml"])
def test_the_plain_files_name_no_mcp_file(path: str) -> None:
    assert SETTING not in str(_service(path))
