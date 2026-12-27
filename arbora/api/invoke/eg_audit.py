"""Adapter for the public EG AuditAppend contract; no effect journal substitute."""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from typing import Any

from arbora.api.invoke.audit_evidence import REFUSED, RESULT_KEYS
from arbora.api.invoke.executor import ClientFactory
from arbora.api.invoke.steps import RequestCaller
from arbora.api.registry import AuditClass
from arbora.core.claims import claim_values

_REQUEST_ID = re.compile(r"[A-Za-z0-9._:/-]{1,128}\Z")
#: The doors of arbora whose acts the audit takes.
_SURFACES = frozenset({"mcp", "http", "a2a", "console", "chat"})
_DIGEST = re.compile(r"[0-9a-fA-F]{64}\Z")


_UNSAFE = re.compile(r"[|;\x00-\x1f\x7f]")
#: The engine bound on one evidence entry: 16 keys, values of at most 256 bytes.
_MAX_VALUE = 256


@dataclass(frozen=True, slots=True)
class ProcessAudit:
    """The engine client with which arbora itself writes the audit (ARBORA-OPS-R036).

    The engine takes an audit entry from a service only, so a person or an agent never
    writes one. Only the entry is sent with this identity: the operation goes on with
    the authority of its caller, and the entry names that caller (``actor_facts``).
    """

    client_factory: ClientFactory
    claims: Callable[[str], Mapping[str, Any]]

    @asynccontextmanager
    async def client(self, tenant: str) -> AsyncIterator[Any]:
        from arbora.security.anonymous import client_scope

        client = await self.client_factory(tenant)
        if not callable(getattr(client, "use_verified_context", None)):
            raise RuntimeError("EG audit client is unavailable")
        with client_scope(client, claim_values(self.claims(tenant))):
            yield client


def actor_facts(caller: RequestCaller, run_id: str = "") -> dict[str, str]:
    """Who acted, for an entry that the process writes (ARBORA-OPS-R036.1).

    Each fact comes from the verified caller, never from the request. ``run_id`` is the
    id that arbora gave the run. A fact that the engine can not store refuses the entry:
    a changed name would be the name of somebody else.
    """
    actor = getattr(getattr(caller, "session", None), "actor", None)
    agent = str(caller.engine_claims.get("agent_id") or "")
    facts = {
        "actor": caller.principal,
        "actor_kind": caller.principal_kind,
        "actor_credential": caller.credential_kind,
        "actor_client": str(getattr(actor, "client", "") or ""),
        "actor_agent": agent if agent != caller.principal else "",
        "run_id": run_id,
    }
    for name, value in facts.items():
        if _UNSAFE.search(value) or len(value.encode()) > _MAX_VALUE:
            raise ValueError(f"audit {name} can not be recorded")
    return {name: value for name, value in facts.items() if value}


@dataclass(frozen=True, slots=True)
class EgAuditAdapter:
    """Write as the process, name the caller, and validate the reservation/outcome link.

    The provider owns audit scope checks. Startup admission must qualify the
    installed provider; method presence alone is not durable-authority evidence.
    """

    process: ProcessAudit

    @staticmethod
    def require_contract() -> None:
        try:
            from medulla.client import AdminClient
        except ImportError as exc:
            raise ValueError("EG audit contract is unavailable") from exc
        method = getattr(AdminClient, "audit_append", None)
        required = {
            "op",
            "surface",
            "params_sha256",
            "status",
            "request_id",
            "audit_class",
            "evidence",
        }
        if (
            not callable(method)
            or not required <= inspect.signature(method).parameters.keys()
        ):
            raise ValueError("EG audit contract is unavailable")

    @staticmethod
    def _request_id(event: Mapping[str, str], caller: RequestCaller) -> str:
        # AuditAppend binds surface into its fingerprint. Keep its reservation
        # distinct per surface while the effect owner's key remains shared. Every
        # entry has the process as its writer, so the caller is part of the id too:
        # two people may choose the same request id.
        parts = [
            caller.tenant,
            caller.principal,
            caller.request_id,
            event.get("surface", ""),
        ]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    @staticmethod
    def _fields(event: Mapping[str, str], caller: RequestCaller) -> dict[str, str]:
        if (
            event.get("tenant") != caller.tenant
            or event.get("principal") != caller.principal
        ):
            raise ValueError("audit identity mismatch")
        digest = event.get("plan_digest", "")
        if _DIGEST.fullmatch(digest) is None:
            raise ValueError("invalid audit params digest")
        op, surface = event.get("op", ""), event.get("surface", "")
        if not op or len(op) > 128 or surface not in _SURFACES:
            raise ValueError("invalid audit operation")
        if (
            event.get("request_id") != caller.request_id
            or _REQUEST_ID.fullmatch(caller.request_id) is None
        ):
            raise ValueError("audit request identity mismatch")
        return {"op": op, "surface": surface, "params_sha256": digest}

    #: The event keys that are evidence (identifiers and counts, never text).
    EVIDENCE_KEYS = (
        "screen_verdict",
        "finding_classes",
        "rule_ids",
        "redaction_count",
        "hooks",
        "action_class",
        "client",
        "standing_authorization",
        # When an agent run needed no question for this write (ARBORA-OPS-R867.14).
        "free_in_run",
        "subject",
        "subject_session",
        "confirmed_by",
        "confirmation",
        #: The mark of a connector whose release is not proven (ARBORA-FLEET-R101.27).
        "release",
        #: Why an act was refused that never began (ARBORA-OPS-R036.5).
        "refusal",
        #: ``absent`` for a call that its connector judged by itself (ARBORA-OPS-R867.6).
        "approval",
        #: Which chat account a person connected (ARBORA-MESSAGING-R007.3).
        "platform",
        "link",
    )
    #: What an event holds beside its evidence: the fields of the entry itself, and what
    #: other records keep. Any other key refuses the entry, so no evidence is lost unseen.
    KNOWN_KEYS = (
        frozenset(EVIDENCE_KEYS)
        | RESULT_KEYS
        | {
            "op",
            "surface",
            "principal",
            "tenant",
            "plan_digest",
            "result_status",
            "request_id",
            "audit_ref",
            "run_id",
            "trace_id",
            "session_id",
            # The action class names the same server and tool.
            "target",
            "owner",
        }
    )

    @classmethod
    def _require_declared(cls, event: Mapping[str, str]) -> None:
        if unknown := event.keys() - cls.KNOWN_KEYS:
            raise ValueError(f"undeclared audit evidence: {', '.join(sorted(unknown))}")

    @classmethod
    def _evidence(cls, event: Mapping[str, str]) -> dict[str, str]:
        """Forward the screening and hook evidence in the engine's bounds.

        ARBORA-OPS-R042.5, R009.9: the engine stores ``evidence`` (identifiers
        and counts) in the chain entry. Evidence the caller supplied is never
        silently dropped: a key that nobody declared refuses the entry.
        """
        cls._require_declared(event)
        return {
            key: _UNSAFE.sub(",", event[key])
            .encode()[:_MAX_VALUE]
            .decode(errors="ignore")
            for key in cls.EVIDENCE_KEYS
            if key in event
        }

    async def _append(
        self,
        event: Mapping[str, str],
        audit_class: AuditClass,
        caller: RequestCaller,
        *,
        status: str,
        request_id: str,
    ) -> Mapping[str, Any]:
        fields = self._fields(event, caller)
        if audit_class not in (AuditClass.EVENT, AuditClass.IDENTITY_CHAIN):
            raise ValueError("mutation audit class absent")
        actor = actor_facts(caller, event.get("run_id", ""))
        async with self.process.client(caller.tenant) as client:
            append = getattr(getattr(client, "admin", None), "audit_append", None)
            if not callable(append):
                raise RuntimeError("EG audit client is unavailable")
            receipt = await append(
                **fields,
                evidence={**self._evidence(event), **actor},
                status=status,
                request_id=request_id,
                audit_class=audit_class.value,
            )
        # EG records the entry on the graph the audit client is bound to; a
        # client bound to no named graph audits on the tenant's own.
        graph = getattr(client, "graph_name", None) or getattr(
            client, "_graph_name", None
        )
        _check_receipt(
            receipt, graph if isinstance(graph, str) else caller.tenant, status
        )
        return receipt

    async def preflight(
        self, event: Mapping[str, str], audit_class: AuditClass, caller: RequestCaller
    ) -> str:
        named, seq = await self._reserve(
            self._request_id(event, caller),
            partial(self._append, event, audit_class, caller, status="reserved"),
        )
        return json.dumps([named, seq], separators=(",", ":"))

    @staticmethod
    async def _reserve(
        named: str, append: Callable[..., Awaitable[Mapping[str, Any]]]
    ) -> tuple[str, int]:
        """Reserve the entry of this attempt; a repeat never takes over one that ended.

        The end of an entry stands. A call that was refused for a moment and then sent
        again with its key would find the refusal there, and its own end no place.
        """
        receipt = await append(request_id=named)
        if receipt["outcome_seq"] is not None:
            named = _name_of_attempt(named)
            receipt = await append(request_id=named)
        return named, receipt["reservation_seq"]

    def _reservation(
        self, event: Mapping[str, str], caller: RequestCaller
    ) -> tuple[str, int]:
        try:
            reference = json.loads(event.get("audit_ref", ""))
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid audit reservation reference") from exc
        if (
            not isinstance(reference, list)
            or len(reference) != 2
            or not _is_of_call(reference[0], self._request_id(event, caller))
            or not _sequence(reference[1])
        ):
            raise ValueError("invalid audit reservation reference")
        return str(reference[0]), int(reference[1])

    async def write(
        self, event: Mapping[str, str], audit_class: AuditClass, caller: RequestCaller
    ) -> None:
        named, reservation_seq = self._reservation(event, caller)
        code = event.get("result_status", "")
        # AuditAppend has no uncertain terminal phase. Keep its reservation
        # unresolved for reconciliation; do not manufacture a definite error.
        if code in {"INDETERMINATE", "TIMEOUT"}:
            return
        receipt = await self._append(
            event,
            audit_class,
            caller,
            status=_outcome_status(code),
            request_id=named,
        )
        if receipt["reservation_seq"] != reservation_seq:
            raise RuntimeError("EG audit outcome links a different reservation")


_DENIED_CODES = frozenset(
    {
        "POLICY_DENIED",
        "SUBJECT_ACCESS_DENIED",
        "PRINCIPAL_NOT_ALLOWED",
        "UNAUTHENTICATED",
        "SCOPE_REQUIRED",
        REFUSED,
    }
)


#: The answer of a call that did its work, and the states of a run that has not failed.
_OK_STATES = frozenset(
    {"ok", "submitted", "working", "completed", "input-required", "auth-required"}
)


def _outcome_status(code: str) -> str:
    state = code.lower().removeprefix("task_state_").replace("_", "-")
    if state in _OK_STATES:
        return "ok"
    return "denied" if code in _DENIED_CODES else "error"


#: How much of the name of an entry says which call it is; the rest names the attempt.
_CALL_CHARS = 32


def _name_of_attempt(named: str) -> str:
    """The name of a further entry of the call whose first entry is ``named``."""
    return named[:_CALL_CHARS] + secrets.token_hex(16)


def _is_of_call(name: Any, named: str) -> bool:
    """Whether ``name`` is an entry of the call whose first entry is ``named``."""
    if not isinstance(name, str) or _DIGEST.fullmatch(name) is None:
        return False
    return name[:_CALL_CHARS] == named[:_CALL_CHARS]


def _sequence(value: Any) -> bool:
    return type(value) is int and value >= 0


def _outcome_linked(receipt: Mapping[str, Any]) -> bool:
    if "outcome_seq" not in receipt:
        return False
    outcome = receipt["outcome_seq"]
    return outcome is None or (
        type(outcome) is int and outcome >= receipt["reservation_seq"]
    )


def _check_receipt(receipt: Any, graph: str, status: str) -> None:
    """Validate the provider receipt and its reservation/outcome phase link."""
    if not isinstance(receipt, Mapping) or receipt.get("graph") != graph:
        raise RuntimeError("EG audit receipt graph is invalid")
    if not all(_sequence(receipt.get(name)) for name in ("seq", "reservation_seq")):
        raise RuntimeError("EG audit receipt sequence is invalid")
    if not _outcome_linked(receipt):
        raise RuntimeError("EG audit outcome link is invalid")
    if (
        not isinstance(receipt.get("replayed"), bool)
        or _DIGEST.fullmatch(str(receipt.get("entry_sha256", ""))) is None
    ):
        raise RuntimeError("EG audit receipt is invalid")
    expected = (
        receipt["reservation_seq"] if status == "reserved" else receipt["outcome_seq"]
    )
    if receipt["seq"] != expected:
        raise RuntimeError("EG audit receipt phase mismatch")
