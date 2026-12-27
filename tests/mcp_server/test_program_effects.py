"""What a call of a program counts as, and the question for more changes (ARBORA-PTE-R005)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.fleet.call_class import CallClass, CallKind
from arbora.api.invoke.asked_questions import QuestionState
from arbora.api.ops.agents import MORE_CHANGES_OP
from arbora.api.ops.registry_factory import served_registry
from arbora.api.registry import Effect
from arbora.fleet.gated_model import current_run
from arbora.mcp_server.program_effects import CallEffects, MoreChanges
from tests.execution.test_program_waits import Run
from tests.test_native_run_scope import SESSION

pytestmark = pytest.mark.spec("ARBORA-PTE-R005")

CALL = {"server": "s", "tool": "t", "arguments": {"a": 1}}


class Gateway:
    def __init__(self, kind: CallKind | Exception) -> None:
        self.kind, self.asked = kind, []  # type: tuple[Any, list[Any]]

    async def call_class(self, caller: Any, params: Any) -> CallClass:
        self.asked.append((caller.session, params))
        if isinstance(self.kind, Exception):
            raise self.kind
        return CallClass(self.kind)


def _effects(gateway: Any) -> CallEffects:
    return CallEffects(lambda: gateway, lambda: SimpleNamespace(session=SESSION))


@pytest.mark.parametrize("kind", list(CallKind))
async def test_a_connector_call_counts_as_its_question_says(kind: CallKind) -> None:
    gateway = Gateway(kind)
    said = await _effects(gateway)("act", {"op": "fleet.call", "params": CALL})
    assert said == kind.value
    # The arguments that are sent are judged, as the person of the run.
    assert gateway.asked == [(SESSION, CALL)]


@pytest.mark.parametrize(
    ("tool", "arguments", "kind"),
    [
        ("ask", {"op": "agents.tasks.get"}, "read"),
        ("find", {"intent": "what is there"}, "read"),
        ("act", {"op": "agents.tasks.pause"}, "change"),
        ("act", {"op": MORE_CHANGES_OP}, "single"),
        ("act", {"op": "agents.tasks.get"}, "read"),
        # Nobody knows it, so the harness counts a change.
        ("act", {"op": "no.such.operation"}, None),
        ("act", {"intent": "tidy up"}, None),
        ("another", {"op": "agents.tasks.get"}, None),
    ],
)
async def test_an_operation_counts_by_its_declared_effect(
    tool: str, arguments: dict[str, Any], kind: str | None
) -> None:
    assert await _effects(None)(tool, arguments) == kind


async def test_a_call_that_can_not_be_judged_is_not_called_a_read() -> None:
    asked = {"op": "fleet.call", "params": CALL}
    for gateway in (Gateway(PermissionError("no")), None):
        assert await _effects(gateway)("act", asked) is None


def test_the_question_for_more_is_always_a_question() -> None:
    op = served_registry().get(MORE_CHANGES_OP)
    assert op is not None and op.effect is Effect.DESTRUCTIVE


async def _more(run: Run, sent: int) -> int:
    async def call(_run_id: str, _verb: str, asked: dict[str, Any]) -> Any:
        return await run.call(asked)

    with run.scope():
        return await MoreChanges(call, current_run, 20)("p1", "act", sent)


async def test_past_its_bound_a_program_asks_its_person_once() -> None:
    run = Run(QuestionState.APPROVED)
    assert await _more(run, 20) == 40
    [question, approved] = run.door.asked
    assert question["op"] == MORE_CHANGES_OP
    assert question["params"] == {
        "run_id": "run",
        "tool": "act",
        "sent": 20,
        "up_to": 40,
    }
    assert approved["plan_ref"]


async def test_a_no_leaves_the_bound_as_it_is() -> None:
    run = Run(QuestionState.DENIED)
    assert [await _more(run, 20), await _more(run, 20)] == [20, 20]
    # The program may try again; its person is not asked twice.
    assert len(run.door.asked) == 1
