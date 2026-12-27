"""A person reads the approval rules that concern them (ARBORA-OPS-R918.43)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.approval_rules import rule_properties
from arbora.api.invoke.rule_origin import RuleOrigin, origin_properties, rule_node_id
from arbora.api.ops import approval_rule_list as listing
from arbora.api.ops.registry_factory import get_registry

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.43")

SCOPES = {"kg:read", "kg:write", "mcp:delegate", "approvals:read"}
SHOP = "fleet.call:shop:erase"
HIDDEN = "fleet.call:mailbox:erase"
#: One rule for each: what the person may call, what they may not, and two tools.
KINDS = {
    "preferences.set": RuleOrigin.OPERATOR,
    "policy.action_rules.remove": RuleOrigin.DEFAULT,
    SHOP: RuleOrigin.OPERATOR,
    HIDDEN: RuleOrigin.OPERATOR,
}


def _rules() -> list[list[Any]]:
    return [
        [
            rule_node_id("t1", kind),
            rule_properties(
                "t1",
                kind,
                role="operator",
                quorum=1,
                gate_class="production_qa",
                expiry_ms=60_000,
            )
            | origin_properties(origin, "human:bob", 1_700_000_000_000),
        ]
        for kind, origin in KINDS.items()
    ]


async def _listed(
    monkeypatch: pytest.MonkeyPatch, *roles: str, **params: str
) -> dict[str, dict[str, Any]]:
    preferences: Any = get_registry().get("preferences.set")

    async def send(*_args: Any, **_more: Any) -> Any:
        return _rules()

    async def allowed(_op: Any, _caller: Any) -> bool:
        return True

    async def offered(_op: Any, called: Any, _caller: Any) -> str:
        if called["server"] != "shop":
            raise PermissionError(called["server"])
        return "effect"

    monkeypatch.setattr(listing, "engine_send_as_process", send)
    caller = SimpleNamespace(
        tenant="t1",
        principal="human:ann",
        principal_kind="human",
        roles=roles,
        engine_claims={},
        delegated=False,
        own_process=False,
        local_way="",
        host_record=False,
        effective_scopes=frozenset(SCOPES | set(preferences.scopes)),
    )
    services = SimpleNamespace(
        registry=get_registry(),
        policy_gate=SimpleNamespace(check_op=allowed),
        fleet_effect=offered,
    )
    context = SimpleNamespace(caller=caller, operation_services=services)
    asked = {"after": "", "origin": "", **params}
    done = await listing.handle_rule_list(context, asked, None)  # type: ignore[arg-type]
    return {rule["action_kind"]: rule for rule in done["value"]["rules"]}


async def test_an_operator_reads_every_rule_and_who_set_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rules = await _listed(monkeypatch, "operator")
    assert set(rules) == set(KINDS)
    shop = rules[SHOP]
    assert shop["covers"] == "the tool erase of the server shop"
    said = (shop["origin"], shop["set_by"], shop["set_at_ms"], shop["expiry_ms"])
    assert said == ("operator", "human:bob", 1_700_000_000_000, 60_000)
    assert shop["above_every_bypass"] and shop["can_take_back"]
    own = rules["policy.action_rules.remove"]
    assert (own["origin"], own["set_by"], own["set_at_ms"]) == ("default", "", None)
    assert not own["above_every_bypass"] and not own["can_take_back"]


async def test_another_person_reads_the_rules_for_what_they_may_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rules = await _listed(monkeypatch, "person")
    assert set(rules) == {"preferences.set", SHOP}
    assert not any(rule["can_take_back"] for rule in rules.values())


async def test_the_list_is_narrowed_to_one_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rules = await _listed(monkeypatch, "operator", origin="default")
    assert set(rules) == {"policy.action_rules.remove"}
