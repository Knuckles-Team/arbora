"""Who reads the records of a connected server's sources (ARBORA-OPS-R020.6.11), and who
changes something at a server that arbora calls with one login (ARBORA-IDENTITY-R047).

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

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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
    readers: tuple[str, ...] = Field(min_length=1, examples=[["group:finance"]])
    #: The readers as they are now. The plan shows both, and a change in between voids it.
    replaces: tuple[str, ...] = Field(min_length=1, examples=[["idm:administrator"]])
    #: Who may change something there; left out, it stays as it is.
    writers: tuple[str, ...] | None = Field(default=None, min_length=1)
    #: The writers as they are now, whenever ``writers`` is given.
    replaces_writers: tuple[str, ...] | None = Field(default=None, min_length=1)

    @field_validator("readers", "replaces")
    @classmethod
    def _valid(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return checked_readers(value)

    @field_validator("writers", "replaces_writers")
    @classmethod
    def _valid_if_given(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        return None if value is None else checked_readers(value)

    @model_validator(mode="after")
    def _writers_both(self) -> FleetSetReadersParams:
        if (self.writers is None) != (self.replaces_writers is None):
            raise ValueError("writers and replaces_writers come together")
        return self


class FleetSetReadersResult(BaseModel):
    value: dict[str, Any]


def _require_owner(context: Any, owner: str) -> None:
    """The person this server belongs to; an administrator when it belongs to nobody."""
    if owner and owner == context.caller.principal:
        return
    if CONTROL not in context.caller.effective_scopes:
        raise OperationRefused("SCOPE_REQUIRED", {"missing_scopes": [CONTROL]})
    if owner:
        step = "The person whose login it uses sets the readers. You can disable or remove the server."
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


def _require_unchanged(
    readers_of: Any, name: str, record: Any, params: Mapping[str, Any]
) -> None:
    """The lists of now must be those that the plan showed, and not from the fleet file."""
    given = {"readers": params["replaces"], "writers": params.get("replaces_writers")}
    for field, shown in given.items():
        if shown is None:
            continue
        if readers_of.in_file(name, field):
            step = "The entry of this server in the fleet file names them. Change it there."
            refusal = {"reason": "stated_in_the_fleet_file", "next_step": step}
            raise OperationRefused("CONFLICT", refusal)
        if tuple(readers_of.of(name, record, field)) != tuple(shown):
            raise OperationRefused("CONFLICT", {"reason": f"the {field} changed"})


def _new_writers(params: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    """The writers to set; nothing when they stay as they are."""
    writers = params.get("writers")
    return {} if writers is None else {"writers": tuple(writers)}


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
    _require_owner(context, readers_of.owner(name))
    _require_unchanged(readers_of, name, record, params)
    given = _new_writers(params)
    readers = await service.set_readers(
        context.caller,
        name,
        tuple(params["readers"]),
        revision=record.revision,
        **given,
    )
    return {
        "value": {
            "name": name,
            "readers": list(readers),
            **{field: list(names) for field, names in given.items()},
            "holds_for": "each call, and records sent from now on. Records from before keep their old "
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
    servers = _servers(status, asked)
    readers = {name: _listed(readers_of, name) for name in servers}
    writers = {name: _listed(readers_of.writers, name) for name in servers}
    gone = await _gone(context, _people_in(*readers.values(), *writers.values()))
    return {
        **status,
        "source_readers": {
            name: _shown(row, gone, readers_of.owner(name))
            | _shown_writers(readers_of, name, writers[name])
            for name, row in readers.items()
        },
    }


def _people_in(*rows: tuple[str, ...]) -> set[str]:
    return {entry for row in rows for entry in row if entry.startswith(PERSON_ID)}


def _shown_writers(readers_of: Any, name: str, writers: tuple[str, ...]) -> Any:
    """Who changes something at a server with one login, and whether anybody chose that."""
    if not readers_of.is_shared(name):
        return {}
    chosen = readers_of.is_chosen(name)
    return {"writers": list(writers), "nobody_chose": not chosen}


def _servers(status: Mapping[str, Any], asked: Collection[str] | None) -> list[str]:
    """Each configured server, also one that does not run now: it starts at its first use.

    ``asked`` names the servers that the caller wants; none means all.
    """
    known = {*status["children"], *(status.get("release_proofs") or {})}
    return sorted(known.intersection(asked) if asked else known)


def _listed(readers_of: Any, name: str) -> tuple[str, ...]:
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
            summary="Set who may read a connected server and the records of its sources, "
            f"and who may change something there: people, roles, groups, or {EVERYBODY!r}",
            examples=(
                "let the finance group read the records of this connector",
                "open this connector for a group",
            ),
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
