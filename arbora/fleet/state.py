"""The fleet's owned run-time state (ARBORA-HOST-R039.2).

``FleetState`` is the ``fleet`` field of the host context. Each part owns its
lock and changes only through its own methods; the multiplexer takes the state
in its constructor and every other reader receives it by argument.
"""

from __future__ import annotations

import threading
import weakref
from dataclasses import dataclass, field
from typing import Any

from arbora.api.domain.fleet.catalog_reader import DeferredFleetCatalogReader
from arbora.api.domain.fleet.plan_confirmation import PlanConfirmations
from arbora.api.domain.fleet.ranking import HostRanking
from arbora.core.settings import RuntimeConfig
from arbora.ecosystem.late_use_cases import LateUseCases
from arbora.fleet.actor_exchange import ActorExchange
from arbora.fleet.approval_voucher import SessionKeys
from arbora.fleet.credential_reuse import CredentialReuse
from arbora.fleet.declarations import Declarations, KnownBodies
from arbora.fleet.gateway_ops import ConfirmingTools
from arbora.fleet.handed_packs import HandedPacks
from arbora.fleet.oauth_brokers import RemoteOAuthBrokers
from arbora.fleet.virtual_catalog import VirtualCatalog

__all__ = ["FleetState", "LiveMultiplexers"]


class LiveMultiplexers:
    """The multiplexers of one fleet whose child gauges a metrics scrape samples."""

    __slots__ = ("_live",)

    def __init__(self) -> None:
        self._live: weakref.WeakSet[Any] = weakref.WeakSet()

    def add(self, multiplexer: Any) -> None:
        self._live.add(multiplexer)

    def sample_child_health_gauges(self) -> None:
        """Refresh every live multiplexer's child gauges for a ``/metrics`` scrape.

        CONCEPT:MERISTEM-ECO.multiplexer.running-vs-dispatchable-metrics — child
        health is live-object state, not an event stream, so it must be sampled at
        scrape time or the gauges only ever move when somebody happens to call
        ``multiplexer_status``. ``status_snapshot()`` publishes the gauges itself,
        so calling it IS the sample.
        """
        for multiplexer in tuple(self._live):
            multiplexer.status_snapshot()


@dataclass(frozen=True, slots=True)
class FleetState:
    """Every owned run-time object of one fleet."""

    multiplexers: LiveMultiplexers = field(default_factory=LiveMultiplexers)
    oauth_brokers: RemoteOAuthBrokers = field(default_factory=RemoteOAuthBrokers)
    confirmations: PlanConfirmations = field(default_factory=PlanConfirmations)
    #: The keys that sign approvals, each with the one session it belongs to.
    voucher_keys: SessionKeys = field(default_factory=SessionKeys)
    confirming_tools: ConfirmingTools = field(default_factory=ConfirmingTools)
    virtual_catalog: VirtualCatalog = field(default_factory=VirtualCatalog)
    declarations: Declarations = field(default_factory=Declarations)
    use_cases: LateUseCases = field(default_factory=LateUseCases)
    #: What the packs of this process hold, for the catalog read.
    bodies: KnownBodies = field(default_factory=KnownBodies)
    #: The finished packs that the first handshakes hand on to the onboarding.
    packs: HandedPacks = field(default_factory=HandedPacks)
    #: One refresh of the served catalog at a time: the start and the passes both do it.
    catalog_turn: threading.Lock = field(default_factory=threading.Lock)
    #: Set once the packs of the connectors are in, or none is to come.
    connectors_imported: threading.Event = field(default_factory=threading.Event)
    #: Set once the start has tried to import arbora's own packs.
    own_packs_tried: threading.Event = field(default_factory=threading.Event)
    #: The one ranking port every fleet ranking site asks (ARBORA-FLEET-R083).
    ranking: HostRanking = field(default_factory=HostRanking)
    #: The one fleet catalog authority; startup installs the engine-backed reader once.
    catalog_reader: DeferredFleetCatalogReader = field(
        default_factory=DeferredFleetCatalogReader
    )
    actor: ActorExchange = field(default_factory=ActorExchange)
    credentials: CredentialReuse = field(default_factory=CredentialReuse)
    #: The host's configuration view; every fleet reader takes its settings from it.
    config: RuntimeConfig = field(default_factory=RuntimeConfig)

    def __post_init__(self) -> None:
        self.oauth_brokers.use(self.config)

    @property
    def actor_issuer(self) -> Any:
        """The exchange issuer of delegated identity, or ``None`` until bound."""
        return self.actor.issuer

    def actor_claims(self, actor: Any) -> Any:
        return self.actor.claims(actor)

    def actor_audit(self, event: Any) -> None:
        self.actor.audit(event)
