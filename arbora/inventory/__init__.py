"""Deterministic machine inventory: records, probes and descriptions (ARBORA-OPS-R959)."""

from arbora.inventory.describe import (
    MachineFacts,
    facts_from_rows,
    render_machine_markdown,
)

__all__ = ["MachineFacts", "facts_from_rows", "render_machine_markdown"]
