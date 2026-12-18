"""What the secret store connector declares (test data): its recorded ``secrets.*`` claims.

Read from ``secret_store_recording.json``, which ``scripts/record_connector_surface.py``
writes from the connector; never edited by hand (``tests/finance/test_venue_recording.py``
holds the digest check for every recording).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from arbora.api.domain.fleet.conformance import DeployedPack
from arbora.fleet.declarations import Declarations

RECORDING: dict[str, Any] = json.loads(
    (Path(__file__).parent / "secret_store_recording.json").read_text(encoding="utf-8")
)
SERVER = "secret-store-mcp"
CAPABILITIES: list[dict[str, Any]] = RECORDING["capabilities"]
SERVED: dict[str, dict[str, list[str]]] = RECORDING["served"]


def declarations() -> Declarations:
    """The captured, admitted declaration of the secret store connector."""
    held = Declarations()
    held.remember(SERVER, {"capabilities": CAPABILITIES})
    held.remember_deployed(SERVER, DeployedPack(1, "c" * 64, {}))
    return held


class FakeStore:
    """The secret store as the connector's tools answer it, recorded.

    A get of an absent path is the connector's own ``API error: 404`` text. A create is the
    put with check-and-set zero: the store refuses it when the key exists, in the store's own
    words. Every call must fit the tool the recorded declaration maps the capability to.
    ``before_create`` runs just before a create, to play a writer that stores the key between
    arbora's re-read and its write.
    """

    def __init__(self, held: dict[str, str] | None = None, **options: Any) -> None:
        self.held = dict(held or {})
        self.creates: list[str] = []
        self.reads: list[str] = []
        self.fail_reads_for: set[str] = set(options.get("fail_reads_for", ()))
        self.refuse_creates = bool(options.get("refuse_creates", False))
        self.before_create: Any = options.get("before_create")

    def _fits(self, capability: str, arguments: dict[str, Any]) -> None:
        claim = next(c for c in CAPABILITIES if c["id"] == capability)
        mapped = {
            claim.get("arguments", {}).get(k, k).split(".")[0]: v
            for k, v in arguments.items()
        }
        served = SERVED[claim["tool"]]["params"]
        assert set(mapped) | set(claim.get("fixed", {})) <= set(served)

    async def call(self, _context: Any, capability: str, arguments: dict[str, Any]):
        assert capability in {"secrets.get", "secrets.create"}
        self._fits(capability, arguments)
        path = arguments["key"]
        if capability == "secrets.get":
            self.reads.append(path)
            if path in self.fail_reads_for:
                return None, {"error": "API error: 503: sealed"}
            if path in self.held:
                return None, {"data": {"data": {"value": self.held[path]}}}
            return None, {"error": "API error: 404: secret not found"}
        if self.before_create is not None:
            self.before_create(self, path)
        if self.refuse_creates:
            return None, {"error": "API error: 403: permission denied"}
        if path in self.held:
            return None, {
                "error": "API error: 400: check-and-set parameter did not match the "
                "current version"
            }
        self.held[path] = arguments["value"]
        self.creates.append(path)
        return None, {"data": {"version": 1}}


class FakeJournal:
    """The durable effect journal the run record is stored in: reserve, complete and read back."""

    def __init__(self) -> None:
        self.rows: dict[str, Any] = {}

    async def reserve(self, key: str, binding: str) -> Any:
        from arbora.api.invoke.audit import EffectReservation, ReservationState

        if key in self.rows:
            return self.rows[key]
        self.rows[key] = EffectReservation(key, ReservationState.ACQUIRED)
        return self.rows[key]

    async def complete(self, reference: str, outcome: Any) -> None:
        from arbora.api.invoke.audit import EffectReservation, ReservationState

        self.rows[reference] = EffectReservation(
            reference, ReservationState.COMPLETED, outcome
        )

    async def recorded(self, key: str) -> Any:
        row = self.rows.get(key)
        return row.outcome if row is not None and row.outcome is not None else None


_LEASES = iter(range(1, 10_000))


def run_context(
    *,
    lease_id: str | None = None,
    state: Any = None,
    journal: FakeJournal | None = None,
    tenant: str = "t1",
    **extra: Any,
) -> Any:
    """The context the pipeline hands a plan-confirmed handler: the consumed lease and the services."""
    from types import SimpleNamespace

    from arbora.api.invoke.plan import PlanLease, PlanState

    lease = PlanLease(
        lease_id or f"plan-{next(_LEASES)}",
        PlanState.CONSUMED if state is None else state,
    )
    return SimpleNamespace(
        plan_lease=lease,
        caller=SimpleNamespace(tenant=tenant),
        operation_services=SimpleNamespace(effects=journal or FakeJournal()),
        **extra,
    )
