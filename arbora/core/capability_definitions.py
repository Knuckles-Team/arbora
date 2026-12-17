"""What each capability is: a read, or a decision that needs one accountable provider.

ARBORA-FLEET-R126. A connector declares which capabilities it serves; it never
declares how dangerous they are. That belongs to the capability, so it is defined
here, in core. A capability that writes, moves money or carries a credential is
*sensitive*: a provider's self-declared ``priority`` never decides between
connectors for it. Exactly one admitted provider binds, and with several the
operator chooses one (``AgentConfig.capability_providers``, data).

A capability this table does not list is treated as sensitive. Adding a pure read
here is a deliberate act; forgetting to classify a new write fails closed.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

__all__ = ["MONEY_CAPABILITIES", "Sensitivity", "is_sensitive", "sensitivity_of"]


class Sensitivity(StrEnum):
    """Why a capability may not be won by a provider's own priority."""

    READ = "read"
    WRITE = "write"
    MONEY = "money"
    CREDENTIAL = "credential"
    UNCLASSIFIED = "unclassified"


_R, _W, _M, _C = (
    Sensitivity.READ,
    Sensitivity.WRITE,
    Sensitivity.MONEY,
    Sensitivity.CREDENTIAL,
)

_DEFINED: Mapping[str, Sensitivity] = MappingProxyType(
    {
        "web.search": _R,
        "web.extract": _R,
        "host.hardware": _R,
        "host.management_inventory": _R,
        "cluster.swarm.membership": _R,
        "cluster.k8s.membership": _R,
        "workload.scale.deployment": _W,
        "workload.scale.statefulset": _W,
        "workload.rollback": _W,
        "messaging.post.mattermost": _W,
        "secrets.set": _C,
        "secrets.sync": _C,
        "mining.deep_train_predict": _C,
        "venue.account.binding": _C,
        "venue.orders": _M,
        "venue.portfolio": _M,
        "venue.strategy": _M,
        "venue.market_data": _R,
        "venue.corporate_actions": _R,
        "venue.forecast_sample": _R,
        "venue.guide": _R,
        "venue.markets.list": _R,
        "venue.markets.search": _R,
        "venue.markets.get": _R,
        "venue.events.list": _R,
        "venue.events.search": _R,
        "venue.events.get": _R,
        "venue.orders.list": _R,
        "venue.orders.search": _R,
        "venue.orders.get": _R,
        "venue.ledger.list": _R,
    }
)


def sensitivity_of(capability: str) -> Sensitivity:
    """The class of one capability; an unlisted capability is ``UNCLASSIFIED``."""
    return _DEFINED.get(capability, Sensitivity.UNCLASSIFIED)


def is_sensitive(capability: str) -> bool:
    """Whether a provider's own priority may never decide who serves ``capability``."""
    return sensitivity_of(capability) is not Sensitivity.READ


#: Capabilities that place or change an order or move funds; the order-outlet guard
#: of the approvals path reads this set instead of defining its own.
MONEY_CAPABILITIES: frozenset[str] = frozenset(
    name for name, kind in _DEFINED.items() if kind is Sensitivity.MONEY
)
