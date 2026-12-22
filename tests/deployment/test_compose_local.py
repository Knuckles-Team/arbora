"""The local Compose file stays on this computer and carries no secret."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / "deploy" / "compose" / "local.yaml"


# spec: ARBORA-IDENTITY-R004.1
def test_the_local_file_is_published_on_loopback_without_a_secret():
    document = yaml.safe_load(LOCAL.read_text(encoding="utf-8"))
    service = document["services"]["arbora"]
    environment = service["environment"]

    assert all(port.startswith("127.0.0.1:") for port in service["ports"])
    assert environment["ARBORA_AUTH_MODE"] == "none"
    assert "ARBORA_AUTH_NONE_EXPOSE" not in environment
    hosts = environment["ARBORA_AUTH_NONE_HOSTS"].split(",")
    assert {host.split(":")[0] for host in hosts} == {"localhost", "127.0.0.1"}
    assert [e for e in service["env_file"] if e.get("required", True)] == []
    assert "arbora-data:/var/lib/arbora" in service["volumes"]
    assert environment["XDG_DATA_HOME"].startswith("/var/lib/arbora/")


# spec: ARBORA-IDENTITY-R004.1
def test_the_local_file_works_alone_with_the_released_image():
    service = yaml.safe_load(LOCAL.read_text(encoding="utf-8"))["services"]["arbora"]
    shared = (LOCAL.parent / "arbora-runtime.env").read_text(encoding="utf-8")
    wiring = dict(
        line.split("=", 1)
        for line in shared.splitlines()
        if line and not line.startswith("#")
    )

    # The web page stays off until it accepts the local secret.
    wiring.pop("ENABLE_WEB_UI"), wiring.pop("ARBORA_WEBUI_PORT")
    assert service["environment"]["ENABLE_WEB_UI"] == "false"
    assert wiring.items() <= service["environment"].items()
    version = re.search(
        r'__version__ = "([^"]+)"', (ROOT / "arbora" / "version.py").read_text()
    )[1]
    released = f"knucklessg1/arbora-unified:{version}"
    assert service["image"] == f"${{ARBORA_IMAGE:-{released}}}"
