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
from arbora.fleet.declared_addresses import same_place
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
    "policy_for_launch",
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
    #: Whether the target is spelled as its registration; else it gets no credential.
    as_registered: bool = True

    @property
    def sends_arbora_credentials(self) -> bool:
        """Only a connector that is switched on receives an arbora credential."""
        return all((self.as_registered, self._switched_on(ServerClass.CONNECTOR)))

    @property
    def callable(self) -> bool:
        return self._switched_on(ServerClass.CONNECTOR, ServerClass.EXTERNAL)

    def _switched_on(self, *classes: ServerClass) -> bool:
        """One of these classes, and not switched off by a person or a missing record."""
        desired = "enabled" if self.registration is None else self.registration.desired
        return self.server_class in classes and desired == "enabled"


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
    return ConnectionPolicy(ServerClass(registration.kind), registration)


def policy_for_url(url: str) -> ConnectionPolicy:
    """The class of the server a bare URL names, before any connection.

    A URL carries the service credential only when the registry holds that URL
    as a connector; a URL the registry does not hold is pending. arbora's own
    door is no exception: a run calls it as itself, never as the service. Another
    spelling of a registered address names the same server with the same rules, and gets
    no credential. One that fits several servers is not callable.
    """
    view = registry_view()
    if view is None:
        return ConnectionPolicy(ServerClass.CONNECTOR)
    if not view.loaded:
        return ConnectionPolicy(ServerClass.PENDING)
    return _policy_at(url, [item for item in view.snapshot() if item.url])


def _policy_at(url: str, known: list[ServerRegistration]) -> ConnectionPolicy:
    """The class of the one registration at this address, by its text or by its place."""
    wanted = str(url).rstrip("/")
    exact = [item for item in known if item.url.rstrip("/") == wanted]
    if exact:
        return ConnectionPolicy(ServerClass(exact[0].kind), exact[0])
    return _spelled_otherwise([item for item in known if same_place(url, item.url)])


def _spelled_otherwise(found: list[ServerRegistration]) -> ConnectionPolicy:
    """The class of a server that was found, but not by the text of its registration."""
    if not found:
        return ConnectionPolicy(ServerClass.PENDING)
    kind = ServerClass(found[0].kind) if len(found) == 1 else ServerClass.PENDING
    return ConnectionPolicy(kind, found[0], as_registered=False)


def policy_for_launch(command: str, args: Iterable[Any]) -> ConnectionPolicy:
    """The class of the server that a command starts; one nobody registered may start."""
    view = registry_view()
    launched = (command, tuple(map(str, args)))
    held = view.snapshot() if view is not None and view.loaded else ()
    found = [r for r in held if r.command and (r.command, tuple(r.args)) == launched]
    if not found:
        return ConnectionPolicy(ServerClass.CONNECTOR)
    return _spelled_otherwise(found)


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


def call_needs_approval(server: str, tool: str, arguments: Any = None) -> bool:
    """:func:`tool_needs_approval` for the server's current registration.

    A tool of a connector whose release is not proven yet needs one when it is
    destructive, admin or undeclared. A reviewed stop needs none there; only a caller that
    says the ``arguments`` can make one (ARBORA-OPS-R918.29).
    """
    from arbora.fleet.release_proof import asks_until_proven

    registration = policy_for(server).registration
    if registration is None or registration.kind != "external":
        return all(
            (not _is_told_stop(tool, arguments), asks_until_proven(server, tool))
        )
    return tool_needs_approval(registration, tool)


def _is_told_stop(tool: str, arguments: Any) -> bool:
    from arbora.api.domain.finance.released_money_tools import is_stop

    return arguments is not None and is_stop(tool, arguments)


def mark_description(server: str, description: str) -> str:
    """The description of an external definition, marked with its origin."""
    return f"[external:{server}] {description}".strip()


def mark_result(server: str, result: Any) -> Any:
    """Mark a tool result as untrusted content from one external server.

    The mark is metadata on the result; the content is not rewritten. Nothing
    in arbora writes it to the graph except as attributed, untrusted evidence.
    """
    mark = {"class": "external", "server": server, "trust": "untrusted"}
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
