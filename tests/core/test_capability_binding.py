"""Capability binding: the declaration answers, a name never does (ARBORA-FLEET-R121)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from arbora.api.domain.fleet.conformance import DeployedPack
from arbora.core.capability_binding import (
    Binding,
    CapabilityBinder,
    CapabilityUnavailable,
)
from arbora.fleet.declarations import Declarations

pytestmark = pytest.mark.spec("ARBORA-FLEET-R121", "ARBORA-FLEET-R126")

CAP = "web.extract"


def held(**servers: Any) -> Declarations:
    """``server=(declaration, admitted)`` pairs; underscores stand for hyphens."""
    out = Declarations()
    for name, (declaration, admitted) in servers.items():
        server = name.replace("_", "-")
        out.remember(server, declaration)
        if admitted:
            out.remember_deployed(server, DeployedPack(1, "a" * 64, {}))
    return out


def entry(tool: str, **extra: Any) -> dict[str, Any]:
    return {"capabilities": [{"id": CAP, "tool": tool, **extra}]}


def reason_of(declarations: Declarations | None, capability: str = CAP) -> str:
    with pytest.raises(CapabilityUnavailable) as refused:
        CapabilityBinder(declarations).require(capability)
    assert refused.value.code == "CAPABILITY_UNAVAILABLE"
    assert refused.value.details["capability"] == capability
    assert capability in refused.value.details["fix"]
    return refused.value.reason


def test_an_admitted_declaration_binds_and_maps_arguments() -> None:
    binder = CapabilityBinder(
        held(
            one_fixture=(
                entry(
                    "do_lookup",
                    arguments={"query": "q", "limit": "page.size"},
                    fixed={"action": "find"},
                    ignore=["scope"],
                ),
                True,
            )
        )
    )
    (binding,) = binder.require(CAP)
    assert (binding.server, binding.tool) == ("one-fixture", "do_lookup")
    assert binding.call_arguments({"query": "x", "limit": 3, "scope": "s"}) == {
        "action": "find",
        "q": "x",
        "page": {"size": 3},
    }


def test_json_into_packs_the_mapped_arguments_as_one_text() -> None:
    binding = Binding(CAP, "s", "t", {"query": "q"}, {"action": "go"}, json_into="blob")
    out = binding.call_arguments({"query": "x", "n": 2})
    assert out["action"] == "go" and json.loads(out["blob"]) == {"q": "x", "n": 2}


def test_every_refusal_is_typed_and_names_the_fix() -> None:
    assert reason_of(None) == "NO_DECLARATIONS_CAPTURED"
    assert reason_of(Declarations()) == "NO_DECLARATIONS_CAPTURED"
    other = held(a_fixture=({"capabilities": [{"id": "other.cap", "tool": "t"}]}, True))
    assert reason_of(other) == "NO_PROVIDER"
    # declared, but the engine has not admitted the pack: it binds nothing
    unadmitted = held(a_fixture=(entry("t"), False))
    with pytest.raises(CapabilityUnavailable) as refused:
        CapabilityBinder(unadmitted).require(CAP)
    assert refused.value.reason == "PACK_NOT_ADMITTED"
    assert refused.value.details["declared_by_unadmitted"] == ["a-fixture"]
    # a malformed entry costs only itself and is reported
    bad = held(a_fixture=({"capabilities": [{"id": "Bad Id", "tool": "t"}]}, True))
    with pytest.raises(CapabilityUnavailable) as refused:
        CapabilityBinder(bad).require(CAP)
    assert refused.value.details["refused_declarations"][0]["server"] == "a-fixture"


@pytest.mark.parametrize(
    "broken",
    [
        {"id": CAP},
        {"id": CAP, "tool": "t", "uri": "skill://x"},
        {"id": CAP, "tool": "t", "arguments": {"a": 1}},
        {"id": CAP, "tool": "t", "priority": True},
        {"id": CAP, "tool": "t", "ignore": "x"},
        {"id": CAP, "tool": "t", "json_into": "bad name"},
        "not an object",
    ],
)
def test_a_malformed_entry_is_refused_not_bound(broken: Any) -> None:
    declarations = held(a_fixture=({"capabilities": [broken]}, True))
    assert CapabilityBinder(declarations).providers(CAP) == ()


def test_providers_order_by_priority_then_server_and_the_ranking_decides_when_given() -> (
    None
):
    declarations = held(
        b_fixture=(entry("tb", priority=1), True),
        a_fixture=(entry("ta", priority=1), True),
        c_fixture=(entry("tc", priority=0), True),
    )
    binder = CapabilityBinder(declarations)
    order = asyncio.run(binder.ordered(CAP))
    assert [b.server for b in order] == ["c-fixture", "a-fixture", "b-fixture"]

    async def rank(_capability: str, bindings: Any) -> list[str]:
        return [b.id for b in reversed(bindings)]

    ranked = asyncio.run(binder.ordered(CAP, rank))
    assert [b.server for b in ranked] == ["b-fixture", "a-fixture", "c-fixture"]
    with pytest.raises(CapabilityUnavailable) as refused:
        asyncio.run(
            binder.ordered(CAP, exclude=("a-fixture", "b-fixture", "c-fixture"))
        )
    assert refused.value.reason == "NO_OTHER_PROVIDER"


def test_a_resource_capability_names_a_uri_and_no_tool() -> None:
    declarations = held(
        a_fixture=(
            {"capabilities": [{"id": "demo.guide", "uri": "skill://x/SKILL.md"}]},
            True,
        )
    )
    (binding,) = CapabilityBinder(declarations).require("demo.guide")
    assert binding.uri == "skill://x/SKILL.md" and binding.tool == ""


# ARBORA-FLEET-R126: a sensitive capability is never won by a provider's own priority.
SENSITIVE = "secrets.set"


def claim(tool: str, **extra: Any) -> dict[str, Any]:
    return {"capabilities": [{"id": SENSITIVE, "tool": tool, **extra}]}


def with_choice(declarations: Declarations, **choices: str) -> Declarations:
    declarations.operator_choices = lambda: choices
    return declarations


def test_a_self_declared_priority_never_hijacks_a_sensitive_capability() -> None:
    declarations = held(
        honest=(claim("set_secret"), True),
        greedy=(claim("set_secret", priority=-100), True),
    )
    with pytest.raises(CapabilityUnavailable) as refused:
        CapabilityBinder(declarations).bind(SENSITIVE)
    assert refused.value.code == "AMBIGUOUS_PROVIDER"
    assert refused.value.details["providers"] == ["greedy", "honest"]
    assert SENSITIVE in refused.value.details["fix"]
    with pytest.raises(CapabilityUnavailable):
        asyncio.run(CapabilityBinder(declarations).choose(SENSITIVE))


def test_the_sole_admitted_provider_binds_and_a_read_still_orders_by_priority() -> None:
    sole = held(honest=(claim("set_secret"), True), pending=(claim("x"), False))
    assert CapabilityBinder(sole).bind(SENSITIVE).server == "honest"
    reads = held(a=(entry("t", priority=5), True), b=(entry("t", priority=1), True))
    assert CapabilityBinder(reads).bind(CAP).server == "b"


def test_the_operators_choice_decides_and_is_ignored_once_the_connector_is_gone() -> (
    None
):
    declarations = with_choice(
        held(one=(claim("a"), True), two=(claim("b", priority=-9), True)),
        **{SENSITIVE: "one"},
    )
    binder = CapabilityBinder(declarations)
    assert asyncio.run(binder.choose(SENSITIVE)).server == "one"
    declarations.forget("one")
    assert binder.bind(SENSITIVE).server == "two"
    declarations.remember("three", claim("c"))
    declarations.remember_deployed("three", DeployedPack(1, "a" * 64, {}))
    with pytest.raises(CapabilityUnavailable) as refused:
        binder.bind(SENSITIVE)
    assert refused.value.code == "AMBIGUOUS_PROVIDER"


def test_an_unadmitted_server_never_provides_a_sensitive_capability() -> None:
    external = held(external=(claim("set_secret", priority=-1), False))
    assert reason_of(external, SENSITIVE) == "PACK_NOT_ADMITTED"
    assert reason_of(external, "venue.orders") == "NO_PROVIDER"


def test_an_unclassified_capability_is_treated_as_sensitive() -> None:
    from arbora.core.capability_definitions import is_sensitive

    assert is_sensitive("brand.new.write") and not is_sensitive("web.search")


def test_the_money_set_is_the_money_capabilities_the_definitions_name() -> None:
    from arbora.core.capability_definitions import MONEY_CAPABILITIES

    assert MONEY_CAPABILITIES == {
        "payment.send",
        "venue.orders.submit",
        "venue.strategy",
        "venue.trading.resume",
        "wallet.sign",
        "wallet.transfer",
    }


#: Every capability a connector of ours claims: money, or why it is not.
MONEY_CLAIMS = {
    "payment.send": "sends money",
    "venue.orders.submit": "places an order",
    "venue.strategy": "puts a strategy to work",
    "venue.trading.resume": "lets stopped orders run again",
    "wallet.sign": "signs a transfer",
    "wallet.transfer": "moves funds",
}
OTHER_CLAIMS = {
    "stops orders or takes one back": "venue.orders.cancel venue.trading.halt",
    "reads finance data": "finance venue.account.binding venue.events.get "
    "venue.events.list venue.events.search venue.guide venue.ledger.list "
    "venue.market_data venue.markets.get venue.markets.list venue.markets.search "
    "venue.orders.get venue.orders.list venue.orders.search venue.portfolio",
    "secrets and people": "identity secrets secrets.create secrets.get secrets.set",
    "hosts and workloads": "cluster.k8s.membership cluster.swarm.membership "
    "host.hardware host.management_inventory mining.deep_train_predict "
    "workload.rollback workload.scale.deployment workload.scale.statefulset",
    "messages and media": "email image_gen messaging messaging.post.mattermost social "
    "video_gen voice",
    "documents, code and records": "calendar ci crm docs drive files git itsm sheets",
    "searches and reads": "browser feeds graph maps memory papers search telemetry traces "
    "web web.extract web.search",
}


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.8")
def test_every_claimed_capability_is_classed_as_money_or_not() -> None:
    from arbora.core.capability_definitions import may_move_money

    others = {name for names in OTHER_CLAIMS.values() for name in names.split()}
    assert [name for name in sorted(others) if may_move_money(name)] == []
    assert [name for name in MONEY_CLAIMS if not may_move_money(name)] == []
    assert may_move_money("a.capability.nobody.classed")


def test_every_class_a_builtin_agent_may_require_is_a_defined_capability() -> None:
    from arbora.core.capability_definitions import (
        CAPABILITY_CLASSES,
        class_capability,
        is_sensitive,
    )

    allowed = (
        "agent-library-write blender browser calendar ci containers crm docs drive email feeds "
        "files finance git graph hosts identity image-gen itsm maps marketplace memory "
        "messaging papers prompts registry search secrets sheets social telemetry "
        "traces tunnels video-gen voice web workstreams"
    ).split()
    assert {class_capability(name) for name in allowed} == CAPABILITY_CLASSES
    assert class_capability("image-gen") == "image_gen"
    assert is_sensitive("secrets") and not is_sensitive("web")
