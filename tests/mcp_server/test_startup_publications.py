"""Arbora serves first and publishes its own components beside it (ARBORA-HOST-R051)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.agent_start import AgentStarts
from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
from arbora.api.domain.agent_host.shipped_library import ShippedAgentsReport
from arbora.api.errors import to_envelope
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import deploy
from arbora.mcp_server.served_schema import LibraryPublication
from arbora.mcp_server.startup_publications import (
    FIRST_PAUSE_S,
    LONGEST_PAUSE_S,
    StartupPublications,
)
from arbora.observability.runtime_health import (
    collect_health,
    failing_checks,
    publications_field,
)
from arbora.observability.start_machine import StartEvent, StartState
from arbora.observability.state import build_health_state
from arbora.security.operation_result import OpError

pytestmark = pytest.mark.spec("ARBORA-HOST-R051")


class Clock:
    """Waits that end at once and are remembered."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)


class Publisher:
    """Publishes three components at the try that ``succeeds_at`` names."""

    def __init__(self, succeeds_at: int = 1, error: Exception | None = None) -> None:
        self.succeeds_at, self.error = succeeds_at, error
        self.tries, self.left = 0, 3

    async def publish(self) -> None:
        self.tries += 1
        if self.tries >= self.succeeds_at:
            self.left = 0
        elif self.error is not None:
            raise self.error

    def owed(self) -> int:
        return self.left


def _publications(clock: Any = None) -> StartupPublications:
    """The publications of a start whose engine has answered."""
    publications = StartupPublications(clock)
    publications.start.fire(StartEvent.ENGINE_ANSWERED)
    return publications


def never() -> bool:
    return False


@pytest.mark.parametrize("error", [None, ConnectionError("the engine starts")])
def test_a_failed_publication_is_visible_and_tried_again(
    error: Exception | None,
) -> None:
    clock, publisher = Clock(), Publisher(4, error)
    seen: list[dict[str, Any]] = []
    publications = _publications(clock)

    async def publish() -> None:
        seen.append(publications.probe())
        await publisher.publish()

    publications.add("schemas", publish, publisher.owed)
    assert publications.waits_for("schemas")
    asyncio.run(publications.run(never))

    assert publisher.tries == 4
    assert clock.waits == [FIRST_PAUSE_S, 2 * FIRST_PAUSE_S, 4 * FIRST_PAUSE_S]
    assert seen[1]["status"] == "degraded"
    assert seen[1]["detail"]["by_name"]["schemas"] == {
        "pending": 3,
        "tries": 2,
        "last_error": type(error).__name__ if error else "NOT_PUBLISHED",
    }
    assert not publications.waits_for("schemas")
    assert publications.probe() == {"name": "startup_publications", "status": "ok"}


def test_the_pause_is_bounded_and_a_stop_ends_the_tries() -> None:
    clock, publisher = Clock(), Publisher(10**6)
    publications = _publications(clock)
    publications.add("schemas", publisher.publish, publisher.owed)
    asyncio.run(publications.run(lambda: publisher.tries >= 12))
    assert publisher.tries == 12
    assert max(clock.waits) == LONGEST_PAUSE_S


def test_one_publication_does_not_wait_for_another() -> None:
    publications = _publications(Clock())
    other = asyncio.Event()
    slow, fast = Publisher(), Publisher()

    async def publish_slow() -> None:
        await other.wait()
        await slow.publish()

    async def publish_fast() -> None:
        await fast.publish()
        other.set()

    publications.add("slow", publish_slow, slow.owed)
    publications.add("fast", publish_fast, fast.owed)
    asyncio.run(asyncio.wait_for(publications.run(never), 5))
    assert not publications.waits_for("slow")


def test_readiness_names_the_count_and_does_not_gate_on_it() -> None:
    publications, publisher = _publications(), Publisher()
    publications.add("schemas", publisher.publish, publisher.owed)
    health = build_health_state()
    health.probes.bind("startup_publications", publications.probe)

    report = collect_health(health)
    assert publications_field(report) == {
        "publications": {"status": "pending", "pending": 3}
    }
    assert "startup_publications" not in failing_checks(report)

    publications.start.fire(StartEvent.READ_RECORDS)
    publications.start.fire(StartEvent.SERVE)
    assert publications.start.fire(StartEvent.ASKED_FLEET) is StartState.FLEET_ASKED
    asyncio.run(publications.run(never))
    assert publications_field(collect_health(health)) == {}
    assert publications.start.state is StartState.COMPLETE


@pytest.mark.real_agent_check
def test_a_built_in_agent_says_that_it_is_being_set_up() -> None:
    async def empty(*_args: Any) -> None:
        return None

    publications, publisher = _publications(), Publisher(10**6)
    starts = AgentStarts()
    starts.bind(empty, lambda: "process", publications.agents_missing)

    async def reason() -> str:
        with pytest.raises(AgentStartRefused) as refused:
            await starts.check("arbora", "tenant")
        return refused.value.reason

    assert asyncio.run(reason()) == "agent_not_set_up"
    publications.add("shipped_agents", publisher.publish, publisher.owed)
    assert asyncio.run(reason()) == "agent_being_set_up"
    asyncio.run(publications.run(lambda: publisher.tries >= 3))
    # The third failure is no matter of a moment: the refusal says where to look.
    assert asyncio.run(reason()) == "agent_set_up_fails"


def test_a_deployment_is_not_assembled_from_a_library_that_is_not_there_yet() -> None:
    asked: list[str] = []

    def waits(name: str) -> bool:
        asked.append(name)
        return True

    context = SimpleNamespace(services={"publication_waits": waits})
    with pytest.raises(OperationRefused) as refused:
        asyncio.run(deploy._assemble(context, "tenant", "compose", []))
    assert refused.value.code == "UNAVAILABLE"
    assert refused.value.details["code"] == "DEPLOYMENT_LIBRARY_PENDING"
    error = OpError(refused.value.code, refused.value.details)
    _status, answer = to_envelope(
        error, op="deploy.placement.plan", request_id="r1", registry_digest="d1"
    )
    assert answer["error"]["details"] == {
        "reason": "the_deployment_library_is_not_yet_published_try_again_soon"
    }
    assert asked == ["deployment_library"]


def test_a_library_without_tools_owes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    from arbora.deployment import assembly_library as library

    monkeypatch.setattr(library, "load_tool_bindings", dict)
    assert LibraryPublication(None, None, "tenant").owed() == 0

    whole = {
        (role, target): library.ToolBinding("server", "tool")
        for role in library.ROLES
        for target in library.TARGETS[:2]
    }
    monkeypatch.setattr(library, "load_tool_bindings", lambda: whole)
    assert LibraryPublication(None, None, "tenant").owed() == 2


def test_an_agent_that_the_engine_refuses_is_not_owed() -> None:
    report = ShippedAgentsReport()
    assert report.owed() == len(report.failed) > 0
    report.record(report.failed, complete=False)
    assert report.owed() > 0
    report.record({"arbora": "the engine refuses it"})
    assert report.owed() == 0
