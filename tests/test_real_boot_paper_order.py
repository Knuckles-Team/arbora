"""A signed-in person sends a paper order for the own account through a served arbora.

The venue is a stand-in connector; arbora, the engine and the sign-in are real. The person
acts with their own rights, and no other account is read or ordered for.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from arbora.fleet.not_ready import Reading
from tests import test_real_boot
from tests._boot_venue_connector import ACCOUNT
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
    enter_people,
)
from tests.test_real_boot import (
    CONNECTOR,
    FIXTURES,
    TENANT,
    _booted_stack,
    _wait,
    pytestmark,
)
from tests.test_real_boot_governance import PERSON_ROLES, Door, _write_rule

__all__ = ["pytestmark"]

VENUE = ("_boot_venue_connector.py", *FIXTURES[0][1:])
TRADES = (*PERSON_ROLES, "finance:read", "finance:propose-order")
ORDER_TOOL = f"fleet.call:{CONNECTOR}:venue_submit"
ORDER = {"account_id": ACCOUNT, "symbol": "VTI", "side": "buy", "qty": 2.0}


@pytest.fixture(scope="module")
def people() -> Iterator[dict[str, Any]]:
    held: dict[str, Any] = {}

    def two_people(value: dict[str, Any]) -> None:
        held["issuer"] = value["issuer"]
        asyncio.run(_prepare(Runtime(value), value["signer_key"]))
        asyncio.run(enter_people(Runtime(value), OWNER, AGENT))
        # Without an operator's rule for the order tool no order leaves arbora.
        asyncio.run(_write_rule(Runtime(value), ORDER_TOOL, 1))

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(test_real_boot, "FIXTURES", (VENUE, *FIXTURES[1:]))
        with _booted_stack(
            before_serve=two_people, signer_grants=(f"tenant:{TENANT}",)
        ) as stack:
            issuer = held["issuer"]
            yield {
                "trades": Door(stack, lambda: issuer.token(AGENT, roles=TRADES)),
                "decides": Door(stack, lambda: issuer.token(OWNER, roles=TRADES)),
                "stack": stack,
            }


def positions(people: dict[str, Any], account: str) -> Any:
    """The answer once arbora has read the connector; until then it says to come again."""
    answers: list[Any] = []

    def read() -> bool:
        asked = {"account_id": account}
        answers.append(people["trades"].post("positions.list", asked))
        said = answers[-1].text
        return not any(word in said for word in (Reading.BEING_READ, "NO_DECLARATIONS"))

    logs = people["stack"]["logs"]
    _wait(read, timeout=60, what="the first read of the connector", logs=logs)
    return answers[-1]


def held_symbols(people: dict[str, Any]) -> list[str]:
    answer = positions(people, ACCOUNT)
    assert answer.status_code == 200, answer.text + people["stack"]["logs"]()[-3000:]
    return [item["symbol"] for item in answer.json()["result"]["value"]["items"]]


def ordered(people: dict[str, Any], order: dict[str, Any]) -> Any:
    """The answer to an order after its plan and the approval that it asks for."""
    key = {"Idempotency-Key": uuid.uuid4().hex}
    door = people["trades"]
    planned = door.post("orders.paper_submit", order, **key).json()["error"]
    assert "plan_ref" in planned["details"], planned
    key["Arbora-Plan-Ref"] = planned["details"]["plan_ref"]
    answer = door.post("orders.paper_submit", order, **key)
    if answer.status_code != 200 and "approval_id" in answer.text:
        _approve(people["decides"], answer.json()["error"]["details"]["approval_id"])
        answer = door.post("orders.paper_submit", order, **key)
    return answer


def _approve(door: Door, approval_id: str) -> None:
    item = door.answer("approvals.get", {"approval_id": approval_id})["item"]
    assert json.loads(item["request"]["arguments"])["symbol"] == ORDER["symbol"]
    decision = {"decision": "approved", "reason": "read"}
    decision |= {"approval_id": approval_id, "plan_digest": item["plan_digest"]}
    door.answer("approvals.decide", decision, **{"Idempotency-Key": uuid.uuid4().hex})


@pytest.mark.spec("ARBORA-OPS-R017.2", "ARBORA-DATA-MARKET-R003.7")
def test_a_person_orders_on_paper_for_the_own_account_and_no_other(
    people: dict[str, Any],
) -> None:
    assert held_symbols(people) == []
    foreign = {"account_id": "somebody-else"}
    refused = positions(people, "somebody-else")
    assert refused.json()["error"]["code"] == "SUBJECT_ACCESS_DENIED", refused.text
    refused = ordered(people, {**ORDER, **foreign})
    assert refused.json()["error"]["code"] == "SUBJECT_ACCESS_DENIED", refused.text
    assert held_symbols(people) == []

    done = ordered(people, ORDER)
    assert done.status_code == 200, done.text + people["stack"]["logs"]()[-3000:]
    assert done.json()["result"]["value"]["mode"] == "paper"
    assert held_symbols(people) == [ORDER["symbol"]]
