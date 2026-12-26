"""One caller starts a bounded number of runs per day (ARBORA-A2A-R001.2.2.3)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.a2a.run_limit import RunLimit
from arbora.core.a2a_errors import A2ARunLimitReached
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import RunOriginRegistry
from arbora.security.actor_context import ActorType
from tests.a2a._door import answer_of

pytestmark = pytest.mark.spec("ARBORA-A2A-R001.2.2.3")


def _caller(kind: ActorType, tenant: str = "tenant:one") -> Any:
    return SimpleNamespace(tenant=tenant, actor=SimpleNamespace(actor_type=kind))


PERSON = _caller(ActorType.HUMAN)
SERVICE = _caller(ActorType.AUTOMATED_SERVICE)


def test_the_run_over_the_limit_waits_and_no_other_caller_is_touched() -> None:
    now = [0.0]
    limit = RunLimit(per_person=2, per_service=3, clock=lambda: now[0])
    for _ in range(2):
        limit.admit(PERSON, "one")
    with pytest.raises(A2ARunLimitReached) as refused:
        limit.admit(PERSON, "one")
    assert (refused.value.limit, refused.value.retry_after_s) == (2, 43_200)

    limit.admit(PERSON, "two")
    limit.admit(_caller(ActorType.HUMAN, "tenant:two"), "one")
    for _ in range(3):
        limit.admit(SERVICE, "workflow")
    with pytest.raises(A2ARunLimitReached) as refused:
        limit.admit(SERVICE, "workflow")
    assert refused.value.limit == 3

    now[0] = 43_200.0
    limit.admit(PERSON, "one")
    with pytest.raises(A2ARunLimitReached):
        limit.admit(PERSON, "one")


def test_the_deployment_sets_both_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    plain = RuntimeConfig()
    assert plain.a2a_runs_per_person_per_day == 1_000
    assert plain.a2a_runs_per_service_per_day == 1_000
    monkeypatch.setenv("A2A_RUNS_PER_PERSON_PER_DAY", "1")
    monkeypatch.setenv("A2A_RUNS_PER_SERVICE_PER_DAY", "2")
    limit = RunLimit.of(RuntimeConfig())
    limit.admit(PERSON, "one")
    with pytest.raises(A2ARunLimitReached):
        limit.admit(PERSON, "one")
    limit.admit(SERVICE, "workflow")
    limit.admit(SERVICE, "workflow")


def test_the_refusal_names_the_limit_and_the_time_to_wait() -> None:
    answer = answer_of(A2ARunLimitReached(1_000, 87))
    assert answer.status_code == 429
    assert answer.headers["retry-after"] == "87"
    error = json.loads(bytes(answer.body))["error"]
    assert error["code"] == -32029
    assert "one day allows" in error["message"]
    told = error["data"]["error"]
    assert told["code"] == "RATE_LIMITED"
    assert told["details"] == {"limit_per_day": 1_000, "retry_after_s": 87}


def test_a_repeated_message_does_not_count_and_a_refused_one_records_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: list[str] = []

    class _Delegations:
        async def record(self, **run: Any) -> str:
            recorded.append(run["task_id"])
            return "a2a-run:" + run["task_id"]

    class _Principals:
        async def resolve(self, _session: Any) -> str:
            return "usr:one"

    known: dict[str, Any] = {}
    authority = WorkItemA2AAuthority(
        lambda: None,
        origins=RunOriginRegistry(),
        delegations=_Delegations(),
        principals=_Principals(),
        config=RuntimeConfig(),
    )
    authority.run_limit = RunLimit(per_person=1, per_service=1)
    monkeypatch.setattr(
        authority,
        "_admitted_item",
        lambda _engine, _session, task_id: known.get(task_id),
    )
    session = SimpleNamespace(
        tenant="acme",
        run_delegation="",
        run_operations=frozenset(),
        scopes={"kg:read", "kg:write"},
        require_scope=lambda _scope: None,
        actor=SimpleNamespace(
            actor_id="s",
            actor_type=ActorType.HUMAN,
            authority_mode="verified",
            credential_lease=None,
        ),
        engine_verified_context=lambda: {
            "principal": "s",
            "agent_id": "s",
            "tenant": "acme",
            "audience": "a",
            "roles": ["r"],
            "scopes": ["kg:read", "kg:write"],
        },
    )

    def send(task_id: str) -> None:
        asyncio.run(
            authority._with_delegation(
                {},
                None,
                session=session,
                task_id=task_id,
                tools=("find", "act"),
                agent="helper",
            )
        )

    send("first")
    known["first"] = {"work_item_id": "first"}
    send("first")
    with pytest.raises(A2ARunLimitReached):
        send("second")
    assert recorded == ["first"]
