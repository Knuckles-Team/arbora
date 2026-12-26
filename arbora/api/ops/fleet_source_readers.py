"""Who reads the records of a connected server's sources (ARBORA-OPS-R020.6.11).

``fleet.server.set_readers`` changes it for the records sent from then on. A server that
belongs to a person is that person's alone to open, also when an administrator connected it for
others. An administrator can disable or remove it, also when that person has left, but never read what that person's credential fetches. Every
other server is the administrators'.
``fleet.status`` shows an administrator the readers of each server, and names the ones that
no longer exist.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from arbora.api.domain.ingest.source_readers import (
    EVERYBODY,
    PERSON_ID,
    checked_readers,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import build_write_op
from arbora.api.registry import Confirm, OpSpec, PrincipalRule

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "FleetSetReadersParams",
    "handle_fleet_server_set_readers",
    "operations",
    "with_source_readers",
]

#: The right to administer the fleet; it is checked for whoever does not own the server.
CONTROL = "fleet:control"

#: The write is a compare-and-set on the record's revision.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {"fleet.server.set_readers": "medulla:CompareAndSetNodeFields"}
)


_SHARED = "set new readers with fleet.server.set_readers"
_OWNED = "its owner sets the readers; without the owner, disable or remove the server"


class FleetSetReadersParams(BaseModel):
    """The server, and its readers as the engine holds them, or ``everybody`` alone."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    readers: tuple[str, ...] = Field(min_length=1, max_length=255)
    #: The readers as they are now. The plan shows both, and a change in between voids it.
    replaces: tuple[str, ...] = Field(min_length=1, max_length=255)

    @field_validator("readers", "replaces")
    @classmethod
    def _valid(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return checked_readers(value)


class FleetSetReadersResult(BaseModel):
    value: dict[str, Any]


def _require_owner(context: Any, owner: str) -> None:
    """The person this server belongs to; an administrator when it belongs to nobody."""
    if owner and owner == context.caller.principal:
        return
    if CONTROL not in context.caller.effective_scopes:
        raise OperationRefused("SCOPE_REQUIRED", {"missing_scopes": [CONTROL]})
    if owner:
        step = "The person who connected it sets the readers. You can disable or remove the server."
        refusal = {"reason": "the_server_belongs_to_somebody_else", "next_step": step}
        raise OperationRefused("POLICY_DENIED", refusal)


async def _send_again(context: Any, server: str) -> list[dict[str, Any]]:
    """The exact calls that send the sources of ``server`` again."""
    runner = context.services.get("ingest_runner")
    sources = [] if runner is None else await runner.sources_of(context.caller, server)
    return [
        {
            "op": "ingest.sources.sync",
            "params": {"source_id": f"{server}/{source}", "mode": "full"},
        }
        for source in sources
    ]


async def _record(service: Any, name: str) -> Any:
    """The engine's record; another process may have changed it since the last read."""
    record = await service.registration(name)
    if record is None:
        raise OperationRefused("NOT_FOUND", {"reason": "SERVER_UNKNOWN"})
    return record


async def handle_fleet_server_set_readers(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Record the readers and say how the records from before get them."""
    if op.confirm is not Confirm.PLAN:
        raise OperationRefused("CONFIRMATION_REQUIRED")
    name = str(params["name"])
    service, readers_of = (
        context.services.get(one) for one in ("server_admin", "source_readers")
    )
    if service is None or readers_of is None:
        raise OperationRefused("UNAVAILABLE", {"code": "SERVER_REGISTRY_UNAVAILABLE"})
    record = await _record(service, name)
    _require_owner(context, readers_of.owner_under(name, record))
    if tuple(readers_of.of(name, record)) != tuple(params["replaces"]):
        raise OperationRefused("CONFLICT", {"reason": "the readers changed"})
    readers = await service.set_readers(
        context.caller, name, tuple(params["readers"]), revision=record.revision
    )
    return {
        "value": {
            "name": name,
            "readers": list(readers),
            "holds_for": "records sent from now on. Records from before keep their old "
            "readers until the calls in send_again have run",
            "send_again": await _send_again(context, name),
        }
    }


async def _exists(context: Any, person: str) -> bool:
    """Whether ``person`` still has an account that may sign in."""
    from arbora.api.ops.identity import user_record

    try:
        user = await user_record(context, person)
    except OperationRefused as refused:
        if refused.code == "USER_NOT_FOUND":
            return False
        raise
    return str(user.get("status") or "active") == "active"


async def _gone(context: Any, people: set[str]) -> set[str] | None:
    """The readers without a usable account; ``None`` when that cannot be looked up."""
    try:
        return {one for one in sorted(people) if not await _exists(context, one)}
    except (OperationRefused, RuntimeError):
        return None


async def with_source_readers(
    context: Any, status: Any, asked: Collection[str] | None = None
) -> Any:
    """``status`` with the readers of each ``asked`` server, for an administrator only."""
    readers_of = context.services.get("source_readers")
    if (
        readers_of is None
        or not isinstance(status, Mapping)
        or not isinstance(status.get("children"), Mapping)
        or CONTROL not in context.caller.effective_scopes
    ):
        return status
    readers = {name: _readers(readers_of, name) for name in _servers(status, asked)}
    people = {e for row in readers.values() for e in row if e.startswith(PERSON_ID)}
    gone = await _gone(context, people)
    return {
        **status,
        "source_readers": {
            name: _shown(row, gone, readers_of.owner(name))
            for name, row in readers.items()
        },
    }


def _servers(status: Mapping[str, Any], asked: Collection[str] | None) -> list[str]:
    """Each configured server, also one that does not run now: it starts at its first use.

    ``asked`` names the servers that the caller wants; none means all.
    """
    known = {*status["children"], *(status.get("release_proofs") or {})}
    return sorted(known.intersection(asked) if asked else known)


def _readers(readers_of: Any, name: str) -> tuple[str, ...]:
    try:
        return tuple(readers_of(name))
    except OperationRefused:
        return ()


def _shown(readers: tuple[str, ...], gone: set[str] | None, owner: str) -> Any:
    if gone is None:
        return {"readers": list(readers), "missing_readers": "not known"}
    missing = [entry for entry in readers if entry in gone]
    if not missing:
        return {"readers": list(readers)}
    return {
        "readers": list(readers),
        "missing_readers": missing,
        "hint": _OWNED if owner else _SHARED,
    }


def operations() -> tuple[OpSpec, ...]:
    return (
        build_write_op(
            op_id="fleet.server.set_readers",
            summary="Set who may read the records of a connected server's sources: people, "
            f"roles, or {EVERYBODY!r}. It holds for records sent from then on",
            examples=("let the finance group read the records of this connector",),
            params=FleetSetReadersParams,
            result=FleetSetReadersResult,
            handler="arbora.api.ops.fleet_source_readers.handle_fleet_server_set_readers",
            # The owner of a server needs no control right; the handler checks it for
            # everybody else.
            scope="mcp:delegate",
            confirm=Confirm.PLAN,
            principals=PrincipalRule.HUMAN_UNDELEGATED,
        ),
    )


specs = operations
