"""Seed a service's secrets into the store, writing only what is missing (ARBORA-FLEET-R129, R129.1).

``secrets.sync`` composes two capabilities the secret store connector declares: ``secrets.get``,
to learn whether ``<service>/<KEY>`` already holds a value, and ``secrets.create``, a write the
store refuses when the key exists. Arbora names no connector. A key that is stored is kept and
never overwritten: a key is written only after a read answered not found, a second read
immediately before the write answered not found, and a create the store itself refuses when the
key exists. The call is a previewed plan before any write (``Confirm.PLAN``), and no value is
returned, logged or journaled: a stored value read for the existence check is dropped at once,
the audit carries only the params digest, and the result names keys and ``vault://`` references.

The run is two explicit machines (R129.1): ``SecretsSyncRun`` and, per key, ``SecretsSyncKey``.
``transition`` decides every edge; any other pair raises ``SecretsSyncTransitionIllegal``. The
result lists come from the per-key outcomes, never from local lists.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from pydantic import Field, field_validator, model_validator

from arbora.api.domain.fleet.fleet_tool_call import call_capability, refused_result
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.plan import PlanState
from arbora.api.ops._common import Params, build_read_op
from arbora.api.ops.secrets_sync_record import read_run, store_run
from arbora.api.registry import (
    AuditClass,
    Composite,
    Confirm,
    Effect,
    Idempotency,
    OpSpec,
    PrincipalRule,
    Verb,
)

GET = "secrets.get"
CREATE = "secrets.create"
OP_ID = "secrets.sync"
SCOPE = "fleet:control"

_SERVICE = r"^[a-z0-9][a-z0-9_.-]{0,63}$"
_KEY = r"^[A-Za-z_][A-Za-z0-9_]{0,127}$"
_MAX_KEYS = 64
_MAX_VALUE_BYTES = 16_384
_NOT_FOUND = re.compile(r"\b404\b")


class SecretsSyncParams(Params):
    """The service, the keys it consumes and the values to seed for those that are missing."""

    service: str = Field(pattern=_SERVICE)
    env_keys: list[str] = Field(min_length=1, max_length=_MAX_KEYS)
    values: dict[str, str] = Field(default_factory=dict, repr=False)

    @field_validator("env_keys")
    @classmethod
    def _keys(cls, keys: list[str]) -> list[str]:
        if len(set(keys)) != len(keys) or not all(re.fullmatch(_KEY, k) for k in keys):
            raise ValueError("env_keys are distinct environment variable names")
        return keys

    @model_validator(mode="after")
    def _values_belong_to_keys(self) -> SecretsSyncParams:
        if not set(self.values) <= set(self.env_keys):
            raise ValueError("values name only keys of env_keys")
        if any(len(v.encode()) > _MAX_VALUE_BYTES for v in self.values.values()):
            raise ValueError("a value exceeds the size limit")
        return self


class SecretsSyncResult(Params):
    service: str
    run_id: str
    state: str
    refs: dict[str, str]
    present: list[str]
    written: list[str]
    missing: list[str]


class SecretsSyncRunParams(Params):
    """The run to read back: the plan reference the run was confirmed under."""

    run_id: str = Field(min_length=1, max_length=256)


class SecretsSyncRunResult(Params):
    """The stored record of one run: its state, the lease it held and one state per key."""

    run_id: str
    service: str
    state: str
    lease: dict[str, str]
    keys: dict[str, str]


class RunState(StrEnum):
    PREVIEWED = "previewed"
    RUNNING = "running"
    DONE = "done"
    ABORTED = "aborted"


class RunEvent(StrEnum):
    CONFIRM = "confirm"
    FINISH = "finish"
    ABORT = "abort"


class KeyState(StrEnum):
    UNCHECKED = "unchecked"
    PRESENT = "present"
    ABSENT = "absent"
    WRITTEN = "written"
    MISSING = "missing"
    FAILED = "failed"


class KeyEvent(StrEnum):
    READ_FOUND = "read_found"
    READ_ABSENT = "read_absent"
    READ_FAILED = "read_failed"
    NO_VALUE = "no_value"
    WRITE_OK = "write_ok"
    WRITE_CONFLICT = "write_conflict"
    WRITE_REFUSED = "write_refused"


RUN = "secrets_sync_run"
KEY = "secrets_sync_key"
_R, _RE, _K, _KE = RunState, RunEvent, KeyState, KeyEvent

#: Every legal edge of both machines (ARBORA-FLEET-R129.1), keyed by machine, state and event.
EDGES: Mapping[tuple[str, str, str], str] = MappingProxyType(
    {
        (RUN, _R.PREVIEWED, _RE.CONFIRM): _R.RUNNING,
        (RUN, _R.RUNNING, _RE.FINISH): _R.DONE,
        (RUN, _R.RUNNING, _RE.ABORT): _R.ABORTED,
        (KEY, _K.UNCHECKED, _KE.READ_FOUND): _K.PRESENT,
        (KEY, _K.UNCHECKED, _KE.READ_ABSENT): _K.ABSENT,
        (KEY, _K.UNCHECKED, _KE.READ_FAILED): _K.FAILED,
        (KEY, _K.ABSENT, _KE.READ_FOUND): _K.PRESENT,
        (KEY, _K.ABSENT, _KE.READ_FAILED): _K.FAILED,
        (KEY, _K.ABSENT, _KE.NO_VALUE): _K.MISSING,
        (KEY, _K.ABSENT, _KE.WRITE_OK): _K.WRITTEN,
        (KEY, _K.ABSENT, _KE.WRITE_CONFLICT): _K.PRESENT,
        (KEY, _K.ABSENT, _KE.WRITE_REFUSED): _K.FAILED,
    }
)
#: The guards an edge needs, by the guard names of the specification.
GUARDS: Mapping[tuple[str, str, str], frozenset[str]] = MappingProxyType(
    {
        (RUN, _R.PREVIEWED, _RE.CONFIRM): frozenset({"lease_consumed"}),
        (RUN, _R.RUNNING, _RE.FINISH): frozenset({"no_key_failed"}),
        (KEY, _K.ABSENT, _KE.WRITE_OK): frozenset({"value_supplied", "still_absent"}),
    }
)
RUN_TERMINALS = frozenset({_R.DONE, _R.ABORTED})
KEY_TERMINALS = frozenset({_K.PRESENT, _K.WRITTEN, _K.MISSING, _K.FAILED})
_ENUM: Mapping[str, Any] = MappingProxyType({RUN: RunState, KEY: KeyState})


class SecretsSyncTransitionIllegal(RuntimeError):
    code = "SECRETS_SYNC_TRANSITION_ILLEGAL"

    def __init__(self, machine: str, state: str, event: str) -> None:
        super().__init__(f"{self.code}: {machine} {state} --{event}-->")
        self.machine = machine
        self.from_state = state
        self.event = event


def transition(
    machine: str, state: str, event: str, held: frozenset[str] = frozenset()
) -> Any:
    """The one function that decides every edge of both machines.

    ``held`` names the guards that hold for this firing; an edge whose guards are not all
    held is refused like an absent edge, and nothing changes.
    """
    key = (machine, str(state), str(event))
    target = EDGES.get(key)
    if target is None or not GUARDS.get(key, frozenset()) <= held:
        raise SecretsSyncTransitionIllegal(machine, str(state), str(event))
    return _ENUM[machine](target)


@dataclass
class SyncRun:
    """The run record: the run state and one outcome per key, all as data."""

    state: RunState
    outcomes: dict[str, KeyState]

    def fire(self, event: RunEvent, held: frozenset[str] = frozenset()) -> None:
        self.state = transition(RUN, self.state, event, held)

    def keys_in(self, wanted: KeyState, order: list[str]) -> list[str]:
        return [key for key in order if self.outcomes.get(key) is wanted]


def _absent(result: Any) -> bool:
    """Whether the store answered that the secret does not exist (and nothing else went wrong)."""
    text = result.get("error") if isinstance(result, Mapping) else result
    return bool(_NOT_FOUND.search(str(text if text else result)))


_EXISTS = re.compile(r"check-and-set|\bcas\b", re.IGNORECASE)


async def _read(context: Any, path: str) -> KeyEvent:
    """One read of ``path``; the value read is dropped here and never kept."""
    _binding, result = await call_capability(context, GET, {"key": path})
    if not refused_result(result):
        return KeyEvent.READ_FOUND
    return KeyEvent.READ_ABSENT if _absent(result) else KeyEvent.READ_FAILED


async def _create(context: Any, path: str, value: str) -> KeyEvent:
    """One create-if-absent of ``path``: the store refuses it when the key exists."""
    _binding, result = await call_capability(
        context, CREATE, {"key": path, "value": value}
    )
    if not refused_result(result):
        return KeyEvent.WRITE_OK
    text = str(result.get("error") if isinstance(result, Mapping) else result)
    return KeyEvent.WRITE_CONFLICT if _EXISTS.search(text) else KeyEvent.WRITE_REFUSED


async def _write_if_still_absent(context: Any, path: str, value: str) -> KeyState:
    """The re-read guard and the create, from ``Absent``."""
    again = await _read(context, path)
    if again is not KeyEvent.READ_ABSENT:
        return transition(KEY, KeyState.ABSENT, again)
    held = frozenset({"still_absent"} | ({"value_supplied"} if value else set()))
    outcome = await _create(context, path, value)
    return transition(KEY, KeyState.ABSENT, outcome, held)


async def _settle(context: Any, path: str, value: str | None) -> KeyState:
    """Drive one key from ``Unchecked`` to a terminal state."""
    first = transition(KEY, KeyState.UNCHECKED, await _read(context, path))
    if first is not KeyState.ABSENT:
        return first
    if not value:
        return transition(KEY, KeyState.ABSENT, KeyEvent.NO_VALUE)
    return await _write_if_still_absent(context, path, value)


def _result(service: str, keys: list[str], run: SyncRun, run_id: str) -> dict[str, Any]:
    """The answer, read from the per-key outcomes of the run record."""
    return {
        "service": service,
        "run_id": run_id,
        "state": str(run.state),
        "refs": {key: f"vault://{service}/{key}" for key in keys},
        "present": run.keys_in(KeyState.PRESENT, keys),
        "written": run.keys_in(KeyState.WRITTEN, keys),
        "missing": run.keys_in(KeyState.MISSING, keys),
    }


def _abort(service: str, keys: list[str], run: SyncRun) -> OperationRefused:
    run.fire(RunEvent.ABORT)
    return OperationRefused(
        "UNAVAILABLE",
        {
            "reason": "the secret store did not answer a read or accept a write",
            "outcomes": {k: str(v) for k, v in run.outcomes.items()},
            "service": service,
        },
    )


def _held_at_confirm(context: Any) -> frozenset[str]:
    """The guards that hold when the run is confirmed: ``lease_consumed`` is read from the
    lease the pipeline handed over, and holds only for a lease the machine reads as consumed."""
    lease = getattr(context, "plan_lease", None)
    consumed = lease is not None and lease.state is PlanState.CONSUMED
    return frozenset({"lease_consumed"} if consumed else ())


def _lease_data(context: Any) -> dict[str, str]:
    lease = getattr(context, "plan_lease", None)
    return {} if lease is None else {"id": lease.id, "state": str(lease.state)}


async def handle_secrets_sync(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Write each supplied value whose key is absent; keep what is stored; return no value.

    The pipeline runs a ``Confirm.PLAN`` handler after it consumed the plan lease
    (ARBORA-OPS-R901) and hands that lease to the context; the ``confirm`` edge holds
    ``lease_consumed`` only when the lease is there and consumed. The finished or aborted
    run is stored as data and read back by its run id (``secrets.sync_run``).
    """
    service: str = params["service"]
    keys: list[str] = list(params["env_keys"])
    supplied: Mapping[str, str] = params.get("values") or {}
    run = SyncRun(RunState.PREVIEWED, {})
    try:
        run.fire(RunEvent.CONFIRM, _held_at_confirm(context))
    except SecretsSyncTransitionIllegal as refused:
        raise OperationRefused(
            "PLAN_NOT_CONSUMED", {"reason": "the confirmed plan lease is not consumed"}
        ) from refused
    run_id = context.plan_lease.id
    for key in keys:
        run.outcomes[key] = await _settle(
            context, f"{service}/{key}", supplied.get(key)
        )
        if run.outcomes[key] is KeyState.FAILED:
            refusal = _abort(service, keys, run)
            await store_run(context, run_id, service, run)
            raise refusal
    clean = KeyState.FAILED not in run.outcomes.values()
    run.fire(RunEvent.FINISH, frozenset({"no_key_failed"} if clean else ()))
    await store_run(context, run_id, service, run)
    return _result(service, keys, run, run_id)


async def handle_secrets_sync_run(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The stored record of one run, by the run id its result named."""
    return await read_run(context, params["run_id"])


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="secrets.sync_run",
            summary="Read back the stored record of one secrets.sync run by its run id",
            examples=("show the secrets sync run for this plan",),
            params=SecretsSyncRunParams,
            result=SecretsSyncRunResult,
            handler="arbora.api.ops.secrets_sync.handle_secrets_sync_run",
            scope=SCOPE,
        ),
        OpSpec(
            id=OP_ID,
            verb=Verb.ACT,
            summary="Seed a service's missing secrets into the secret store, keeping what is stored",
            examples=("seed the secrets this service needs into the vault",),
            params=SecretsSyncParams,
            result=SecretsSyncResult,
            binding=Composite(
                handler="arbora.api.ops.secrets_sync.handle_secrets_sync"
            ),
            scopes=frozenset({SCOPE}),
            effect=Effect.WRITE,
            confirm=Confirm.PLAN,
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.EVENT,
            principals=PrincipalRule.HUMAN_UNDELEGATED,
        ),
    )


specs = operations

__all__ = [
    "handle_secrets_sync",
    "handle_secrets_sync_run",
    "operations",
    "specs",
    "transition",
]
