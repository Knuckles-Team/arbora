"""The local Compose file stays on this computer and carries no secret."""

import os
import re
import subprocess
from pathlib import Path

import pytest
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
    ports = [port.removeprefix("127.0.0.1:").split(":") for port in service["ports"]]
    assert ports == [["8000", "8000"], [environment["ARBORA_WEBUI_PORT"]] * 2]
    named = {f"{name}:{p}" for name in ("localhost", "127.0.0.1") for p, _ in ports}
    assert set(hosts) == named
    origins = environment["MCP_ALLOWED_ORIGINS"].split(",")
    assert set(origins) == {f"http://{name}" for name in named}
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

    assert wiring.items() <= service["environment"].items()
    version = re.search(
        r'__version__ = "([^"]+)"', (ROOT / "arbora" / "version.py").read_text()
    )[1]
    released = f"knucklessg1/arbora-unified:{version}"
    assert service["image"] == f"${{ARBORA_IMAGE:-{released}}}"


# spec: ARBORA-IDENTITY-R004.1
def test_every_deployment_that_publishes_the_page_lets_it_leave_the_container():
    deploy = LOCAL.parents[1]
    for name in (
        "compose/local.yaml",
        "compose/arbora-runtime.env",
        "swarm/stack.yml",
        "helm/arbora/templates/configmap.yaml",
    ):
        text = (deploy / name).read_text(encoding="utf-8")
        assert re.search(r"^\s*HOST[:=]\s*0\.0\.0\.0$", text, re.MULTILINE), name


def _start(name: str, home: Path, given: str = "") -> str:
    """Run a file's start command and return the data key that arbora would get."""
    document = yaml.safe_load((LOCAL.parent / name).read_text(encoding="utf-8"))
    shell, flag, script = document["services"]["arbora"]["command"]
    script = script.replace("$$", "$").replace("/var/lib/arbora", str(home))
    fake = home / "bin" / "arbora"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text('#!/bin/sh\nprintf %s "$MEDULLA_ENCRYPTION_KEY"\n')
    fake.chmod(0o755)
    env = {"PATH": f"{fake.parent}:{os.environ['PATH']}"}
    if given:
        env["MEDULLA_ENCRYPTION_KEY"] = given
    done = subprocess.run(
        [shell, flag, script], env=env, capture_output=True, text=True, check=True
    )
    return done.stdout


# spec: ARBORA-IDENTITY-R004.1
@pytest.mark.parametrize("name", ["local.yaml", "compose.yaml"])
def test_a_new_store_gets_one_data_key_and_keeps_it(name, tmp_path):
    first = _start(name, tmp_path)

    assert len(first) == 64
    assert (tmp_path / "engine.key").stat().st_mode & 0o777 == 0o600
    (tmp_path / "engine").mkdir()
    assert _start(name, tmp_path) == first
    assert _start(name, tmp_path, given="own-key") == "own-key"


# spec: ARBORA-IDENTITY-R004.1
@pytest.mark.parametrize("store", ["engine", "data/arbora/engine"])
def test_a_store_without_a_key_does_not_get_one(store, tmp_path):
    (tmp_path / store).mkdir(parents=True)

    assert _start("local.yaml", tmp_path) == ""
    assert not (tmp_path / "engine.key").exists()


# spec: ARBORA-IDENTITY-R004.1
@pytest.mark.parametrize("name", ["local.yaml", "compose.yaml"])
def test_an_empty_key_file_stops_the_start(name, tmp_path):
    (tmp_path / "engine.key").touch()

    with pytest.raises(subprocess.CalledProcessError) as stopped:
        _start(name, tmp_path)

    assert "data key /" in stopped.value.stderr
    assert stopped.value.stdout == ""
