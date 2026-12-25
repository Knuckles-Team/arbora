"""The stored action rules count for a person who cannot see them, on a real engine."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import msgpack
import pytest
from medulla.generated import send_by_id

from arbora.access import action_policy as ap
from arbora.access.action_rules import stored_rules, stored_rules_async
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import action_rule_admin
from arbora.security.session import use_session
from tests.access.test_governance_writers_real_engine import (
    TENANT,
    TENANT_GRAPH,
    Host,
    _engine_process,
    _prepare,
)
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-OPS-R918.34"),
]

COUNT = 250


def _rule(number: int) -> dict[str, Any]:
    label = {"type": "governance_rule", "node_type": "governance_rule"}
    place = {"scope": "action_policy", "kind": "restart", "target": f"host-{number}"}
    return {**label, **place, "tier": "forbidden"}


async def _write(host: Host, number: int, **content: Any) -> None:
    body = msgpack.packb({**_rule(number), **content})
    params = {"node_id": f"rule:{number:04}", "properties_msgpack": body}
    scopes = frozenset({"kg:write", "node:write"})
    async with host.runtime.as_service(TENANT, required_scopes=scopes) as client:
        await send_by_id(client, "AddNode", params, TENANT_GRAPH)


def _reason(host: Host, number: int) -> str:
    request = ap.ActionRequest(kind="restart", target=f"host-{number}", source="test")
    return ap.ActionPolicy(engine=host.engine).evaluate(request).reason


@contextmanager
def _operator(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    with monkeypatch.context() as patch:
        patch.setattr(action_rule_admin, "_require_operator", lambda _context: None)
        yield


async def _listed(host: Host) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    after = ""
    while True:
        answer = await host.handled("policy.action_rules.list", {"after": after})
        found |= {rule["rule_id"]: rule for rule in answer["value"]["rules"]}
        after = answer["value"]["next"]
        if not after:
            return found


async def _scenario(stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    host = Host(stack)
    await _prepare(host.runtime, stack["signer_key"])
    for number in range(COUNT):
        await _write(host, number)
    with use_session(host.person):
        whole = await asyncio.to_thread(stored_rules, host.engine)
        same = await stored_rules_async(host.engine, session=host.person)
        assert await asyncio.to_thread(_reason, host, COUNT - 1) == "tier forbidden"
    assert len(whole.rules) == COUNT and whole.digest == same.digest

    await _write(host, 7, tier="forbiden")
    with use_session(host.person):
        assert "'rule:0007'" in await asyncio.to_thread(_reason, host, 7)
        assert await asyncio.to_thread(_reason, host, 8) == "tier forbidden"

    with pytest.raises(OperationRefused):
        await host.handled("policy.action_rules.list", {"after": ""})
    with _operator(monkeypatch):
        rules = await _listed(host)
        assert len(rules) == COUNT
        broken = rules["rule:0007"]
        assert broken["state"] == "damaged" and rules["rule:0008"]["state"] == "sound"
        wrong = {"rule_id": "rule:0007", "effect": rules["rule:0008"]["effect"]}
        with pytest.raises(OperationRefused) as refused:
            await host.handled("policy.action_rules.remove", wrong)
        assert refused.value.code == "REVISION_CONFLICT"
        right = {"rule_id": "rule:0007", "effect": broken["effect"]}
        removed = await host.handled("policy.action_rules.remove", right)
        assert len(await _listed(host)) == COUNT - 1

    record = removed["value"]["record"]
    assert record["tier"] == "forbiden" and record["target"] == "host-7"
    assert record["removed_by"] == host.person.actor.actor_id
    with use_session(host.person):
        after = await asyncio.to_thread(stored_rules, host.engine)
    assert after.damaged == () and len(after.rules) == COUNT - 1
    await _removable_while_all_is_held(host, monkeypatch)


async def _removable_while_all_is_held(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rule without a legible target holds everything, and a person ends that."""
    await _write(host, 9, target=["host-9"])
    with use_session(host.person):
        assert "'rule:0009'" in await asyncio.to_thread(_reason, host, 8)
    with _operator(monkeypatch):
        broken = (await _listed(host))["rule:0009"]
        params = {"rule_id": "rule:0009", "effect": broken["effect"]}
        await host.handled("policy.action_rules.remove", params)
    with use_session(host.person):
        assert await asyncio.to_thread(_reason, host, 8) == "tier forbidden"


def test_a_person_is_held_by_rules_that_only_the_process_sees(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _engine_process() as stack:
        asyncio.run(_scenario(stack, monkeypatch))
