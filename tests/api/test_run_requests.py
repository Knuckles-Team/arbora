"""A run does not confirm its own plan; its person decides (ARBORA-OPS-R867.14)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.domain.finance.money_operations import MONEY_OPERATIONS
from arbora.api.invoke import invoke
from arbora.api.invoke.asked_questions import AskedQuestions, QuestionState
from arbora.api.invoke.autonomy import Verdict
from arbora.api.invoke.eg_audit import EgAuditAdapter
from arbora.api.invoke.gate_class import no_engine_answer
from arbora.api.invoke.plan import is_run_question
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.api.invoke.run_questions import MAX_QUESTIONS
from arbora.api.invoke.run_requests import RUN_WAITS
from arbora.api.mcp.discovery import describe_op
from arbora.api.ops import browser
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Effect, FreeInRun, PrincipalRule, Surface
from arbora.run_origin import agent_run
from arbora.security.run_tool_subset import bind_run_tool_subset
from tests.api.test_invoke_contract import caller, operation, setup_services

pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-OPS-R867.14")]
OP = "sample.write"
WEB = "web"
#: Every write that a run may do without a question, and when.
FREE = {
    # Ending it only makes arbora stricter.
    "approvals.bypass.off": FreeInRun.ALWAYS,
    "execution.run": FreeInRun.READS_ONLY,
    "knowledge.flag.raise": FreeInRun.ALWAYS,
    # The host keeps the result of a run; no run has this operation.
    "memories.record": FreeInRun.ALWAYS,
    "memory.write": FreeInRun.RUN_SCOPE,
    "research.web": FreeInRun.ALWAYS,
    "runs.envelope.record": FreeInRun.ALWAYS,
    "runs.result.record": FreeInRun.ALWAYS,
    "skills.friction.report": FreeInRun.ALWAYS,
}


@pytest.fixture(autouse=True)
def _our_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEBUI_OIDC_CLIENT_ID", WEB)


class _Host:
    """The real pipeline and plan store over the lease double of the invoke tests."""

    def __init__(self, op: Any = None, verdict: str = "require_confirmation") -> None:
        self.verdict = verdict
        op = op or operation(id=OP, effect=Effect.WRITE)
        self.op = op.id
        built = setup_services(op, autonomy=self._ask, gate_reader=no_engine_answer)
        self.services, self.runtime, *_, self.leases = built
        self.leases.auto_approve = False
        self.services.plans._runs = self  # the runs here have finished

    async def get(self, **_which: Any) -> dict[str, str]:
        return {"status": "succeeded"}

    async def _ask(self, _op: str, _tenant: str, _irreversible: bool) -> Verdict:
        return Verdict(self.verdict, "uncalibrated")

    async def call(self, run: str = "", name: str = "a", **options: Any) -> Any:
        async def send() -> Any:
            return await invoke(
                self.op,
                {"subject": name},
                options.pop("who", None) or caller(),
                Surface.HTTP,
                services=self.services,
                idempotency_key=options.pop("key", f"key-{name}"),
                **options,
            )

        if not run:
            return await send()
        with agent_run(), bind_run_tool_subset((), run):
            return await send()

    async def ask(self, run: str = "item-1", name: str = "a") -> Any:
        return await self.call(run, name, require_plan=True)

    async def answer(self, plan_ref: str, run: str = "", **changes: Any) -> Any:
        """The person sends the plan back from the web page."""
        page = {"principal_kind": "human", "own_request": True, "client": WEB}
        who = caller(**{**page, **changes})
        return await self.call(run, plan_ref=plan_ref, require_plan=True, who=who)

    async def item(self, plan_ref: str) -> Any:
        lease_id = approval_id_for(plan_ref)
        return await self.leases.get(tenant=caller().tenant, lease_id=lease_id)

    def decide(self, plan_ref: str, status: str) -> None:
        self.leases.rows[approval_id_for(plan_ref)]["status"] = status

    def approve(self, plan_ref: str) -> None:
        """A person said yes; whether that counts is the authority's own test."""
        self.decide(plan_ref, "consumed")


async def test_the_plan_of_a_run_asks_its_person_and_says_so() -> None:
    host = _Host()
    shown = await host.ask()
    assert shown.code == "CONFIRMATION_REQUIRED"
    assert shown.details["next"] == RUN_WAITS
    item = await host.item(shown.details["plan_ref"])
    assert item["status"] == "active"
    assert item["grant"]["asked_by_run"] == "item-1"
    assert item["grant"]["gate_source"] == "builtin"


@pytest.mark.spec("ARBORA-OPS-R918.29")
@pytest.mark.parametrize("answer", [None, {}, RuntimeError("away")])
async def test_a_run_does_not_wait_while_its_person_lets_arbora_approve(
    monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    """``None`` says that the plan waits for nobody; without an answer it waits."""
    host = _Host()

    async def wait(*_asked: Any) -> Any:
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(host.services.plans, "approval_wait", wait)
    shown = await host.ask()
    assert shown.code == "CONFIRMATION_REQUIRED" and shown.details["plan_ref"]
    assert (shown.details.get("next") == RUN_WAITS) is (answer is not None)
    assert ("approval_id" in shown.details) is (answer is not None)


@pytest.mark.spec("ARBORA-OPS-R918.59")
async def test_a_desktop_action_of_a_run_waits_whatever_the_engine_allows() -> None:
    """A click can buy something."""
    marked = [op.id for op in browser.operations() if op.only_a_person]
    assert marked == ["browser.desktop_action"]
    # Nobody can call it before its driver exists (ARBORA-HOST-R029).
    assert get_registry().get("browser.desktop_action") is None
    op = operation(id=OP, effect=Effect.WRITE, only_a_person=True)
    host = _Host(op, verdict="allow")
    shown = await host.ask()
    assert shown.code == "CONFIRMATION_REQUIRED"
    held = host.leases.rows[shown.details["plan_ref"]]["grant"]
    assert (held["only_a_person"], held["asked_by_run"]) == ("yes", "item-1")
    assert (await _Host(op, verdict="allow").call()).code == "OK"


async def test_the_run_can_not_confirm_it_and_its_retry_runs_once_after_the_yes() -> (
    None
):
    host = _Host()
    plan_ref = (await host.ask()).details["plan_ref"]
    for run in ("item-1", "item-2"):
        held = await host.call(run, plan_ref=plan_ref, require_plan=True)
        assert (held.code, held.details["reason"]) == (
            "APPROVAL_REQUIRED",
            "approval_pending",
        )
    assert not host.runtime.calls
    host.approve(plan_ref)
    ran = await host.call("item-1", plan_ref=plan_ref, require_plan=True)
    assert ran.code == "OK", ran
    again = await host.call("item-1", plan_ref=plan_ref, require_plan=True)
    assert again.code in {"OK", "PLAN_CONSUMED"}
    assert len(host.runtime.calls) == 1


async def test_its_person_answers_with_the_plan_in_their_own_session() -> None:
    host = _Host()
    plan_ref = (await host.ask()).details["plan_ref"]
    for changes in (
        {"client": "a-coding-tool"},
        {"own_request": False},
        {"delegated": True},
        {"principal_kind": "service"},
    ):
        other = await host.answer(plan_ref, **changes)
        assert other.code == "APPROVAL_REQUIRED", changes
    in_a_run = await host.answer(plan_ref, run="item-1")
    assert in_a_run.code == "APPROVAL_REQUIRED"
    assert not host.runtime.calls
    assert (await host.answer(plan_ref)).code == "OK"
    assert len(host.runtime.calls) == 1
    assert (await host.item(plan_ref))["status"] == "consumed"


async def test_a_refused_question_is_not_answered_with_the_plan() -> None:
    host = _Host()
    plan_ref = (await host.ask()).details["plan_ref"]
    host.decide(plan_ref, "revoked")
    assert (await host.answer(plan_ref)).code != "OK"
    assert not host.runtime.calls


async def test_a_run_reads_the_answer_without_a_right_over_approvals() -> None:
    """It sends the held call again: that names the no and changes nothing."""
    host, who = _Host(), caller()
    assert not {name for name in who.effective_scopes if name.startswith("approvals:")}
    plan_ref = (await host.ask()).details["plan_ref"]
    host.decide(plan_ref, "revoked")
    told = await host.call("item-1", plan_ref=plan_ref, require_plan=True, who=who)
    assert (told.code, told.details.get("reason")) == (
        "APPROVAL_DENIED",
        "approval_denied",
    )
    assert not host.runtime.calls


@pytest.mark.parametrize(
    "changes",
    [
        {"effect": "destructive"},
        {"inner": '{"pays": false}'},
        {"pays": "yes"},
        {"asked_by_run": ""},
        {"gate_source": "engine"},
        {"op_id": next(iter(MONEY_OPERATIONS))},
    ],
    ids=lambda changes: next(iter(changes)),
)
async def test_only_an_ordinary_question_of_a_run_has_that_answer(
    changes: dict[str, str],
) -> None:
    grant = {"effect": "write", "asked_by_run": "item-1", "gate_source": "builtin"}
    grant["pays"] = ""
    assert is_run_question(grant)
    assert not is_run_question({**grant, **changes})


async def test_a_plan_that_a_person_made_does_not_confirm_a_run() -> None:
    host = _Host()
    shown = await host.call(require_plan=True)
    plan_ref = shown.details["plan_ref"]
    assert "next" not in shown.details and await host.item(plan_ref) is None
    refused = await host.call("item-1", plan_ref=plan_ref, require_plan=True)
    assert refused.code == "CONFIRMATION_REQUIRED"
    assert (await host.call(plan_ref=plan_ref, require_plan=True)).code == "OK"


async def test_what_the_engine_allows_needs_nobody() -> None:
    host = _Host(verdict="allow")
    assert (await host.call("item-1")).code == "OK"
    shown = await host.ask(name="b")
    assert await host.item(shown.details["plan_ref"]) is None


async def test_one_question_per_call_and_a_bounded_number_per_run() -> None:
    host = _Host()
    first = (await host.ask()).details["plan_ref"]
    assert (await host.ask()).details["plan_ref"] == first
    other_run = (await host.ask("item-2")).details["plan_ref"]
    assert other_run != first
    for number in range(MAX_QUESTIONS - 1):
        assert (await host.ask(name=f"n{number}")).code == "CONFIRMATION_REQUIRED"
    refused = await host.ask(name="one more")
    assert (refused.code, str(MAX_QUESTIONS) in refused.details["reason"]) == (
        "POLICY_DENIED",
        True,
    )
    assert (await host.ask()).details["plan_ref"] == first


async def test_a_no_is_not_asked_again_and_an_ended_question_may_be() -> None:
    host = _Host()
    first = (await host.ask()).details["plan_ref"]
    host.decide(first, "revoked")
    assert (await host.ask()).code == "POLICY_DENIED"
    second = (await host.ask(name="b")).details["plan_ref"]
    host.leases.rows[second]["hard_expires_at_ms"] = 1
    assert (await host.ask(name="b")).details["plan_ref"] != second


@pytest.mark.parametrize("run", ["", "item-1"])
async def test_a_free_write_is_free_for_a_run_only(run: str) -> None:
    op = operation(id=OP, effect=Effect.WRITE, free_in_run=FreeInRun.ALWAYS)
    answer = await _Host(op).call(run)
    assert answer.code == ("OK" if run else "CONFIRMATION_REQUIRED")
    # The audit says why nobody was asked, and refuses evidence it does not know.
    assert "free_in_run" in EgAuditAdapter.KNOWN_KEYS


async def test_the_registry_says_which_writes_are_free() -> None:
    registry = get_registry()
    free = {op.id: op.free_in_run for op in registry if op.free_in_run}
    assert free == FREE
    for op_id, kind in FREE.items():
        op = registry[op_id]
        assert op.effect is Effect.WRITE and not op.id.startswith(("eg.", "fleet."))
        assert describe_op(op)["free_in_run"] == kind.value
    for op_id in ("runs.envelope.record", "runs.result.record"):
        assert registry[op_id].principals is PrincipalRule.PROCESS_ONLY


@pytest.mark.parametrize(
    "changes",
    [
        {"effect": Effect.DESTRUCTIVE},
        {"effect": Effect.ADMIN},
        {"id": "fleet.call"},
        {"id": "eg.graph.AddNode"},
        {"id": "finance.pay"},
        {"id": "access.grants.give"},
    ],
)
async def test_nothing_grave_can_be_marked_free(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="ordinary own write"):
        operation(
            **{"id": OP, "effect": Effect.WRITE, **changes},
            free_in_run=FreeInRun.ALWAYS,
        )


@pytest.mark.spec("ARBORA-OPS-R867.22")
async def test_the_plan_alone_sends_the_approved_call() -> None:
    host = _Host()
    ref = (await host.ask()).details["plan_ref"]
    host.approve(ref)

    async def send(params: dict[str, Any], who: Any = None) -> Any:
        with agent_run(), bind_run_tool_subset((), "item-2"):
            return await invoke(
                host.op,
                params,
                who or caller(),
                Surface.HTTP,
                services=host.services,
                plan_ref=ref,
                idempotency_key="later",
                require_plan=True,
            )

    other = await send({"subject": "another"})
    assert other.code == "PLAN_MISMATCH"
    foreign = await send({}, caller(principal="somebody-else"))
    assert foreign.code == "PLAN_MISMATCH"
    assert (await send({})).code == "OK"
    await send({})
    assert len(host.runtime.calls) == 1


@pytest.mark.spec("ARBORA-OPS-R867.22")
async def test_a_plan_that_no_run_asked_for_gives_no_arguments() -> None:
    host = _Host()
    ref = (await host.call(require_plan=True)).details["plan_ref"]
    sent = await invoke(
        host.op,
        {},
        caller(),
        Surface.HTTP,
        services=host.services,
        plan_ref=ref,
        idempotency_key="later",
    )
    assert sent.code == "PLAN_MISMATCH"
    assert "sealed_params" not in host.leases.rows[ref]["grant"]


@pytest.mark.spec("ARBORA-OPS-R867.23")
async def test_the_asking_run_gets_the_line_of_a_call_that_another_run_sent() -> None:
    host, lines = _Host(), []

    async def write(_session: Any, item: str, event: Any) -> None:
        lines.append((item, event["outcome"], event["answers"], event["op"]))

    host.services.answered_calls.bind(write)
    first = (await host.ask()).details["plan_ref"]
    host.approve(first)
    # The run that asked writes its own calls.
    await host.call("item-1", plan_ref=first, require_plan=True)
    assert lines == []
    second = (await host.ask(name="b")).details["plan_ref"]
    host.approve(second)
    await host.call("item-2", "b", plan_ref=second, require_plan=True)
    assert lines == [("item-1", "ok", approval_id_for(second), host.op)]


@pytest.mark.spec("ARBORA-OPS-R867.21")
async def test_the_state_of_a_question_is_one_word() -> None:
    host = _Host()
    ref = (await host.ask()).details["plan_ref"]
    asked, wanted = AskedQuestions(host.leases), approval_id_for(ref)

    async def state(run: str = "item-1", who: str = "") -> Any:
        me = caller()
        return await asked.state(me.tenant, who or me.principal, run, wanted)

    assert await state() is QuestionState.OPEN
    assert await state(run="item-2") is None
    assert await state(who="somebody-else") is None
    late = AskedQuestions(host.leases, clock_ms=lambda: 2**62)
    me = caller()
    at_end = await late.state(me.tenant, me.principal, "item-1", wanted)
    assert at_end is QuestionState.EXPIRED
    host.decide(ref, "revoked")
    assert await state() is QuestionState.DENIED
    host.approve(ref)
    assert await state() is QuestionState.APPROVED
    at_end = await late.state(me.tenant, me.principal, "item-1", wanted)
    assert at_end is QuestionState.UNUSED
    await host.call("item-2", plan_ref=ref, require_plan=True)
    assert await state() is QuestionState.SENT


@pytest.mark.spec("ARBORA-OPS-R009.17")
@pytest.mark.parametrize("applied", [False, True])
async def test_an_approved_call_of_a_run_survives_a_fault_of_the_plan_store(
    monkeypatch: pytest.MonkeyPatch, applied: bool
) -> None:
    host = _Host()
    ref = (await host.ask()).details["plan_ref"]
    host.approve(ref)
    real = host.leases.transition

    async def once(**asked: Any) -> Any:
        monkeypatch.setattr(host.leases, "transition", real)
        if applied:
            await real(**asked)
        raise ConnectionError("no answer")

    monkeypatch.setattr(host.leases, "transition", once)
    sent = [
        (await host.call("item-2", plan_ref=ref, require_plan=True)).code
        for _ in range(3)
    ]
    if applied:
        assert sent == ["INDETERMINATE"] * 3 and not host.runtime.calls
    else:
        assert sent == ["UNAVAILABLE", "OK", "OK"] and len(host.runtime.calls) == 1


async def test_sixteen_runs_with_three_questions_each_all_get_their_answer() -> None:
    host = _Host()
    asked = {
        (f"item-{run}", f"q{run}-{number}"): ""
        for run in range(16)
        for number in range(3)
    }
    for run, name in asked:
        asked[run, name] = (await host.ask(run, name)).details["plan_ref"]
    assert len(set(asked.values())) == 48
    for (run, name), plan_ref in asked.items():
        host.approve(plan_ref)
        sent = await host.call(run, name, plan_ref=plan_ref, require_plan=True)
        assert sent.code == "OK", sent
    assert len(host.runtime.calls) == 48
