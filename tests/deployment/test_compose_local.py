"""The local Compose file stays on this computer and carries no secret."""

from pathlib import Path

import yaml

LOCAL = Path(__file__).resolve().parents[2] / "deploy" / "compose" / "local.yaml"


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
    assert environment.get("XDG_DATA_HOME") is None  # the shared wiring sets it
    assert not [n for n in environment if "SECRET" in n and n != "SECRETS_BACKEND"]
    assert [entry["path"] for entry in service["env_file"]] == ["./arbora-runtime.env"]
    assert "arbora-data:/var/lib/arbora" in service["volumes"]
