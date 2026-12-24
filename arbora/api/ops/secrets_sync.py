"""Seed a service's secrets into the store, writing only what is missing (ARBORA-FLEET-R127).

``secrets.sync`` composes two capabilities the secret store connector declares: ``secrets.get``,
to learn whether ``<service>/<KEY>`` already holds a value, and ``secrets.set``, to write the
value supplied for a key that holds none. Arbora names no connector. A key that is stored is
kept and never overwritten; a key with neither a stored nor a supplied value is reported
missing. The call is a previewed plan before any write (``Confirm.PLAN``), and no value is
returned, logged or journaled: a stored value read for the existence check is dropped at once,
the audit carries only the params digest, and the result names keys and ``vault://`` references.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pydantic import Field, field_validator, model_validator

from arbora.api.domain.fleet.fleet_tool_call import call_capability, refused_result
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params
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
SET = "secrets.set"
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
    refs: dict[str, str]
    present: list[str]
    written: list[str]
    missing: list[str]


def _absent(result: Any) -> bool:
    """Whether the store answered that the secret does not exist (and nothing else went wrong)."""
    text = result.get("error") if isinstance(result, Mapping) else result
    return bool(_NOT_FOUND.search(str(text if text else result)))


async def _stored(context: Any, path: str) -> bool:
    """Whether ``path`` holds a secret; the value read is dropped here and never kept."""
    _binding, result = await call_capability(
        context, GET, {"key": path}, read_only=True
    )
    if not refused_result(result):
        return True
    if _absent(result):
        return False
    raise OperationRefused(
        "UNAVAILABLE", {"reason": "the secret store did not answer a read"}
    )


async def handle_secrets_sync(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Write each supplied value whose key is missing; keep what is stored; return no value."""
    service: str = params["service"]
    supplied: Mapping[str, str] = params.get("values") or {}
    present: list[str] = []
    written: list[str] = []
    missing: list[str] = []
    for key in params["env_keys"]:
        path = f"{service}/{key}"
        if await _stored(context, path):
            present.append(key)
        elif supplied.get(key):
            _binding, result = await call_capability(
                context, SET, {"key": path, "value": supplied[key]}, read_only=False
            )
            if refused_result(result):
                raise OperationRefused(
                    "UNAVAILABLE", {"reason": "the secret store did not accept a write"}
                )
            written.append(key)
        else:
            missing.append(key)
    return {
        "service": service,
        "refs": {key: f"vault://{service}/{key}" for key in params["env_keys"]},
        "present": present,
        "written": written,
        "missing": missing,
    }


def operations() -> tuple[OpSpec, ...]:
    return (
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

__all__ = ["handle_secrets_sync", "operations", "specs"]
