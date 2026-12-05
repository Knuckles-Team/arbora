"""The thin ``setup-config inventory`` subcommand (ARBORA-DEPLOY-R604.6)."""

from __future__ import annotations

import ast
import inspect
import json
from collections.abc import Mapping
from typing import Any

import pytest

from arbora.client import http as client_http
from arbora.client._models import registry_digest
from arbora.client.http import OperationError
from arbora.deployment import cli

PREVIEW = {
    "current_state": "serving",
    "next_state": "draining",
    "violations": [],
    "inventory_digest": "sha256:" + "a" * 64,
}


class _Door:
    """The served door: it answers the check, then plans, then applies."""

    def __init__(self, refuse_with: str | None = None) -> None:
        self.refuse_with = refuse_with
        self.sent: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    async def invoke(
        self,
        _transport: Any,
        op_id: str,
        params: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
    ) -> Mapping[str, Any]:
        self.sent.append((op_id, dict(params), dict(headers or {})))
        meta = {"registry_digest": registry_digest()}
        if op_id == "inventory.endpoints.check":
            if self.refuse_with == "ENDPOINT_TRANSITION_ILLEGAL" and "event" in params:
                raise OperationError(self.refuse_with, {})
            return {
                "ok": True,
                "result": {"entries": [], "violations": [], "preview": PREVIEW},
                "meta": meta,
            }
        if "Arbora-Plan-Ref" not in (headers or {}):
            raise OperationError(
                "CONFIRMATION_REQUIRED", {"details": {"plan_ref": "arbora_plan:x"}}
            )
        if self.refuse_with:
            raise OperationError(self.refuse_with, {})
        return {"ok": True, "result": {"state": "draining"}, "meta": meta}


@pytest.fixture
def door(monkeypatch: pytest.MonkeyPatch) -> _Door:
    served = _Door()
    monkeypatch.setattr(
        client_http.HttpTransport,
        "invoke",
        lambda self, op_id, params, headers=None: served.invoke(
            self, op_id, params, headers
        ),
    )
    monkeypatch.setenv("ARBORA_TOKEN", "tok")
    monkeypatch.setenv("ARBORA_URL", "https://arbora.example")
    return served


@pytest.mark.spec("ARBORA-DEPLOY-R604.6")
def test_exit_codes_match_the_refusals_and_the_handler_holds_no_logic(
    door: _Door, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["inventory", "check"]) == 0
    assert cli.main(["inventory", "transition", "h", "s", "drain", "--yes"]) == 0
    ops = [op for op, _p, _h in door.sent]
    assert ops == [
        "inventory.endpoints.check",
        "inventory.endpoints.check",
        "inventory.endpoints.transition",
        "inventory.endpoints.transition",
    ]
    planned, applied = door.sent[2], door.sent[3]
    assert planned[1]["inventory_digest"] == PREVIEW["inventory_digest"]
    assert applied[2]["Arbora-Plan-Ref"] == "arbora_plan:x"
    assert applied[2]["Idempotency-Key"] == planned[2]["Idempotency-Key"]
    for code, exit_code in (
        ("ENDPOINT_TRANSITION_ILLEGAL", 2),
        ("ROUTING_RULE_BROKEN", 3),
        ("INVENTORY_STALE", 1),
    ):
        door.refuse_with = code
        assert (
            cli.main(["inventory", "transition", "h", "s", "drain", "--yes"])
            == exit_code
        )
        assert json.loads(capsys.readouterr().out.splitlines()[-1])["code"] == code

    tree = ast.parse(inspect.getsource(cli._run_inventory))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    } | {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }
    assert not any("service_endpoints" in name for name in imported)


@pytest.mark.spec("ARBORA-DEPLOY-R604.6")
def test_an_unconfirmed_transition_sends_nothing_to_apply(
    door: _Door, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    assert cli.main(["inventory", "transition", "h", "s", "drain"]) == 1
    assert [op for op, _p, _h in door.sent] == ["inventory.endpoints.check"]
