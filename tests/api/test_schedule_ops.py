"""The schedule operations forward to the engine job scheduler (ARBORA-OPS-R022.2.6 to R022.2.11)."""

from __future__ import annotations

import contextlib
import json
from types import SimpleNamespace
from typing import Any

import medulla.generated as generated
import pytest

from arbora.api.errors import EngineRefusal
from arbora.api.invoke import OpResult, invoke
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import engine_calls as _engine
from arbora.api.ops import schedules
from arbora.api.registry import Confirm, Effect, Registry, Surface
from tests.api._support import bound_runtime, make_verified_caller
from tests.api.test_invoke_contract import setup_services

OPS = {op.id: op for op in schedules.operations()}


class _Client:
    """A structural double for a medulla client that serves the job scheduler."""

    authenticated = True

    def __init__(self, answer: Any = None, refuse: str | None = None) -> None:
        self.sent: list[tuple[str, Any, str]] = []
        self.claims: list[dict[str, Any]] = []
        self._answer = {"name": "nightly"} if answer is None else answer
        self._refuse = refuse

    def use_verified_context(self, claims: Any) -> Any:
        self.claims.append(dict(claims))
        return contextlib.nullcontext()

    async def _send(
        self, method: str, params: Any, graph: str, **_keywords: Any
    ) -> Any:
        self.sent.append((method, params, graph))
        if self._refuse is not None:
            from medulla import EngineResponseError

            raise EngineResponseError(self._refuse, "refused")
        return self._answer


def _context(client: _Client, monkeypatch: pytest.MonkeyPatch) -> Any:
    async def graph(_context: Any) -> str:
        return "tenant-content"

    monkeypatch.setattr(_engine, "caller_dispatch_graph", graph)
    monkeypatch.setattr(schedules, "caller_dispatch_graph", graph)
    caller = SimpleNamespace(
        tenant="tenant-a", principal="alice", engine_claims={"principal": "alice"}
    )
    return SimpleNamespace(
        caller=caller, client=client, idempotency_key="key-1", services={}
    )


def _serve(monkeypatch: pytest.MonkeyPatch, *extra: str) -> None:
    monkeypatch.setattr(
        generated,
        "METHOD_IDS",
        frozenset(generated.METHOD_IDS) | {"AnalyticsJob", *extra},
    )


def test_operations_declare_scopes_effects_and_keys() -> None:
    Registry(tuple(OPS.values()))
    for op_id in (
        "schedules.create",
        "schedules.update",
        "schedules.pause",
        "schedules.resume",
    ):
        assert OPS[op_id].scopes == {"loops:control"}
        assert OPS[op_id].effect is Effect.WRITE
        assert OPS[op_id].idempotency.name == "KEY_REQUIRED"
    assert OPS["schedules.runs"].scopes == {"loops:read", "jobs:write"}
    assert OPS["schedules.runs"].effect is Effect.READ
    assert OPS["schedules.delete"].effect is Effect.DESTRUCTIVE
    assert Surface.CONSOLE in OPS["schedules.delete"].surfaces


@pytest.mark.spec("ARBORA-OPS-R022.2.6")
@pytest.mark.asyncio
async def test_create_requires_loops_control_key_and_forwards_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _serve(monkeypatch)
    client = _Client()
    context = _context(client, monkeypatch)
    params = schedules.ScheduleWriteParams(
        name="nightly",
        task_kind="association.refresh",
        spec={"cron": {"minute": "0", "hour": "3"}},
        max_tokens=10,
    ).model_dump()
    answer = await schedules.handle_schedule(context, params, OPS["schedules.create"])
    assert answer == {"value": {"name": "nightly"}}
    method, sent, graph = client.sent[0]
    assert (method, graph) == ("AnalyticsJob", "tenant-content")
    body = sent["op"]["ScheduleCreate"]
    assert body["graph"] == "tenant-content" and body["max_tokens"] == 10
    assert "period_s" not in body
    assert client.claims == [{"principal": "alice"}]
    # The registry declares the scope and the key; the pipeline enforces both.
    assert OPS["schedules.create"].scopes == {"loops:control"}
    assert OPS["schedules.create"].idempotency.name == "KEY_REQUIRED"


@pytest.mark.spec("ARBORA-OPS-R022.2.6")
@pytest.mark.asyncio
async def test_absent_engine_method_fails_closed_with_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        generated, "METHOD_IDS", frozenset(generated.METHOD_IDS) - {"AnalyticsJob"}
    )
    context = _context(_Client(), monkeypatch)
    with pytest.raises(OperationRefused) as refused:
        await schedules.handle_schedule(context, {"name": "n"}, OPS["schedules.pause"])
    assert refused.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R022.2.7")
@pytest.mark.asyncio
async def test_delete_requires_a_preview_a_person_and_the_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _serve(monkeypatch)
    # The engine checks the owner; the person needs a preview and, as for each removal, an
    # approval.
    assert OPS["schedules.delete"].confirm is Confirm.PLAN
    assert OPS["schedules.delete"].effect is Effect.DESTRUCTIVE
    assert OPS["schedules.delete"].principals.name == "HUMAN_UNDELEGATED"
    assert Surface.CONSOLE in OPS["schedules.delete"].surfaces
    client = _Client(refuse="SCHEDULE_NOT_FOUND")
    context = _context(client, monkeypatch)
    with pytest.raises(EngineRefusal) as refused:
        await schedules.handle_schedule(
            context, {"name": "foreign"}, OPS["schedules.delete"]
        )
    assert refused.value.code == "SCHEDULE_NOT_FOUND"
    assert client.sent[0][1] == {
        "op": {"ScheduleDelete": {"name": "foreign", "graph": "tenant-content"}}
    }


@pytest.mark.spec("ARBORA-OPS-R022.2.8")
@pytest.mark.asyncio
async def test_pause_and_resume_are_scoped_and_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _serve(monkeypatch)
    client = _Client()
    context = _context(client, monkeypatch)
    for op_id, engine_op in (
        ("schedules.pause", "SchedulePause"),
        ("schedules.resume", "ScheduleResume"),
    ):
        assert OPS[op_id].scopes == {"loops:control"}
        assert OPS[op_id].idempotency.name == "KEY_REQUIRED"
        for _ in range(2):
            await schedules.handle_schedule(context, {"name": "n"}, OPS[op_id])
        assert client.sent[-1][1] == {
            "op": {engine_op: {"name": "n", "graph": "tenant-content"}}
        }


@pytest.mark.spec("ARBORA-OPS-R022.2.8")
async def test_a_resume_passes_the_schedule_that_the_person_saw(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _serve(monkeypatch)
    client = _Client()
    seen = {"name": "n", "state": "paused", "resumed_ms": 1}
    params = schedules.ScheduleResumeParams(name="n", seen=seen).model_dump()
    context = _context(client, monkeypatch)
    await schedules.handle_schedule(context, params, OPS["schedules.resume"])
    assert client.sent[-1][1]["op"]["ScheduleResume"] == {
        "name": "n",
        "seen": seen,
        "graph": "tenant-content",
    }


@pytest.mark.spec("ARBORA-OPS-R022.2.9")
@pytest.mark.asyncio
async def test_runs_returns_engine_tick_history_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _serve(monkeypatch)
    ticks = {"ticks": [{"outcome": "skipped", "reason": "group_active"}]}
    monkeypatch.setattr(generated.models, "JobOpScheduleTicks", object, raising=False)
    context = _context(_Client(answer=ticks), monkeypatch)
    answer = await schedules.handle_schedule(
        context, {"name": "n", "limit": 5}, OPS["schedules.runs"]
    )
    assert answer == {"value": ticks}
    assert OPS["schedules.runs"].scopes == {"loops:read", "jobs:write"}


@pytest.mark.spec("ARBORA-OPS-R022.2.11")
@pytest.mark.asyncio
async def test_exclusion_group_and_spacing_are_forwarded_and_engine_refusal_is_typed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _serve(monkeypatch)
    for bad in ({"exclusion_group": ""}, {"min_spacing_s": 604_801}):
        with pytest.raises(ValueError):
            schedules.ScheduleWriteParams(
                name="n", task_kind="k", spec="0 * * * *", **bad
            )
    params = schedules.ScheduleWriteParams(
        name="n",
        task_kind="k",
        spec="0 * * * *",
        exclusion_group="heavy",
        min_spacing_s=60,
    ).model_dump()
    client = _Client()
    await schedules.handle_schedule(
        _context(client, monkeypatch), params, OPS["schedules.update"]
    )
    body = client.sent[0][1]["op"]["ScheduleUpdate"]
    assert (body["exclusion_group"], body["min_spacing_s"]) == ("heavy", 60)
    refusing = _Client(refuse="SCHEDULE_INVALID")
    with pytest.raises(EngineRefusal) as refused:
        await schedules.handle_schedule(
            _context(refusing, monkeypatch), params, OPS["schedules.create"]
        )
    assert refused.value.code == "SCHEDULE_INVALID"


def _library_answer(agent_id: str = "inst-1") -> dict[str, Any]:
    return {
        "agent_id": agent_id,
        "runtime": {
            "usage_limits": {"input_tokens_limit": 100, "output_tokens_limit": 50}
        },
    }


class _LibraryClient(_Client):
    def __init__(self, library: Any) -> None:
        super().__init__()
        self._library = library

    async def _send(self, method: str, params: Any, graph: str, **keywords: Any) -> Any:
        if method == "AgentLibrary":
            self.sent.append((method, params, graph))
            return self._library
        return await super()._send(method, params, graph, **keywords)


@pytest.mark.spec("ARBORA-OPS-R022.2.12")
@pytest.mark.asyncio
async def test_role_target_inherits_binding_budget_and_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Behind the refusal lies the admission of a run whose limits are held.
    monkeypatch.setattr(schedules, "_refuse_role_run", lambda: None)
    _serve(monkeypatch, "AgentLibrary")
    spec = {"role_instance_id": "inst-1"}
    client = _LibraryClient(_library_answer())
    inherited = schedules.ScheduleWriteParams(
        name="n", task_kind="roles.run", spec=spec
    ).model_dump()
    await schedules.handle_schedule(
        _context(client, monkeypatch), inherited, OPS["schedules.create"]
    )
    read = client.sent[0]
    assert read[0] == "AgentLibrary"
    assert read[1]["op"] == {
        "operation": "current",
        "agent_id": "inst-1",
        "tenant_id": "tenant-a",
    }
    body = client.sent[1][1]["op"]["ScheduleCreate"]
    assert (body["max_tokens"], body["exclusion_group"]) == (150, "inst-1")
    # The caller's own values win and a non-role target never reads the library.
    own = schedules.ScheduleWriteParams(
        name="n",
        task_kind="roles.run",
        spec=spec,
        max_tokens=7,
        exclusion_group="mine",
        min_spacing_s=30,
    ).model_dump()
    client = _LibraryClient(_library_answer())
    await schedules.handle_schedule(
        _context(client, monkeypatch), own, OPS["schedules.update"]
    )
    body = client.sent[1][1]["op"]["ScheduleUpdate"]
    assert (body["max_tokens"], body["exclusion_group"], body["min_spacing_s"]) == (
        7,
        "mine",
        30,
    )
    plain = schedules.ScheduleWriteParams(
        name="n", task_kind="association.refresh", spec="0 * * * *"
    ).model_dump()
    client = _LibraryClient(_library_answer())
    await schedules.handle_schedule(
        _context(client, monkeypatch), plain, OPS["schedules.create"]
    )
    assert [sent[0] for sent in client.sent] == ["AnalyticsJob"]


@pytest.mark.spec("ARBORA-OPS-R022.2.12")
@pytest.mark.asyncio
async def test_role_target_refuses_absent_or_foreign_instance_with_no_schedule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Behind the refusal lies the admission of a run whose limits are held.
    monkeypatch.setattr(schedules, "_refuse_role_run", lambda: None)
    _serve(monkeypatch, "AgentLibrary")
    # The engine holds no such instance; an answer about another one is not believed.
    for library, code in (
        (None, "NOT_FOUND"),
        (_library_answer("someone-else"), "UNAVAILABLE"),
    ):
        client = _LibraryClient(library)
        params = schedules.ScheduleWriteParams(
            name="n", task_kind="roles.run", spec={"role_instance_id": "inst-1"}
        ).model_dump()
        with pytest.raises(OperationRefused) as refused:
            await schedules.handle_schedule(
                _context(client, monkeypatch), params, OPS["schedules.create"]
            )
        assert refused.value.code == code
        assert [sent[0] for sent in client.sent] == ["AgentLibrary"]
    missing = schedules.ScheduleWriteParams(
        name="n", task_kind="roles.run", spec={"x": 1}
    ).model_dump()
    with pytest.raises(OperationRefused) as refused:
        await schedules.handle_schedule(
            _context(_LibraryClient(None), monkeypatch),
            missing,
            OPS["schedules.create"],
        )
    assert refused.value.code == "INVALID_ARGUMENT"


@pytest.mark.spec("ARBORA-OPS-R022.2.6")
@pytest.mark.parametrize(
    "spec",
    [
        {"interval": {"every_ms": 1000, "start_ms": 5}},
        {"cron": {"minute": "*/5", "hour": "*"}},
        {"one_shot": {"at_ms": 1_800_000_000_000}},
    ],
)
def test_a_spec_in_the_engines_externally_tagged_form_is_accepted(spec) -> None:
    from arbora.api.ops.schedules import schedule_spec

    assert schedule_spec(spec) == spec


@pytest.mark.spec("ARBORA-OPS-R022.2.6")
@pytest.mark.parametrize(
    ("spec", "field"),
    [
        ({"op": "agents.run", "message": "x"}, "spec"),
        ({"interval": {"every_ms": 5, "start_ms": 0}, "cron": {}}, "spec"),
        ({"cron": "0 3 * * *"}, "spec.cron"),
        ({"cron": {"minute": "0"}}, "spec.cron.hour"),
        ({"cron": {"hour": "3"}}, "spec.cron.minute"),
        ({"cron": {"minute": 0, "hour": "3"}}, "spec.cron.minute"),
        ({"interval": {"every_ms": 60_000}}, "spec.interval.start_ms"),
        ({"interval": {"start_ms": 5}}, "spec.interval.every_ms"),
        ({"interval": {"every_ms": 0, "start_ms": 5}}, "spec.interval.every_ms"),
        ({"interval": {"every_ms": 5, "start_ms": True}}, "spec.interval.start_ms"),
        (
            {"interval": {"every_ms": 5, "start_ms": 0, "step": 1}},
            "spec.interval.step",
        ),
        ({"one_shot": {}}, "spec.one_shot.at_ms"),
    ],
)
async def test_a_spec_outside_the_engines_forms_is_refused_by_field_name(
    spec: Any, field: str
) -> None:
    params = schedules.ScheduleWriteParams(
        name="n", task_kind="association.refresh", spec=spec
    ).model_dump()
    with pytest.raises(OperationRefused) as refused:
        await schedules.handle_schedule(object(), params, OPS["schedules.create"])
    assert refused.value.code == "INVALID_ARGUMENT"
    assert refused.value.details["field"] == field


@pytest.mark.spec("ARBORA-OPS-R022.2.6")
@pytest.mark.parametrize("op_id", ["schedules.create", "schedules.update"])
@pytest.mark.parametrize(
    "spec",
    [
        {"interval": {"every_ms": 1000, "start_ms": 5}},
        {"cron": {"minute": "*/5", "hour": "*"}},
        {"one_shot": {"at_ms": 5}},
    ],
)
async def test_a_timing_spec_passes_the_whole_pipeline(
    op_id: str, spec: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _Client()
    _context(client, monkeypatch)
    _serve(monkeypatch, "AnalyticsJob")
    services = setup_services(
        registry=Registry(schedules.operations()),
        runtime=bound_runtime(client),
        external_effect_operations=frozenset({op_id}),
    )[0]
    outcome = await invoke(
        op_id,
        {"name": "n", "task_kind": "association.refresh", "spec": spec},
        make_verified_caller("loops:control")(),
        Surface.MCP,
        services=services,
        idempotency_key="key-1",
    )
    assert isinstance(outcome, OpResult), outcome
    ((_method, sent, _graph),) = client.sent
    ((_engine_op, body),) = sent["op"].items()
    assert json.loads(json.dumps(body["spec"])) == spec


@pytest.mark.spec("ARBORA-OPS-R022.2.6")
@pytest.mark.parametrize("op_id", ["schedules.create", "schedules.update"])
async def test_a_scheduled_agent_run_is_refused_before_the_engine(op_id: str) -> None:
    params = schedules.ScheduleWriteParams(
        name="n", task_kind="agent_run", spec={"one_shot": {"at_ms": 5}}
    ).model_dump()
    with pytest.raises(OperationRefused) as refused:
        await schedules.handle_schedule(object(), params, OPS[op_id])
    assert refused.value.code == "UNAVAILABLE"
    assert refused.value.details == {
        "field": "task_kind",
        "reason": "scheduled agent runs come with the next version",
    }


@pytest.mark.spec("ARBORA-OPS-R022.2.19")
@pytest.mark.asyncio
async def test_a_queued_job_is_cancelled_as_the_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _serve(monkeypatch)
    client = _Client(answer={"job_id": "job-1", "state": {"Cancelled": {}}})
    context = _context(client, monkeypatch)
    answer = await schedules.handle_job_cancel(
        context, {"job_id": "job-1"}, OPS["jobs.cancel"]
    )
    assert answer == {"value": {"job_id": "job-1", "state": {"Cancelled": {}}}}
    assert client.sent[0][:2] == (
        "AnalyticsJob",
        {"op": {"Cancel": {"job_id": "job-1"}}},
    )
    assert client.claims == [{"principal": "alice"}]
    assert OPS["jobs.cancel"].scopes == {"jobs:write"}


@pytest.mark.spec("ARBORA-OPS-R022.2.19")
@pytest.mark.asyncio
async def test_a_foreign_job_keeps_the_engine_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _serve(monkeypatch)
    context = _context(_Client(refuse="JOB_NOT_FOUND"), monkeypatch)
    with pytest.raises(EngineRefusal) as refused:
        await schedules.handle_job_cancel(
            context, {"job_id": "job-1"}, OPS["jobs.cancel"]
        )
    assert refused.value.code == "JOB_NOT_FOUND"
