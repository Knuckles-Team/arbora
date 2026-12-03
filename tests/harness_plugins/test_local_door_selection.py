"""The local door is selected only when nothing is configured (R016.8)."""

from __future__ import annotations

from pathlib import Path

import pytest

from arbora.mcp_server import composition, local_door

pytestmark = pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.8")


@pytest.fixture
def no_engine(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "GRAPH_SERVICE_ENDPOINTS",
        "ARBORA_AUTH_MODE",
        "GRAPH_SERVICE_AUTH_SECRET",
        "MEDULLA_SIGNER_KEYS_JSON",
        "KG_AUTH_TOKEN_REF",
        "KG_IDENTITY_OAUTH2",
    ):
        monkeypatch.delenv(name, raising=False)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("an engine must not start")

    monkeypatch.setattr(composition, "ensure_local_engine", refuse)


@pytest.mark.parametrize(
    ("argv", "variable", "value"),
    [
        (["--transport", "stdio"], "GRAPH_SERVICE_ENDPOINTS", "tcp://127.0.0.1:1"),
        (["--transport", "stdio"], "ARBORA_AUTH_MODE", "none"),
        (["--transport", "stdio"], "GRAPH_SERVICE_AUTH_SECRET", "secret"),
        (["--transport", "stdio"], "KG_AUTH_TOKEN_REF", "env:TOKEN"),
        (["--transport", "streamable-http"], "ARBORA_UNRELATED", "1"),
    ],
)
def test_configuration_or_another_transport_starts_no_engine(
    no_engine: None,
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    variable: str,
    value: str,
) -> None:
    monkeypatch.setenv(variable, value)
    environ: dict[str, str] = {}

    assert local_door.select_local_door(argv, environ) is False
    assert environ == {}
