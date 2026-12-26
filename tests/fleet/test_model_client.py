"""All models of a host share one HTTP client (ARBORA-HOST-R053.4)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx2
import pytest

from arbora.agent_runs import load_model_library
from arbora.core.settings import RuntimeConfig
from arbora.fleet.gated_model import model_resolver
from arbora.tree_budgets import TreeBudgets


def _client_of(model: Any) -> Any:
    return model.wrapped.client._client


@pytest.fixture
def config(monkeypatch: pytest.MonkeyPatch) -> RuntimeConfig:
    entry = {"base_url": "http://127.0.0.1:9/v1", "api_key_env": "OWN_KEY"}
    monkeypatch.setenv("OWN_KEY", "for-this-test")
    monkeypatch.setenv(
        "CHAT_MODELS", json.dumps([{"id": one, **entry} for one in ("a", "b")])
    )
    return RuntimeConfig()


@pytest.mark.spec("ARBORA-HOST-R053.4")
def test_two_models_share_one_client_and_read_no_certificates(
    config: RuntimeConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    load_model_library(config)

    def reads(*_given: Any, **_named: Any) -> Any:
        raise AssertionError("the certificates are read again")

    monkeypatch.setattr("httpcore2.default_ssl_context", reads)
    models = model_resolver(lambda _name: None, config, TreeBudgets(lambda: None))

    async def made() -> list[Any]:
        return [_client_of(models(name)) for name in ("a", "b", "a")]

    first, second, third = asyncio.run(made())
    assert first is second is third
    assert isinstance(first, httpx2.AsyncClient)


@pytest.mark.spec("ARBORA-HOST-R053.4")
def test_another_loop_gets_its_own_client(config: RuntimeConfig) -> None:
    models = model_resolver(lambda _name: None, config, TreeBudgets(lambda: None))

    async def made() -> Any:
        return _client_of(models("a"))

    assert asyncio.run(made()) is not asyncio.run(made())
