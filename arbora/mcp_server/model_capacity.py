"""What the served composition knows of the models' places (ARBORA-CAPACITY-R752)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any

from arbora.core.environment import read_env
from arbora.core.model_registry import model_entries, model_entry
from arbora.core.settings import RuntimeConfig
from arbora.fleet.capacity_binding import model_capacity_ask
from arbora.fleet.model_processes import LiveProcesses, require_places
from arbora.fleet.model_slots import (
    ModelObservations,
    declared_bounds,
    places_of,
    warn_undeclared_endpoints,
)

__all__ = ["ModelCapacityBindings", "declared_processes", "with_model_capacity"]

Send = Callable[[str, dict[str, Any], str], Awaitable[Any]]


def declared_processes() -> int:
    """How many arbora processes the operator runs."""
    return int(read_env("ARBORA_REPLICAS") or 1)


@dataclass(frozen=True, slots=True)
class ModelCapacityBindings:
    """The bindings of the models' places, and what begins once arbora serves."""

    config: RuntimeConfig
    bindings: Mapping[str, Any]

    def start(self) -> None:
        warn_undeclared_endpoints(model_entries(self.config))
        self.bindings["model_processes"].start()


def with_model_capacity(
    config: RuntimeConfig,
    send: Send,
    session: Callable[[], Any],
    tenant_pin: Callable[[str], Any],
) -> ModelCapacityBindings:
    """Bind the engine question and the count of processes; refuse too many processes."""
    observations = ModelObservations()
    entry_of = partial(model_entry, config=config)
    processes = declared_processes()
    entries = model_entries(config)
    require_places({n: places_of(e) for n, e in entries.items()}, processes)

    def tenant() -> str:
        return str(session().tenant)

    async def observed(name: str) -> Any:
        bounds = declared_bounds(entry_of(name), now_ms=observations.clock_ms())
        return observations.recorded(name), bounds

    async def model_ask(endpoint: str) -> Any:
        """One engine ``model_capacity`` question for one configured endpoint."""
        asker = tenant()

        async def decide(request: dict[str, Any]) -> Any:
            return await send("Decide", {"request": request}, asker)

        return await model_capacity_ask(
            decide, observed, tenant=asker, feature_schema=tenant_pin(asker)
        )(endpoint)

    return ModelCapacityBindings(
        config,
        {
            "model_capacity_ask": model_ask,
            "model_observations": observations,
            "model_entry_of": entry_of,
            "arbora_processes": processes,
            "model_processes": LiveProcesses(send, tenant, processes),
        },
    )
