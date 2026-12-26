"""No place that stores or sends a call holds a secret of it (ARBORA-A2A-R022.5).

One call goes through the served pipeline. Its handler says the secret in every place that
arbora writes to: a log line, an error text, a message to a person, the kept steps.
"""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import Any

import pytest
from test_fleet_call_action_class import _call, _run, _served
from test_invoke_governance import fleet_decision

from arbora.access.action_policy import ActionRequest, _shown_params
from arbora.api.domain.mcp_server.effect_journal import _encode_outcome
from arbora.api.invoke.audit import kept_outcome
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.screening import screen_settings
from arbora.api.ops.run_steps import _kept_tasks
from arbora.api.registry import Confirm, Effect
from arbora.core.call_secrets import MASK, call_secrets
from arbora.core.settings import RuntimeConfig
from arbora.fleet.catalog_items import (
    CatalogItem,
    _live_declaration,
    _with_engine_tool_contract,
)
from arbora.messaging.action_dispatch import NotificationSpec, send_notification
from arbora.security import error_surface
from arbora.security.operation_result import OpError, OpResult

pytestmark = pytest.mark.spec("ARBORA-A2A-R022.5")

SECRET = "blue garden wall"
logger = logging.getLogger("arbora.tests.secrets")


class _Places:
    """Everything that a call can write to, except the pipeline's own records."""

    def __init__(self) -> None:
        self.messages: list[str] = []
        self.kept: list[Any] = []

    def notify(self, _spec: Any, message: str) -> dict[str, Any]:
        self.messages.append(message)
        return {"delivered": True}

    async def says_it_everywhere(self) -> dict[str, Any]:
        logger.warning("opened with %s", SECRET)
        logger.warning("opened with {%s}", {"code": SECRET})
        step = {"status": "completed", "output": f"used {SECRET}"}
        self.kept.append(
            _kept_tasks({"tasks": {"one": step}}, screen_settings(RuntimeConfig()))
        )
        spec = NotificationSpec(channel="default", recipient="p")
        send_notification(spec, f"opened with {SECRET}", self)
        try:
            raise ValueError(f"no door for {SECRET}")
        except ValueError as fault:
            logger.warning("it failed", exc_info=True)
            error_surface._record_error_detail(
                "ref-1", error_class="x", failing_layer="y", exc=fault
            )
        return {"value": 1}


def _served_with(places: _Places, secret: frozenset[str] | None) -> Any:
    async def decide(*_: Any) -> Any:
        return fleet_decision(
            effect=Effect.WRITE, confirm=Confirm.NONE, secret_arguments=secret
        )

    served = _served(fleet_effect=decide)
    served.runtime.on_dispatch = places.says_it_everywhere
    return served


@pytest.mark.parametrize(
    ("arguments", "declared"),
    [
        ({"pin_value": SECRET}, frozenset({"pin_value"})),
        ({"door": {"password": SECRET}}, None),
    ],
    ids=["declared", "by name"],
)
def test_no_place_holds_a_secret_of_the_call(
    arguments: dict[str, Any],
    declared: frozenset[str] | None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    places = _Places()
    served = _served_with(places, declared)
    call = {**_call(), "arguments": arguments}
    with caplog.at_level(logging.DEBUG):
        assert _run(served, call).code == "OK"
    detail = error_surface.resolve_error_detail("ref-1")
    assert detail is not None and "ValueError" in detail["traceback"]
    held = {
        "audit": served.audit.events,
        "plans and approvals": served.leases.rows,
        "log": caplog.text,
        "messages": places.messages,
        "kept steps": places.kept,
        "error detail": detail,
    }
    assert places.messages and places.kept and "opened with" in caplog.text
    assert [
        name for name, one in held.items() if SECRET in json.dumps(one, default=repr)
    ] == []
    # The connector itself got the value.
    assert SECRET in repr(served.runtime.calls)


def test_a_refusal_after_the_call_does_not_hold_it_either(
    caplog: pytest.LogCaptureFixture,
) -> None:
    served = _served_with(_Places(), frozenset({"pin_value"}))

    async def refused() -> dict[str, Any]:
        logger.error("refused %s", SECRET)
        raise OperationRefused("INVALID_ARGUMENT", {"reason": f"bad {SECRET}"})

    served.runtime.on_dispatch = refused
    outcome = _run(served, {**_call(), "arguments": {"pin_value": SECRET}})
    assert outcome.code == "INVALID_ARGUMENT"
    assert SECRET not in caplog.text and SECRET not in repr(served.audit.events)


def test_the_kept_result_of_an_own_operation_holds_no_secret() -> None:
    """A repeat of the call reads it, and nothing removes it."""
    with call_secrets() as secrets:
        secrets.learn([SECRET])
        kept = _encode_outcome(kept_outcome(OpResult({"said": f"x {SECRET}"})))
        failed = _encode_outcome(
            kept_outcome(OpError("INVALID_ARGUMENT", {"reason": SECRET}))
        )
    assert kept["value"] == {"said": f"x {MASK}"}
    assert failed["details"] == {"reason": MASK}


def test_a_policy_decision_is_stored_without_the_secret() -> None:
    with call_secrets() as secrets:
        secrets.learn([SECRET])
        request = ActionRequest("open", "door", params={"pin_value": SECRET})
        assert SECRET not in _shown_params(request)


@pytest.mark.parametrize("makes", [True, False])
def test_the_catalog_knows_which_tool_answers_with_a_new_secret(makes: bool) -> None:
    field = {"type": "string", **({"x-secret-bearing": True} if makes else {})}
    body = {"input_schema": {}, "output_schema": {"properties": {"token": field}}}
    provided = SimpleNamespace(
        content=SimpleNamespace(body=json.dumps(body).encode()),
        entry=SimpleNamespace(tool_hints={}, entry_revision="1"),
    )
    server = SimpleNamespace(component=SimpleNamespace(entry_revision="1"))
    item = CatalogItem("fleet:tool:s/t", "tool", "t", "", server="s")
    assert _with_engine_tool_contract(item, provided, server).mints is makes
    meta = {"returnsSecret": True} if makes else {}
    assert _live_declaration({"_meta": meta, "meta": meta}, "tool")["mints"] is makes
