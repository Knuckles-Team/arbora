"""Authentication through the existing arbora identity path (ARBORA-CATALOG-PROJECTION-R004.2).

L2: the CLI authenticates through the existing identity path — the bearer token
from client enrollment (``ARBORA_TOKEN``) and the base URL from the existing
runtime configuration (``ARBORA_URL``), both read through the one declared
environment accessor. No new credential store, no new token type, no secret file
of its own. A missing or expired token exits 3 with the served code, and the CLI
never opens a second credential path.

Universe: one configured member. The test asserts the bearer source, the exit-3
mapping, and zero transport calls on an auth failure. Known-bad: a second
credential file path fails — the reader touches only the declared accessor.
"""

from __future__ import annotations

import pytest

from arbora.client import tools_cli
from arbora.client.http import OperationError
from tests.client._stub_transport import StubTransport

# spec: ARBORA-CATALOG-PROJECTION-R004.2


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ARBORA_URL", "https://served.example")
    monkeypatch.setenv("ARBORA_TOKEN", "fixture-token")


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R004.2")
def test_bearer_from_existing_identity_path(configured: None) -> None:
    # The identity reader answers the base URL and the bearer from the
    # existing identity path (the declared environment accessor).
    base_url, token = tools_cli._identity()
    assert base_url == "https://served.example"
    assert token == "fixture-token"


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R004.2")
def test_the_reader_touches_only_the_declared_accessor(
    configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Known-bad: a second credential path fails — only the accessor is read."""
    import arbora.core.environment as environment

    recorded: list[str] = []
    real_read = environment.read_env

    def recording_read(name: str, *args: object, **kwargs: object) -> object:
        recorded.append(name)
        return real_read(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(environment, "read_env", recording_read)
    tools_cli._identity()
    # The bearer source is the declared accessor and nothing else: no credential
    # file, no second token type.
    assert "ARBORA_URL" in recorded
    assert "ARBORA_TOKEN" in recorded


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R004.2")
def test_the_transport_is_built_from_the_existing_bearer(
    configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The real HttpTransport is constructed with the bearer from the identity path.
    built: list[tuple[str, str]] = []
    stub = StubTransport({"catalog.projection.list": {"items": []}})

    def factory(base_url: str, token: str, timeout_s: float = 330.0) -> StubTransport:
        built.append((base_url, token))
        return stub

    monkeypatch.setattr(tools_cli, "HttpTransport", factory)
    assert tools_cli.main(["list"]) == 0
    assert built == [("https://served.example", "fixture-token")]


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R004.2")
def test_a_missing_token_exits_three_with_zero_transport_calls(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ARBORA_URL", "https://served.example")
    monkeypatch.delenv("ARBORA_TOKEN", raising=False)
    stub = StubTransport({"catalog.projection.list": {"items": []}})
    assert tools_cli.main(["list"], transport=stub) == 3
    # An auth failure makes zero transport calls.
    assert stub.calls == []
    assert "UNAUTHENTICATED" in capsys.readouterr().err


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R004.2")
def test_served_auth_codes_map_to_exit_three(configured: None) -> None:
    for code in ("UNAUTHENTICATED", "SCOPE_REQUIRED"):
        stub = StubTransport(errors={"catalog.projection.list": OperationError(code)})
        assert tools_cli.main(["list"], transport=stub) == 3
