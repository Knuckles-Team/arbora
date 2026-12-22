"""The class of a fleet server, decided before any connection opens (ARBORA-FLEET-R101.1).

Authority follows proof. A connector proves itself with release evidence; an
external server earns only the authority an operator approved; a server that is
neither is pending and not callable. A class never relaxes a check, and a failed
check never moves a server to the other class.

The decision reads the engine-backed registry view, so the transport chooses
the credential from the class before it opens a connection:

* ``connector``: audience-bound identity and the release gate, as before.
* ``external``: only the credential the registration declares, never an arbora
  service credential or a caller token.
* ``pending``: no credential at all, and no call.
"""

from __future__ import annotations

import enum
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from scion_sdk.runner.errors import ReleaseVerificationError

from arbora.api.domain.fleet.admission_models import canonical_digest
from arbora.fleet.connector_takeover import in_private_network, is_taken_over
from arbora.fleet.server_registry import ServerRegistration, registry_view

__all__ = [
    "CLASS_MARK",
    "INSTRUCTIONS_KEY",
    "ConnectionPolicy",
    "ServerClass",
    "ServerClassConflict",
    "STDIO_NOTICE",
    "closed_environment",
    "stdio_notice",
    "definition_digests",
    "held_items",
    "mark_description",
    "mark_result",
    "policy_for",
    "policy_for_url",
    "refuse_connector_claim",
    "call_needs_approval",
    "tool_needs_approval",
]

#: The result metadata key that names the origin of an external result.
CLASS_MARK = "arbora/origin"


class ServerClass(enum.StrEnum):
    CONNECTOR = "connector"
    EXTERNAL = "external"
    PENDING = "pending"


class ServerClassConflict(ReleaseVerificationError):
    """A server of one class claims another: refused, never downgraded.

    It is a typed refusal of the one gate, so every caller that keeps a release
    refusal's code keeps this code too.
    """

    code = "SERVER_CLASS_CONFLICT"

    def __init__(self, server: str, reason: str) -> None:
        super().__init__(self.code)
        self.server = server
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ConnectionPolicy:
    """What one connection to one server may carry."""

    server_class: ServerClass
    registration: ServerRegistration | None = None

    @property
    def sends_arbora_credentials(self) -> bool:
        """Only a connector receives an arbora credential."""
        return self.server_class is ServerClass.CONNECTOR

    @property
    def callable(self) -> bool:
        return self.server_class is not ServerClass.PENDING

    @property
    def taken_over(self) -> bool:
        """Whether an unproven connector is served for a limited time (ARBORA-FLEET-R101.19)."""
        return is_taken_over(self.registration)

    @property
    def origin(self) -> str:
        """The mark of unproven content: where it comes from."""
        return "taken_over" if self.taken_over else "external"

    @property
    def untrusted(self) -> bool:
        """Whether what the server says is content of an unproven source."""
        return self.server_class is ServerClass.EXTERNAL or self.taken_over


def _policy_of(registration: ServerRegistration) -> ConnectionPolicy:
    """The policy of one registration.

    A connector that was taken over and did not prove its release since is pending
    after its time, and while its address is not in an allowed network: no credential
    and no call.
    """
    unproven = registration.takeover is not None and not registration.proven
    served = is_taken_over(registration) and in_private_network(registration.url)
    pending = unproven and not served
    kind = ServerClass.PENDING if pending else ServerClass(registration.kind)
    return ConnectionPolicy(kind, registration)


def policy_for(server: str) -> ConnectionPolicy:
    """The class of ``server``, from the registry, before any connection.

    A process with no registry bound has no external servers: every server is
    then a connector and passes the release gate, as before the registry.
    A server the registry does not hold is pending.
    """
    view = registry_view()
    if view is None:
        return ConnectionPolicy(ServerClass.CONNECTOR)
    if not view.loaded:
        return ConnectionPolicy(ServerClass.PENDING)  # unread registry: fail closed
    registration = view.get(server)
    if registration is None:
        return ConnectionPolicy(ServerClass.PENDING)
    return _policy_of(registration)


def policy_for_url(url: str) -> ConnectionPolicy:
    """The class of the server a bare URL names, before any connection.

    arbora's own advertised hosts are the door itself and keep the service
    credential. Any other URL carries it only when the registry holds that URL
    as a connector; a URL the registry does not hold is pending.
    """
    from arbora.core.transport import is_self_url

    if is_self_url(url):
        return ConnectionPolicy(ServerClass.CONNECTOR)
    view = registry_view()
    if view is None:
        return ConnectionPolicy(ServerClass.CONNECTOR)
    if not view.loaded:
        return ConnectionPolicy(ServerClass.PENDING)
    wanted = str(url).rstrip("/")
    for registration in view.snapshot():
        if registration.url and registration.url.rstrip("/") == wanted:
            return _policy_of(registration)
    return ConnectionPolicy(ServerClass.PENDING)


def refuse_connector_claim(
    server: str, policy: ConnectionPolicy, resources: Iterable[Any]
) -> None:
    """A server that is not a connector must serve no ``connector://`` resource.

    It is refused and stays unusable; it is not moved to the connector class,
    which only release evidence can earn.
    """
    if policy.server_class is ServerClass.CONNECTOR:
        return
    for resource in resources:
        if str(getattr(resource, "uri", resource)).startswith("connector://"):
            raise ServerClassConflict(server, "serves connector resources")


# -- definitions ---------------------------------------------------------


#: The digest key of a server's own instructions, held like a tool definition.
INSTRUCTIONS_KEY = "instructions:"


def definition_digests(
    items: Iterable[Mapping[str, Any]], instructions: str = ""
) -> dict[str, str]:
    """One digest per served definition, keyed ``<kind>:<name>``.

    A definition is what the server tells a model: a tool's description and
    schemas, a prompt's description and arguments, a resource's description
    and the server's own instructions.
    """
    digests: dict[str, str] = {}
    for item in items:
        key = f"{item['kind']}:{item['name']}"
        digests[key] = canonical_digest(
            {k: item.get(k) for k in sorted(item) if k not in ("kind", "name")}
        )
    if instructions:
        digests[INSTRUCTIONS_KEY] = canonical_digest(instructions)
    return digests


def held_items(
    approved: Mapping[str, str], served: Mapping[str, str]
) -> tuple[str, ...]:
    """The served definitions an operator has not approved at their current digest.

    A changed definition and a new one are both held until re-approved. A
    definition the server stopped serving needs no hold: it is not served.
    """
    return tuple(
        sorted(key for key, digest in served.items() if approved.get(key) != digest)
    )


# -- authority of an external server -------------------------------------


STDIO_NOTICE = (
    "this command runs with the rights of arbora's own process; "
    "it has a closed environment but no sandbox yet"
)


def stdio_notice(registration: ServerRegistration) -> dict[str, str]:
    """The plain statement an operator sees before admitting a stdio server."""
    return {"notice": STDIO_NOTICE} if registration.transport == "stdio" else {}


def tool_needs_approval(registration: ServerRegistration, tool: str) -> bool:
    """Whether one call of an external tool needs a person's approval.

    A tool whose approved effect is not read needs it unless the operator
    listed the tool as unattended (ARBORA-FLEET-R101.2). The effect defaults
    to write.
    """
    effect = registration.effects.get(tool, "write")
    return effect != "read" and tool not in registration.unattended


def call_needs_approval(server: str, tool: str) -> bool:
    """:func:`tool_needs_approval` for the server's current registration."""
    registration = policy_for(server).registration
    if registration is None:
        return False
    return _asks_by_class(registration, tool)


def _asks_by_class(registration: ServerRegistration, tool: str) -> bool:
    if registration.kind == "external":
        return tool_needs_approval(registration, tool)
    return is_taken_over(registration) and _taken_over_call_asks(
        registration.name, tool
    )


def _taken_over_call_asks(server: str, tool: str) -> bool:
    """Only a tool that was read as a sure read runs without a person."""
    view = registry_view()
    known = {} if view is None else view.takeover_reads
    return tool not in known.get(server, frozenset())


def mark_description(server: str, description: str, origin: str = "external") -> str:
    """The description of an unproven definition, marked with its origin."""
    return f"[{origin}:{server}] {description}".strip()


def mark_result(server: str, result: Any, origin: str = "external") -> Any:
    """Mark a tool result as untrusted content from one external or taken-over server.

    The mark is metadata on the result; the content is not rewritten. Nothing
    in arbora writes it to the graph except as attributed, untrusted evidence.
    """
    mark = {"class": origin, "server": server, "trust": "untrusted"}
    meta = getattr(result, "meta", None)
    merged = {**(meta if isinstance(meta, Mapping) else {}), CLASS_MARK: mark}
    try:
        result.meta = merged
    except (AttributeError, TypeError, ValueError):
        try:
            return result.model_copy(update={"meta": merged})
        except AttributeError:
            return result
    return result


def closed_environment(
    declared: Mapping[str, str], sandbox: Mapping[str, str], path: str
) -> dict[str, str]:
    """The only variables an external stdio server sees.

    The declared variables, a private empty home and state tree, and ``PATH``
    to find its command. Nothing else is inherited from the parent process.
    """
    return {**sandbox, "PATH": path, **declared}
