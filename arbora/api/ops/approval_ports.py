"""What the approval check reads and writes, as the process identity (ARBORA-OPS-R918.15).

Everything here runs under the host's own service identity with exactly the scopes one call
needs. The decision record is an ``ApprovalReauth`` row: the engine takes one only from a
System identity. The expected content of a request arbora cannot compute again lives in the
process identity's own key space, which no other principal can reach.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import msgpack

from arbora.access.approval_clients import approval_clients
from arbora.access.approval_decision import (
    AUTO_APPROVED,
    DECISION_KIND,
    ApprovalAuthority,
)
from arbora.access.local_approval import LocalApprovalAuthority
from arbora.api.ops.engine_calls import node_rows, send_on_client
from arbora.identity.ports import identity_read_port

__all__ = [
    "APPROVAL_SCOPES",
    "BYPASS_NAMESPACE",
    "EXPECTED_NAMESPACE",
    "ExpectedGrants",
    "ProcessKeyValues",
    "ProcessNumbers",
    "compose_approval_authority",
]

EXPECTED_NAMESPACE = "approval.expected"
#: The process's own notes about the bypass: when it last reminded a person.
BYPASS_NAMESPACE = "approval.bypass"
_WRITE = frozenset({"node:write"})
_READ = frozenset({"node:read"})
#: A bounded, ordered read needs a query; of the scopes of the process this one admits it.
_QUERY = frozenset({"kg:admin"})
_OBSERVE = frozenset({"observe:read"})
_KV_READ = frozenset({"kv:read"})
_KV_WRITE = frozenset({"kv:write"})
#: The process token carries each of these by name; a wider scope does not stand for one.
APPROVAL_SCOPES = frozenset({"identity:read"}).union(
    _WRITE, _READ, _OBSERVE, _KV_READ, _KV_WRITE
)


class ProcessDirectory:
    """The engine's directory, read as the process identity."""

    def __init__(self, admin: Any, runtime: Any, service_claims: Any) -> None:
        self._admin, self._runtime, self._claims = admin, runtime, service_claims

    async def read(
        self,
        tenant: str,
        family: str,
        op: str,
        request: Mapping[str, Any] | None,
        *,
        expect: str,
    ) -> Any:
        port = identity_read_port(self._admin, self._runtime, self._claims, tenant)
        return await port.identity(None, {}, family, op, request, expect=expect)


class ProcessDecisionRecords:
    """``ApprovalReauth`` rows, created once and read back."""

    def __init__(self, runtime: Any, graph: str) -> None:
        self._runtime, self._graph = runtime, graph

    async def guarded(self, tenant: str) -> bool:
        async with self._runtime.as_service(tenant, required_scopes=_OBSERVE) as client:
            page = await send_on_client(
                client, "Introspect", {"section": "build"}, self._graph, key=None
            )
        rows = page.get("rows") if isinstance(page, Mapping) else None
        kinds = rows[0].get("protected_kinds") if rows else None
        return DECISION_KIND in (kinds or ())

    async def create(
        self, tenant: str, node_id: str, properties: Mapping[str, Any]
    ) -> None:
        params = {
            "node_id": node_id,
            "properties_msgpack": msgpack.packb(dict(properties), use_bin_type=True),
        }
        async with self._runtime.as_service(tenant, required_scopes=_WRITE) as client:
            await send_on_client(
                client, "CreateNodeIfAbsent", params, self._graph, key=None
            )

    async def read(self, tenant: str, node_id: str) -> Mapping[str, Any] | None:
        async with self._runtime.as_service(tenant, required_scopes=_READ) as client:
            answer = await send_on_client(
                client,
                "GetNodePropertiesBatch",
                {"node_ids": [node_id]},
                self._graph,
                key=None,
            )
        return dict(node_rows(answer)).get(node_id)

    async def newest_auto(
        self, tenant: str, person: str, since_ms: int, limit: int
    ) -> list[dict[str, Any]]:
        """The newest records of what arbora approved for ``person``, at most ``limit``."""
        # A JSON string is a Cypher string, so the id can not end the literal.
        query = (
            f"MATCH (r:{DECISION_KIND} "
            f"{{decision: '{AUTO_APPROVED}', approver: {json.dumps(person)}}}) "
            f"WHERE r.at_ms >= {int(since_ms)} "
            f"RETURN r ORDER BY r.at_ms DESC LIMIT {int(limit)}"
        )
        async with self._runtime.as_service(tenant, required_scopes=_QUERY) as client:
            rows = await client.query.cypher_read(query)
        return [dict(row["r"]) for row in rows]


class ProcessKeyValues:
    """The process identity's own, non-shared key space of one tenant.

    ``namespace`` is always a constant of the calling module; no value a caller chose
    reaches it.
    """

    def __init__(self, runtime: Any, graph: str, tenant: str) -> None:
        self._runtime, self._graph, self._tenant = runtime, graph, tenant

    async def send(
        self, method: str, params: dict[str, Any], key: str | None = None
    ) -> Any:
        scopes = _KV_WRITE if method == "KvCas" else _KV_READ
        async with self._runtime.as_service(
            self._tenant, required_scopes=scopes
        ) as client:
            return await send_on_client(client, method, params, self._graph, key=key)


class ProcessNumbers:
    """Numbers of the process that only ever rise."""

    def __init__(self, send: Callable[..., Awaitable[Any]]) -> None:
        self._send = send

    async def _read(self, key: str) -> tuple[int, int]:
        answer = await self._send("KvGet", {"namespace": BYPASS_NAMESPACE, "key": key})
        found = answer if isinstance(answer, Mapping) else {}
        return int(found.get("value") or 0), int(found.get("version") or 0)

    async def number(self, key: str) -> int:
        return (await self._read(key))[0]

    async def raise_number(self, key: str, value: int) -> None:
        """Raise the number of ``key``; a concurrent change wins."""
        now, version = await self._read(key)
        if value > now:
            await self._send(
                "KvCas",
                {
                    "namespace": BYPASS_NAMESPACE,
                    "key": key,
                    "expected_version": version,
                    "new": str(value),
                },
                f"{BYPASS_NAMESPACE}:{key}:{value}",
            )


class ProcessSwitches:
    """What people switched on, in the engine's record of each tenant (R918.29.1)."""

    def __init__(self, send: Callable[[str], Callable[..., Awaitable[Any]]]) -> None:
        """``send`` gives the calls of the process in one tenant."""
        self._send = send

    async def get(self, tenant: str, key: str) -> tuple[str, int]:
        answer = await self._send(tenant)(
            "KvGet", {"namespace": BYPASS_NAMESPACE, "key": key}
        )
        found = answer if isinstance(answer, Mapping) else {}
        # The engine keeps octets, whatever type the text had when it was sent.
        value = bytes(found.get("value") or b"").decode("utf-8", errors="replace")
        return value, int(found.get("version") or 0)

    async def cas(self, tenant: str, key: str, version: int, text: str) -> bool:
        digest = hashlib.sha256(text.encode()).hexdigest()
        answer = await self._send(tenant)(
            "KvCas",
            {
                "namespace": BYPASS_NAMESPACE,
                "key": key,
                "expected_version": version,
                "new": text.encode(),
            },
            f"{BYPASS_NAMESPACE}:{key}:{version}:{digest}",
        )
        return isinstance(answer, Mapping) and answer.get("swapped") is True


class ExpectedGrants:
    """The full content of requests that nothing else can compute again, written once."""

    @classmethod
    def of(cls, runtime: Any, graph: str, tenant: str) -> ExpectedGrants:
        return cls(ProcessKeyValues(runtime, graph, tenant).send)

    def __init__(self, send: Callable[..., Awaitable[Any]]) -> None:
        self._send = send

    async def write(self, lease_id: str, grant: Mapping[str, Any]) -> None:
        """Record ``grant`` before its lease is issued; another content is an error."""
        found = await self.read(lease_id)
        if found is None:
            await self._send(
                "KvCas",
                {
                    "namespace": EXPECTED_NAMESPACE,
                    "key": lease_id,
                    "expected_version": 0,
                    "new": json.dumps(dict(grant), sort_keys=True),
                },
                f"approval-expected:{lease_id}",
            )
            found = await self.read(lease_id)
        if found != dict(grant):
            raise ValueError("another request already uses this approval id")

    async def read(self, lease_id: str) -> dict[str, Any] | None:
        answer = await self._send(
            "KvGet", {"namespace": EXPECTED_NAMESPACE, "key": lease_id}
        )
        raw = answer.get("value") if isinstance(answer, Mapping) else None
        found = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        return dict(found) if isinstance(found, Mapping) else None


def _provider_of(config: Any) -> str:
    """The provider whose subjects may decide; empty without one."""
    return config.auth_idp_id if config.auth_jwt_issuer else ""


def _local_authority(
    directory: Any, records: Any, _config: Any, key: bytes | None
) -> ApprovalAuthority:
    # A decision without a shared key ends with the process, like the plan it is for.
    marked = key or secrets.token_bytes(32)
    return LocalApprovalAuthority(directory, records, key=marked)


def _directory_authority(
    directory: Any, records: Any, config: Any, _key: bytes | None
) -> ApprovalAuthority:
    return ApprovalAuthority(
        directory,
        records,
        provider=_provider_of(config),
        clients=approval_clients(config),
    )


def compose_approval_authority(
    runtime: Any,
    service_claims: Any,
    graph: str,
    *,
    admin: Any,
    config: Any,
    key: bytes | None = None,
) -> ApprovalAuthority | None:
    """The one authority of a host; ``None`` when no directory port is bound.

    ``key`` marks the decisions of an installation without sign-in.
    """
    if admin is None:
        return None
    directory = ProcessDirectory(admin, runtime, service_claims)
    records = ProcessDecisionRecords(runtime, graph)
    compose = {True: _local_authority, False: _directory_authority}
    chosen = compose[config.arbora_auth_mode == "none"]
    return chosen(directory, records, config, key)
