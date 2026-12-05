"""The engine's capacity lease states, shared by the fleet and the served ops."""

#: The lease states that no longer hold capacity; every other state does.
RELEASED_LEASE_STATES = frozenset({"released", "expired", "reclaimed"})
