"""The deep-delegate mining path forwards in both modes (ARBORA-IDENTITY-R032.1)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora import fleet_tool_call
from arbora.core.capability_binding import Binding
from arbora.core.settings import RuntimeConfig
from arbora.mcp_server.backing.tools import mining_tools
from arbora.security import delegated_auth
from arbora.security.actor_context import (
    ActorContext,
    ActorType,
    SessionUse,
    reset_actor,
    set_actor,
)

ACTOR = ActorContext(
    actor_id="person-1",
    actor_type=ActorType.HUMAN,
    tenant_id="acme",
    authenticated=True,
    roles=("kg:read",),
    used_by=SessionUse.REQUEST,
)


@pytest.fixture
def delegate(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Capture the credential the real call path attaches, opening no connection."""
    seen: list[Any] = []

    async def gated(client, tool, arguments, label, timeout, credential=None, *_):
        seen.append(credential)
        return {"result": {}}

    monkeypatch.setattr(fleet_tool_call, "_gated_call", gated)
    monkeypatch.setattr(
        fleet_tool_call,
        "_server_entry",
        lambda server: {
            "url": "http://127.0.0.1:9/mcp",
            "allowed_private_hosts": ["127.0.0.1"],
        },
    )
    return seen


def _call(config: Any) -> Any:
    token = set_actor(ACTOR)
    try:
        return mining_tools._deep_call_delegate(
            "deep_forecast",
            {"algo": "x"},
            Binding(
                "mining.deep_train_predict",
                "train-fixture-mcp",
                "deep_train_predict",
                {},
                {},
            ),
            config,
        )
    finally:
        reset_actor(token)


@pytest.mark.spec("ARBORA-IDENTITY-R032.1")
def test_mining_delegate_signs_in_the_default_mode(delegate: list[Any]) -> None:
    raw, error = _call(RuntimeConfig())
    assert error is None and raw == {"result": {}}
    (credential,) = delegate
    assert credential.mode == "signed_assertion"


@pytest.mark.spec("ARBORA-IDENTITY-R032.1")
def test_mining_delegate_exchanges_in_token_exchange_mode(
    monkeypatch: pytest.MonkeyPatch, delegate: list[Any]
) -> None:
    monkeypatch.setenv("ARBORA_FORWARD_CREDENTIAL_MODE", "token_exchange")
    monkeypatch.setenv("OIDC_TOKEN_URL", "https://idp.example/token")
    monkeypatch.setenv("OIDC_CLIENT_ID", "arbora-forward")
    monkeypatch.setenv("OIDC_CLIENT_SECRET_REF", "env://FORWARD_CLIENT_SECRET")
    monkeypatch.setenv("FORWARD_CLIENT_SECRET", "declared-client-secret")
    posted: list[dict] = []

    def post(endpoint: str, data: dict, **kwargs):
        posted.append(data)
        return {"access_token": "idp-issued-for-" + data["audience"]}

    monkeypatch.setattr(delegated_auth, "_post_token", post)
    tokens = delegated_auth.set_delegated_identity("caller-subject", {"sub": "p"})
    try:
        raw, error = _call(RuntimeConfig())
    finally:
        delegated_auth.reset_delegated_identity(tokens)
    assert error is None, error
    (credential,) = delegate
    assert credential.mode == "token_exchange"
    assert credential.token.startswith("idp-issued-for-")
    assert posted[0]["subject_token"] == "caller-subject"
