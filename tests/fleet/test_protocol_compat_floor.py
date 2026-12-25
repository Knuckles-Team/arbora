from __future__ import annotations

import importlib.metadata
from pathlib import Path

import pytest

from arbora.fleet import protocol_compat
from arbora.mcp_server import server


def test_arbora_declares_native_fastmcp_runtime_floor() -> None:
    requirement = protocol_compat._declared_runtime_floor("arbora", "fastmcp")

    assert requirement is not None
    assert requirement.specifier.contains("4.2.10")
    assert not requirement.specifier.contains("4.2.9")
    assert not requirement.specifier.contains("4.0.0b1", prereleases=True)


def test_source_floor_is_read_from_arbora_manifest() -> None:
    requirement, manifest = protocol_compat._source_shadow_floor("fastmcp")

    assert requirement is not None
    assert requirement.specifier.contains("4.2.10")
    assert not requirement.specifier.contains("4.2.9")
    assert not requirement.specifier.contains("4.0.0b1", prereleases=True)
    expected = Path(protocol_compat.__file__).resolve().parents[2] / "pyproject.toml"
    assert manifest is not None and Path(manifest) == expected


def test_native_floor_check_uses_arbora_distribution() -> None:
    outcome = protocol_compat.check_mcp_sdk_floor()

    assert outcome["ok"] is True
    assert "fastmcp=" in outcome["detail"]
    assert "mcp=" in outcome["detail"]


@pytest.mark.spec("ARBORA-OPS-R004")
def test_a_connector_sdk_that_is_too_old_stops_the_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The start names the version, instead of each record failing later."""
    held = importlib.metadata.version
    versions = {"scion-sdk": "0.17.0"}
    monkeypatch.setattr(
        protocol_compat.importlib.metadata,
        "version",
        lambda name: versions.get(name) or held(name),
    )
    outcome = protocol_compat.check_mcp_sdk_floor()
    assert outcome["ok"] is False
    assert "scion-sdk 0.17.0 does not satisfy" in outcome["detail"]
    with pytest.raises(RuntimeError, match=r"scion-sdk 0\.17\.0 does not satisfy"):
        server._preflight_mcp_sdk_floor()
    versions["scion-sdk"] = "0.18.0"
    assert protocol_compat.check_mcp_sdk_floor()["ok"] is True
