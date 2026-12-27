"""A registry with an open model, one for a role and one for a person."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.security.actor_context import ActorType

ADDRESS, KEY = "http://models.invalid/v1", "PRIVATE_KEY_NAME"
ENTRIES: list[dict[str, Any]] = [
    {"id": "plain", "name": "Plain", "provider": "local"},
    {"id": "dear", "price": {"input_per_million": 1, "output_per_million": 2}},
    {"id": "for-role", "readers": ["idm:tester"]},
    {"id": "for-ann", "readers": ["usr:ann", "group:none"]},
]


def registry(
    monkeypatch: pytest.MonkeyPatch, *more: dict[str, Any], **env: str
) -> RuntimeConfig:
    where = {"base_url": ADDRESS, "api_key_env": KEY}
    models = [{**where, **entry} for entry in (*ENTRIES, *more)]
    monkeypatch.setenv("CHAT_MODELS", json.dumps(models))
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return RuntimeConfig()


def session_of(person: str, *roles: str, kind: Any = ActorType.HUMAN) -> Any:
    from types import SimpleNamespace

    actor = SimpleNamespace(
        actor_id=person,
        person_id=person,
        roles=roles,
        groups=(),
        actor_type=kind,
        authority_mode="jwt",
    )
    return SimpleNamespace(tenant="tenant:one", actor=actor)
