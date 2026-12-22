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

__all__ = [
    "CAPABILITY_CLASSES",
    "MONEY_CAPABILITIES",
    "Sensitivity",
    "class_capability",
    "is_sensitive",
    "may_move_money",
    "sensitivity_of",
]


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
        "secrets.get": _C,
        "mining.deep_train_predict": _C,
        "venue.account.binding": _C,
        "venue.orders.submit": _M,
        "venue.orders.cancel": _W,
        # Reads the positions of the person's own account, like the binding above.
        "venue.portfolio": _C,
        # Puts a strategy to work, so orders follow from it.
        "venue.strategy": _M,
        # Lets stopped orders run again.
        "venue.trading.resume": _M,
        # Stops orders. It is a brake and must never be refused as money.
        "venue.trading.halt": _W,
        "payment.send": _M,
        # Stores a new secret, like ``secrets.set``.
        "secrets.create": _C,
        "wallet.transfer": _M,
        # A signature is all that a transfer still needs.
        "wallet.sign": _M,
        "venue.market_data": _R,
        "venue.corporate_actions": _R,
        "venue.forecast_sample": _R,
        "venue.guide": _R,
        # Capability classes the built-in agents require (ARBORA-FLEET-R126 / BUILTIN-R017):
        # a class id is the catalog class with hyphens as underscores. A class is the
        # coarse "this fleet can do X"; the verbs a connector serves under it are its
        # own tools. Writes and credentials are named as such; the rest only read.
        "agent_library_write": _W,
        "blender": _W,
        "browser": _W,
        "calendar": _W,
        "ci": _W,
        "containers": _W,
        "crm": _W,
        "docs": _W,
        "drive": _W,
        "email": _W,
        "feeds": _R,
        "files": _W,
        "finance": _R,
        "git": _W,
        "graph": _R,
        "hosts": _W,
        "identity": _C,
        "image_gen": _W,
        "itsm": _W,
        "maps": _R,
        "marketplace": _W,
        "memory": _R,
        "messaging": _W,
        "papers": _R,
        "prompts": _R,
        "registry": _R,
        "search": _R,
        "secrets": _C,
        "sheets": _W,
        "social": _W,
        "telemetry": _R,
        "traces": _R,
        "tunnels": _W,
        "video_gen": _W,
        "voice": _W,
        "web": _R,
        "workstreams": _W,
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


#: The capability classes the built-in agents may require, as capability ids.
CAPABILITY_CLASSES: frozenset[str] = frozenset(
    name for name in _DEFINED if "." not in name
)


def class_capability(catalog_class: str) -> str:
    """The capability id of a catalog class (``image-gen`` is ``image_gen``)."""
    return catalog_class.replace("-", "_")


def sensitivity_of(capability: str) -> Sensitivity:
    """The class of one capability; an unlisted capability is ``UNCLASSIFIED``."""
    return _DEFINED.get(capability, Sensitivity.UNCLASSIFIED)


def is_sensitive(capability: str) -> bool:
    """Whether a provider's own priority may never decide who serves ``capability``."""
    return sensitivity_of(capability) is not Sensitivity.READ


def may_move_money(*capabilities: str) -> bool:
    """Whether a tool declared under ``capabilities`` is refused as money; one is enough.

    A capability nobody classed counts too, until this table names it.
    """
    refused = {Sensitivity.MONEY, Sensitivity.UNCLASSIFIED}
    return not refused.isdisjoint(map(sensitivity_of, capabilities))


#: Capabilities that place or change an order or move funds; the order-outlet guard
#: of the approvals path reads this set instead of defining its own.
MONEY_CAPABILITIES: frozenset[str] = frozenset(
    name for name, kind in _DEFINED.items() if kind is Sensitivity.MONEY
)
