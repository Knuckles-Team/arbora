"""What the operator sets for the memory of runs (ARBORA-FLEET-R170.6)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["MemoryBounds"]


class MemoryBounds(BaseModel):
    """The bounds of the memory; a person can switch their own one off besides."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = True
    #: How many memories a run gets before its first model request, and in how many tokens.
    entries: int = Field(default=5, ge=1, le=50)
    tokens: int = Field(default=800, ge=50, le=8_000)
    #: The connectors whose answers may be in a result that a run keeps by itself.
    connectors: tuple[str, ...] = ()
