"""Capability binding: the core asks for a capability, a connector's declaration answers.

ARBORA-FLEET-R121. Product code never names a connector. It names a capability
("web.search", "host.hardware") and this module finds who provides it from what
each connector declared at ``connector://resources`` and onboarding captured:

    "capabilities": [
        {"id": "web.search", "tool": "web_search",
         "arguments": {"query": "q"},          # core argument name -> tool parameter
         "fixed": {"action": "membership"},    # constants the tool needs
         "ignore": ["cluster"],                # core arguments the tool does not take
         "json_into": "params_json"},          # send the rest as one JSON object text
        {"id": "venue.guide",
         "uri": "skill://x/SKILL.md"}          # a resource capability: uri, not tool
    ]

A provider's own ``priority`` orders several when the engine does not rank them.
A connector counts only once the engine admitted its pack (``deployed_pack``): an
unadmitted server's claim binds nothing. Several providers are ordered by the
caller's ranking (the engine's decision through the host ranking port); one
connector's malformed declaration costs only that connector. No provider is the
typed :class:`CapabilityUnavailable`, which names the capability and the fix.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

__all__ = [
    "CAPABILITIES_KEY",
    "Binding",
    "CapabilityBinder",
    "CapabilityUnavailable",
    "DeclarationSource",
    "Rank",
    "declared_value",
]

#: The key of ``connector://resources`` that carries a connector's capabilities.
CAPABILITIES_KEY = "capabilities"
_ID = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){0,5}\Z")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_MAX_ENTRIES = 256


class DeclarationSource(Protocol):
    """What the binder reads: the fleet's captured declarations (``Declarations``)."""

    def connectors(self) -> tuple[str, ...]: ...

    def declaration_of(self, connector: str) -> Mapping[str, Any] | None: ...

    def deployed_pack(self, connector: str) -> Any | None: ...


#: ``rank(capability, bindings)`` answers binding ids, best first (``Binding.id``).
Rank = Callable[[str, Sequence["Binding"]], Awaitable[Sequence[str]]]


class CapabilityUnavailable(LookupError):
    """No admitted connector declares the capability (typed, never a silent loss)."""

    code = "CAPABILITY_UNAVAILABLE"

    def __init__(self, capability: str, reason: str, **details: Any) -> None:
        self.capability = capability
        self.reason = reason
        self.details: dict[str, Any] = {
            "capability": capability,
            "reason": reason,
            "fix": (
                "register an admitted connector whose connector://resources "
                f"declares capability {capability!r}"
            ),
            **details,
        }
        super().__init__(f"{self.code}: {capability}: {reason}")


@dataclass(frozen=True, slots=True)
class Binding:
    """One connector tool that serves one capability."""

    capability: str
    server: str
    tool: str
    arguments: Mapping[str, str]
    fixed: Mapping[str, Any]
    #: The connector's own order among several providers; lower answers first
    #: whenever the engine's ranking does not decide.
    priority: int = 0
    #: Core argument names the tool does not take; they are dropped, not sent.
    ignore: frozenset[str] = frozenset()
    #: A tool parameter that takes the mapped core arguments as one JSON object text.
    json_into: str = ""
    #: The resource a resource capability reads (``tool`` is empty then).
    uri: str = ""

    @property
    def id(self) -> str:
        return f"{self.server}/{self.tool or self.uri}"

    def call_arguments(self, core: Mapping[str, Any]) -> dict[str, Any]:
        """The tool's arguments: core names renamed by the declaration, constants added.

        A renamed parameter written ``outer.inner`` nests the value one level.
        """
        arguments: dict[str, Any] = {**self.fixed}
        if self.json_into:
            packed = {
                self.arguments.get(name, name): value
                for name, value in core.items()
                if name not in self.ignore
            }
            arguments[self.json_into] = json.dumps(packed, default=str)
            return arguments
        for name, value in core.items():
            if name in self.ignore:
                continue
            target = self.arguments.get(name, name)
            outer, dot, inner = target.partition(".")
            if dot:
                nested = arguments.setdefault(outer, {})
                if isinstance(nested, dict):
                    nested[inner] = value
            else:
                arguments[target] = value
        return arguments


def _text_map(value: Any, *, values: bool) -> bool:
    """Whether ``value`` is an object of string keys (and string values when asked)."""
    return isinstance(value, Mapping) and all(
        isinstance(k, str) and (not values or isinstance(v, str))
        for k, v in value.items()
    )


def _names(value: Any, shape: re.Pattern[str]) -> bool:
    return value == "" or (isinstance(value, str) and bool(shape.fullmatch(value)))


def _shape_refusal(raw: Mapping[str, Any]) -> str | None:
    """Why the id, tool or uri of one declared entry is not well formed."""
    tool, uri, capability = raw.get("tool", ""), raw.get("uri", ""), raw.get("id")
    checks = (
        (
            isinstance(capability, str) and bool(_ID.fullmatch(capability)),
            "id is not a dotted lower-case capability id",
        ),
        (_names(tool, _NAME), "tool is not a tool name"),
        (
            isinstance(uri, str) and len(uri) <= 512 and bool(tool) != bool(uri),
            "an entry names exactly one of tool and uri",
        ),
    )
    return next((reason for ok, reason in checks if not ok), None)


def _option_refusal(raw: Mapping[str, Any]) -> str | None:
    """Why the arguments, constants, priority or packing of one entry are refused."""
    priority, ignore = raw.get("priority", 0), raw.get("ignore") or []
    checks = (
        (
            _text_map(raw.get("arguments") or {}, values=True),
            "arguments is not a name-to-name object",
        ),
        (_text_map(raw.get("fixed") or {}, values=False), "fixed is not an object"),
        (
            isinstance(priority, int) and not isinstance(priority, bool),
            "priority is not an integer",
        ),
        (
            isinstance(ignore, list) and all(isinstance(n, str) for n in ignore),
            "ignore is not a list of argument names",
        ),
        (_names(raw.get("json_into", ""), _NAME), "json_into is not a parameter name"),
    )
    return next((reason for ok, reason in checks if not ok), None)


def _refusal(raw: Mapping[str, Any]) -> str | None:
    """Why one declared entry is not well formed, or ``None`` when it is."""
    return _shape_refusal(raw) or _option_refusal(raw)


def _entry(server: str, raw: Any) -> Binding | str:
    """One declared entry as a binding, or the reason it is refused."""
    if not isinstance(raw, Mapping):
        return "entry is not an object"
    reason = _refusal(raw)
    if reason is not None:
        return reason
    return Binding(
        raw["id"],
        server,
        raw.get("tool", ""),
        dict(raw.get("arguments") or {}),
        dict(raw.get("fixed") or {}),
        raw.get("priority", 0),
        frozenset(raw.get("ignore") or []),
        raw.get("json_into", ""),
        raw.get("uri", ""),
    )


def _declared_entries(source: DeclarationSource, server: str) -> list[Binding | str]:
    """Each declared entry of one connector, as a binding or its refusal reason."""
    entries = (source.declaration_of(server) or {}).get(CAPABILITIES_KEY)
    if not isinstance(entries, list):
        return []
    return [_entry(server, raw) for raw in entries[:_MAX_ENTRIES]]


def declared_value(
    declarations: DeclarationSource | None, connector: str, key: str
) -> Any | None:
    """One top-level key of a connector's captured declaration, when it was admitted."""
    if declarations is None or declarations.deployed_pack(connector) is None:
        return None
    return (declarations.declaration_of(connector) or {}).get(key)


class CapabilityBinder:
    """Resolve capabilities over one fleet's captured, admitted declarations."""

    __slots__ = ("_declarations",)

    def __init__(self, declarations: DeclarationSource | None) -> None:
        self._declarations = declarations

    def _scan(
        self, capability: str
    ) -> tuple[list[Binding], list[str], list[dict[str, str]]]:
        """The providers, the unadmitted claimants, and the refused entries."""
        found: list[Binding] = []
        claimants: list[Binding] = []
        refused: list[dict[str, str]] = []
        source = self._declarations
        if source is None:
            return found, [], refused
        for server in sorted(source.connectors()):
            admitted = source.deployed_pack(server) is not None
            for parsed in _declared_entries(source, server):
                if isinstance(parsed, str):
                    refused.append({"server": server, "reason": parsed})
                elif parsed.capability == capability:
                    (found if admitted else claimants).append(parsed)
        return found, sorted({b.server for b in claimants}), refused

    def providers(self, capability: str) -> tuple[Binding, ...]:
        """Every admitted connector tool that serves ``capability``, by server."""
        return tuple(self._scan(capability)[0])

    def require(self, capability: str) -> tuple[Binding, ...]:
        """The providers, or the typed refusal that says why there is none."""
        found, unadmitted, refused = self._scan(capability)
        if found:
            return tuple(found)
        source = self._declarations
        if source is None or not source.connectors():
            raise CapabilityUnavailable(capability, "NO_DECLARATIONS_CAPTURED")
        details: dict[str, Any] = {}
        if unadmitted:
            details["declared_by_unadmitted"] = unadmitted
        if refused:
            details["refused_declarations"] = refused[:16]
        raise CapabilityUnavailable(
            capability,
            "PACK_NOT_ADMITTED" if unadmitted else "NO_PROVIDER",
            **details,
        )

    async def ordered(
        self,
        capability: str,
        rank: Rank | None = None,
        *,
        exclude: Sequence[str] = (),
    ) -> list[Binding]:
        """The providers best first, without the servers in ``exclude``."""
        found = sorted(
            (b for b in self.require(capability) if b.server not in exclude),
            key=lambda b: (b.priority, b.server),
        )
        if not found:
            raise CapabilityUnavailable(
                capability, "NO_OTHER_PROVIDER", excluded=sorted(exclude)
            )
        if len(found) > 1 and rank is not None:
            order = list(await rank(capability, tuple(found)))
            position = {binding_id: n for n, binding_id in enumerate(order)}
            found.sort(key=lambda b: position.get(b.id, len(order)))
        return found

    async def choose(
        self,
        capability: str,
        rank: Rank | None = None,
        *,
        exclude: Sequence[str] = (),
    ) -> Binding:
        """The best provider of ``capability``."""
        return (await self.ordered(capability, rank, exclude=exclude))[0]
