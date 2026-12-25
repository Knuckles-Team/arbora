"""What arbora publishes after it serves, tried until it is there (ARBORA-HOST-R051).

A first start publishes the decision schemas, the deployment library and the shipped
agents. None of them decides whether a person can sign in, read or work, so arbora
serves first and publishes on its background thread. What needs an unpublished
component refuses with "not ready yet"; the readiness report names the count.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any

from arbora.access.action_policy import ActionPolicies
from arbora.api.domain.agent_host import shipped_library as shipped
from arbora.mcp_server.background import SystemClock
from arbora.mcp_server.served_schema import (
    _deployment_library_startup,
    _shipped_agents_startup,
    _with_task_plan_schema,
)
from arbora.observability.start_machine import ArboraStart

logger = logging.getLogger(__name__)

#: The readiness check, and the key of the request bindings that names this object.
HEALTH_PROBE = "startup_publications"
SCHEMAS = "decision_schemas"
LIBRARY = "deployment_library"
AGENTS = "shipped_agents"
#: The pause before a failed publication is tried again, and its bound, in seconds.
FIRST_PAUSE_S = 5.0
LONGEST_PAUSE_S = 300.0
#: After so many failed tries nobody is told any more that it takes only a moment.
TRIES_FOR_A_MOMENT = 3


@dataclass(slots=True)
class _Publication:
    """One publisher, how many components it still owes, and how its tries ended."""

    publish: Callable[[], Awaitable[Any]]
    owed: Callable[[], int]
    finished: bool = False
    tries: int = 0
    last_error: str | None = None

    async def attempt(self, name: str) -> None:
        self.tries += 1
        try:
            await self.publish()
        except Exception as failed:  # the report names it, and it is tried again
            self.last_error = type(failed).__name__
            logger.warning("%s was not published", name, exc_info=True)
            return
        self.finished = self.owed() == 0
        self.last_error = None if self.finished else "NOT_PUBLISHED"

    def state(self) -> dict[str, Any]:
        return {
            "pending": self.owed(),
            "tries": self.tries,
            "last_error": self.last_error,
        }


class StartupPublications:
    """The background service that publishes, and what it still has to publish."""

    def __init__(self, clock: Any = None) -> None:
        self._items: dict[str, _Publication] = {}
        self._clock = clock or SystemClock()
        #: The start of arbora, which is complete once these are there.
        self.start = ArboraStart(self._all_there)

    def add(
        self, name: str, publish: Callable[[], Awaitable[Any]], owed: Callable[[], int]
    ) -> None:
        """``owed`` counts the components of ``name`` a further try can still publish."""
        self._items[name] = _Publication(publish, owed)

    def services(self) -> tuple[Any, ...]:
        """This object as a background service, on a host that publishes something."""
        return (self,) if self._items else ()

    def waits_for(self, name: str) -> bool:
        """Whether ``name`` is still being published, so its reader asks again later."""
        item = self._items.get(name)
        return item is not None and not item.finished and item.owed() > 0

    def agents_missing(self) -> str:
        """Why a shipped agent is not there, as a reason of ``AgentStartRefused``."""
        if not self.waits_for(AGENTS):
            return "agent_not_set_up"
        failed = self._items[AGENTS].tries >= TRIES_FOR_A_MOMENT
        return "agent_set_up_fails" if failed else "agent_being_set_up"

    async def run(self, should_stop: Callable[[], bool]) -> None:
        """Publish everything side by side; each one is tried until it is there."""
        await asyncio.gather(
            *(self._publish(name, should_stop) for name in self._items)
        )
        self.start.tell_published()

    def _all_there(self) -> bool:
        return all(item.finished for item in self._items.values())

    async def _publish(self, name: str, should_stop: Callable[[], bool]) -> None:
        item, pause = self._items[name], FIRST_PAUSE_S
        while not should_stop():
            await item.attempt(name)
            if item.finished:
                return
            await self._clock.sleep(pause)
            pause = min(pause * 2, LONGEST_PAUSE_S)

    def probe(self, _session: Any = None) -> dict[str, Any]:
        """Never gates: a host serves people while a component is not there yet."""
        waiting = {k: v.state() for k, v in self._items.items() if not v.finished}
        if not waiting:
            return {"name": HEALTH_PROBE, "status": "ok"}
        return {
            "name": HEALTH_PROBE,
            "status": "degraded",
            "reason": "arbora still publishes components of its own",
            "detail": {
                "pending": sum(state["pending"] for state in waiting.values()),
                "by_name": waiting,
            },
        }


def _bound_to_process(
    session: Callable[[], Any], publish: Callable[[], Awaitable[Any]]
) -> Callable[[], Awaitable[Any]]:
    """``publish`` with the session of the process, on a thread that has none."""
    from arbora.security.session import use_session

    async def attempt() -> None:
        with use_session(session()):
            await publish()

    return attempt


def _with_startup_publications(
    bindings: Mapping[str, Any] | None,
    pool: Any,
    graph: str,
    connect_context: Callable[[str], Any],
    session: Callable[[], Any],
    action_policies: ActionPolicies,
) -> tuple[Mapping[str, Any] | None, StartupPublications]:
    """The three publishers of a served host, and what its readers ask them.

    They run beside the server, where nothing has bound a session, so each try binds
    the one of the process (ARBORA-HOST-R051).
    """
    bound_to_process = partial(_bound_to_process, session)
    publications = StartupPublications()
    if bindings is None:
        return None, publications
    process = (pool, graph, connect_context, session, action_policies)
    bindings, publish_schemas = _with_task_plan_schema(bindings, *process)
    bound = dict(bindings or {})
    if publish_schemas is not None:
        publications.add(
            SCHEMAS,
            bound_to_process(publish_schemas),
            partial(_unpublished_schemas, bound, session),
        )
    library = _deployment_library_startup(*process)
    publications.add(LIBRARY, bound_to_process(library.publish), library.owed)
    report = shipped.ShippedAgentsReport()
    agents = bound_to_process(_shipped_agents_startup(*process, report))
    publications.add(AGENTS, agents, report.owed)
    bound["shipped_agents"] = report
    bound["publication_waits"] = publications.waits_for
    bound["agents_missing"] = publications.agents_missing
    return bound, publications


def _unpublished_schemas(
    bindings: Mapping[str, Any], session: Callable[[], Any]
) -> int:
    """How many decision schemas the served tenant has no pin of yet."""
    ranks = (bindings.get("catalog_rank_schema_pins") or {}).values()
    pins = [bindings.get("task_plan_schema_pins"), *ranks]
    tenant = str(session().tenant)
    return sum(pin is not None and pin.pin_for(tenant) is None for pin in pins)


def _publication_probes(
    bindings: Mapping[str, Any] | None, publications: StartupPublications
) -> dict[str, Callable[..., Any]]:
    """The readiness checks of what the host publishes itself."""
    report = (bindings or {}).get("shipped_agents")
    if report is None:
        return {}
    return {HEALTH_PROBE: publications.probe, shipped.HEALTH_PROBE: report.probe}


__all__ = [
    "AGENTS",
    "HEALTH_PROBE",
    "LIBRARY",
    "SCHEMAS",
    "StartupPublications",
]
