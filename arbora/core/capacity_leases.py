"""The one rule for which capacity leases hold capacity.

The engine's capacity lease machine (``CapacityLeaseState::holds_capacity``)
counts a lease against its cell only while it is ``granted`` or ``running``:
a ``requested`` or ``queued`` lease waits for a slot it does not hold yet, and
``released``, ``expired`` and ``revoked`` are terminal. Every arbora reader of
a cell's leases sums the held amount through :func:`held_amount`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

#: The lease states that count against a cell's capacity.
HOLDING_LEASE_STATES = frozenset({"granted", "running"})


def held_amount(leases: Iterable[Mapping[str, Any]] | None) -> int:
    """The capacity the given leases hold: the sum over holding states."""
    return sum(
        int(lease["amount"])
        for lease in leases or ()
        if str(lease.get("state")) in HOLDING_LEASE_STATES
    )


__all__ = ["HOLDING_LEASE_STATES", "held_amount"]
