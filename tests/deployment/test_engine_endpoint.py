"""The engine endpoint type (ARBORA-DEPLOY-R018.1)."""

from __future__ import annotations

import pytest

from arbora.mcp_server.composition import (
    EngineEndpoint,
    EngineEndpointError,
    is_remote_engine,
    parse_engine_endpoint,
)


@pytest.mark.spec("ARBORA-DEPLOY-R018.1")
def test_both_forms_parse_and_empty_or_malformed_is_rejected() -> None:
    unix = EngineEndpoint("unix", "/run/engine/medulla.sock")
    assert parse_engine_endpoint("unix:///run/engine/medulla.sock") == unix
    assert parse_engine_endpoint("/run/engine/medulla.sock") == unix
    assert unix.client_kwargs() == {"socket_path": "/run/engine/medulla.sock"}

    tcp = EngineEndpoint("tcp", "127.0.0.1:47980")
    assert parse_engine_endpoint("tcp://127.0.0.1:47980") == tcp
    assert parse_engine_endpoint(" 127.0.0.1:47980 ") == tcp
    assert tcp.client_kwargs() == {"tcp_addr": "127.0.0.1:47980"}
    assert (
        parse_engine_endpoint("engine.example.com:1").address == "engine.example.com:1"
    )
    assert parse_engine_endpoint("localhost:65535").address == "localhost:65535"

    tls = EngineEndpoint("tls", "engine.example.com:7687")
    assert parse_engine_endpoint("tls://engine.example.com:7687") == tls
    assert tls.client_kwargs() == {"tcp_addr": tls.address, "tls": True}
    assert is_remote_engine(tls)  # it needs the engine's credential like any other

    for empty in ("", "   ", None):
        with pytest.raises(EngineEndpointError) as refused:
            parse_engine_endpoint(empty)
        assert refused.value.code == "ENGINE_ENDPOINT_EMPTY"

    for bad in (
        "relative/engine.sock",
        "unix://relative.sock",
        "unix://",
        "localhost",
        "localhost:",
        ":4000",
        "host:abc",
        "host:0",
        "host:65536",
        "host:-1",
        "tls://host",
        "https://host:4000",
    ):
        with pytest.raises(EngineEndpointError) as refused:
            parse_engine_endpoint(bad)
        assert refused.value.code == "ENGINE_ENDPOINT_MALFORMED", bad


@pytest.mark.spec("ARBORA-HOST-R047.1")
def test_an_engine_that_arbora_starts_is_used_like_a_configured_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.core.settings import RuntimeConfig
    from arbora.mcp_server import composition

    unset, configured = RuntimeConfig(), RuntimeConfig()
    unset.graph_service_endpoints = []
    own = composition.local_engine_config(unset).endpoint
    assert parse_engine_endpoint(composition.served_engine_address(unset)) == own
    configured.graph_service_endpoints = ["", "tcp://127.0.0.1:47980"]
    assert composition.served_engine_address(configured) == "tcp://127.0.0.1:47980"

    # The start uses that same endpoint, and a failure names both settings that help.
    asked: list[EngineEndpoint] = []

    def start(config: object, _attachments: object) -> EngineEndpoint:
        asked.append(config.endpoint)  # type: ignore[attr-defined]
        raise composition.EngineRefusal("ENGINE_BINARY_MISSING", "no engine binary")

    monkeypatch.setattr(composition, "ensure_local_engine", start)
    with pytest.raises(composition.EngineRefusal) as refused:
        composition.start_local_engine(unset, composition.EngineAttachments())
    assert asked == [own]
    assert refused.value.code == "ENGINE_BINARY_MISSING"
    assert "GRAPH_SERVICE_ENDPOINTS" in str(refused.value)
    assert "MEDULLA_BIN" in str(refused.value)
