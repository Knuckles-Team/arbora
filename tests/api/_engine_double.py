"""A structural engine double for operations that wait on an unreleased method.

The double declares the methods and request shapes a newer engine serves, so the
guard in ``arbora.pin_lag.medulla`` passes, and answers each from a handler. The
operation under test is the real one: only the engine behind it is replaced.
"""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig

Handler = Callable[[dict[str, Any]], Any]


class EngineDouble:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        self.handlers: dict[str, Handler] = {}
        self.sent: list[tuple[str, dict[str, Any], bool]] = []
        self.tenant = ""

    def serve(
        self,
        method: str,
        handler: Handler,
        *models: str,
        sender: tuple[str, str] | None = None,
    ) -> None:
        import medulla.generated as generated
        from medulla.generated import models as generated_models

        self.handlers[method] = handler
        declared = frozenset(generated.METHOD_IDS) | frozenset(self.handlers)
        self.monkeypatch.setattr(generated, "METHOD_IDS", declared)
        self._declare_sender(sender)
        for name in models:
            self.monkeypatch.setattr(generated_models, name, object, raising=False)

    def _declare_sender(self, sender: tuple[str, str] | None) -> None:
        """Declare a generated sender the pinned release lacks (``(module, name)``)."""
        import importlib

        for module_name, name in (sender,) if sender else ():
            module = importlib.import_module(f"medulla.generated.{module_name}")
            self.monkeypatch.setattr(module, name, lambda *a, **k: None, raising=False)

    def install(self, module: Any = None) -> None:
        """Answer every ``engine_send`` of the host from the handlers.

        ``module`` is accepted for the older call sites and ignored: the door's
        modules each bind ``engine_send``, so every binding is replaced.
        """

        from arbora.api.ops import engine_calls

        passthrough = engine_calls.engine_send

        async def send(
            context: Any,
            method: str,
            params: dict[str, Any],
            *,
            idempotent: bool = False,
        ) -> Any:
            if method not in self.handlers:
                return await passthrough(context, method, params, idempotent=idempotent)
            self.sent.append((method, params, idempotent))
            self.tenant = str(context.caller.tenant)
            return self.handlers[method](params)

        patch_engine_send(self.monkeypatch, send)
        self._serve_process()

    def _serve_process(self) -> None:
        """Answer the records of arbora's own process from the same handlers."""
        from arbora.api.ops.person_records import TenantRecords

        passthrough = TenantRecords._send

        async def kept(
            records: Any, method: str, params: dict[str, Any], scope: str
        ) -> Any:
            if method not in self.handlers:
                return await passthrough(records, method, params, scope)
            self.sent.append((method, params, False))
            self.tenant = str(records._context.caller.tenant)
            return self.handlers[method](params)

        self.monkeypatch.setattr(TenantRecords, "_send", kept)


def patch_engine_send(monkeypatch: pytest.MonkeyPatch, send: Any) -> None:
    """Replace every binding of ``engine_send`` in the host with ``send``."""
    _patch_bindings(monkeypatch, "engine_send", send)


def patch_process_send(monkeypatch: pytest.MonkeyPatch, send: Any) -> None:
    """The same for ``engine_send_as_process``, the sends with a right of arbora."""
    _patch_bindings(monkeypatch, "engine_send_as_process", send)


def _patch_bindings(monkeypatch: pytest.MonkeyPatch, attribute: str, new: Any) -> None:
    import sys

    from arbora.api.ops import engine_calls

    original = getattr(engine_calls, attribute)
    monkeypatch.setattr(engine_calls, attribute, new)
    for name, module in list(sys.modules.items()):
        if name.startswith("arbora.") and getattr(module, attribute, None) is original:
            monkeypatch.setattr(module, attribute, new)


def fresh_config(config: RuntimeConfig | None) -> RuntimeConfig:
    """The given config, or a fresh one that shares no state."""
    return config if config is not None else RuntimeConfig()


def context(
    tenant: str = "tenant:one",
    scopes: frozenset[str] = frozenset(),
    key: str = "k",
    config: RuntimeConfig | None = None,
) -> Any:
    caller = SimpleNamespace(
        tenant=tenant,
        effective_scopes=scopes,
        principal="principal:one",
        principal_kind="human",
        delegated=False,
        session=SimpleNamespace(
            actor=SimpleNamespace(
                actor_id="principal:one",
                actor_type="human",
                authenticated=True,
                delegated=False,
                verified_service=False,
            )
        ),
        engine_claims={
            "agent_id": "agent:one",
            "principal": "principal:one",
            "tenant": tenant,
            "audience": "arbora",
            "policy_version": "p1",
            "scopes": [],
        },
    )
    return SimpleNamespace(
        caller=caller,
        idempotency_key=key,
        services={"config": fresh_config(config)},
        operation_services=None,
    )
