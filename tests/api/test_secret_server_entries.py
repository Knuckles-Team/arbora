"""A server set to ``all`` answers only the person's own direct call (ARBORA-OPS-R918.28).

A command, a step of a plan, a program and a tool task each start the way they are served,
and go through the whole pipeline to the fleet gateway.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import pytest

from arbora.a2a.tool_task import ToolTaskRequest
from arbora.a2a.tool_task_host import InvokeToolTaskDispatcher
from arbora.api.invoke import invoke
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.service_caller import ServiceCallers
from arbora.api.ops import composed_execution
from arbora.api.ops.composed_execution import ProgramRunParams, handle_execution_run
from arbora.api.ops.plan_fleet_steps import FleetStepTools
from arbora.api.ops.plans import LateStepInvoke
from arbora.api.registry import Surface
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.gateway_ops import ConfirmingTools, FleetGateway
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.operation_result import OpError
from arbora.security.session import GraphSession
from tests._execution_support import execution_caller, execution_context

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.28")

READ: dict[str, Any] = {"server": "vault", "tool": "read", "arguments": {"path": "db"}}
REFUSED = ("POLICY_DENIED", "direct_call_required")


class Entry:
    """One arbora whose operator lists the server at ``level``."""

    def __init__(self, level: str) -> None:
        #: Everything that the gateway asked for after its own check.
        self.reached: list[str] = []

        async def policy(_server: str, tool: str, _caller: Any) -> bool:
            self.reached.append(tool)
            return False

        async def missing(*_: Any) -> Any:
            self.reached.append("connector")
            raise PermissionError("no such tool")

        gateway: Any = FleetGateway(
            tool_for=missing,
            policy_check=policy,
            delegated_call=missing,
            confirming_tools=ConfirmingTools(),
            asked_calls=AskedCalls(lambda _server: level, None),
        )
        steps = LateStepInvoke()
        self.caller = replace(
            execution_caller(scopes=frozenset({"mcp:delegate", "registry:read"})),
            own_request=True,
        )
        self.context = execution_context(
            gateway=gateway, caller=self.caller, plan_step_invoke=steps
        )
        self.services = self.context.operation_services
        steps.bind(self.services)

    async def direct(self) -> tuple[str, Any]:
        return _told(await self._ask("fleet.call", READ))

    async def command(self) -> tuple[str, Any]:
        params = {"command": "fleet.call", "args": READ}
        return _told(await self._ask("commands.execute", params))

    async def plan_step(self) -> tuple[str, Any]:
        self._inside()
        allowed = frozenset({(READ["server"], READ["tool"])})
        steps = FleetStepTools(self.context, allowed, record_id="one")
        await steps.call("step", **READ)
        (entry,) = steps.ledger
        return entry["error"], entry.get("details", {}).get("reason")

    async def program(self) -> tuple[str, Any]:
        self._inside()
        text = (
            "try:\n"
            "    await call_tool('vault/read', {'path': 'db'})\n"
            "except Exception as exc:\n"
            "    return [getattr(exc, 'code', None), str(getattr(exc, 'details', exc))]\n"
        )
        params = ProgramRunParams(program=text, tool_names=["vault/read"])
        (op,) = composed_execution.operations()[:1]
        try:
            answer = await handle_execution_run(
                self.context, params.model_dump(mode="json"), op
            )
        except OperationRefused as refused:
            # Refused before the program starts.
            return refused.code, refused.details.get("reason")
        code, details = answer["value"]["result"]
        return code, REFUSED[1] if REFUSED[1] in details else None

    async def tool_task(self) -> tuple[str, Any]:
        """The worker runs the admitted call as the service of the host."""
        seen: list[Any] = []

        async def run(op_id: str, params: Any, caller: Any, key: str) -> Any:
            seen.append(await self._ask(op_id, params, caller=caller, key=key))
            return seen[-1]

        callers = ServiceCallers(
            process_session=_service, runtime=None, graph="g", invoke=run
        )
        loop = asyncio.get_running_loop()
        dispatcher = InvokeToolTaskDispatcher(None, callers.invoke, lambda: loop)  # type: ignore[arg-type]
        request = ToolTaskRequest(
            operation_id="fleet.call",
            parameters_json=json.dumps(READ, sort_keys=True, separators=(",", ":")),
            principal="caller-a",
            tenant="tenant-a",
            session_id="s",
            authority_ref="a",
            policy_revision="rev-1",
            registry_digest="a" * 64,
        )
        result = await asyncio.to_thread(
            dispatcher.execute, request, job_id="job", require_current=lambda: None
        )
        assert result.outcome == "refused"
        return _told(seen[0])

    def _inside(self) -> None:
        """The caller as the operation around the call sees it."""
        self.context.caller = replace(self.caller, own_request=False)

    async def _ask(
        self,
        op_id: str,
        params: Mapping[str, Any],
        *,
        caller: Any = None,
        key: str = "one",
    ) -> Any:
        return await invoke(
            op_id,
            params,
            caller or self.caller,
            Surface.HTTP,
            services=self.services,
            idempotency_key=key,
        )


def _service() -> GraphSession:
    scopes = frozenset({"mcp:delegate"})
    actor = ActorContext(
        actor_id="service:arbora",
        actor_type=ActorType.AUTOMATED_SERVICE,
        tenant_id="tenant-a",
        authenticated=True,
        roles=tuple(scopes),
        used_by=SessionUse.REQUEST,
    )
    return GraphSession(
        actor=actor,
        tenant="tenant-a",
        scopes=scopes,
        audience="arbora",
        policy_version="rev-1",
    )


def _told(answer: Any) -> tuple[str, Any]:
    assert isinstance(answer, OpError), answer
    return answer.code, answer.details.get("reason")


@pytest.mark.parametrize("entry", ["command", "plan_step", "program", "tool_task"])
async def test_no_other_entry_reaches_a_server_that_holds_secrets(entry: str) -> None:
    host = Entry("all")
    assert await getattr(host, entry)() == REFUSED
    assert host.reached == []
    # The same entry reaches a server that is not listed, so the level refuses it.
    other = Entry("")
    assert await getattr(other, entry)() != REFUSED
    assert other.reached


async def test_the_persons_own_call_reaches_it() -> None:
    host = Entry("all")
    assert await host.direct() != REFUSED
    assert host.reached
