"""Fleet capability scopes: which scopes admit discover, delegate and manage callers (ARBORA-HOST-R038.9)."""

from __future__ import annotations

import collections.abc as _collections_abc
import logging
import typing as _typing
from types import MappingProxyType as _MappingProxyType

import fastmcp.exceptions as _fastmcp_exceptions

from arbora.core.fleet_errors import FleetScopeRequired
from arbora.fleet.protocol_compat import mcp_types_module

if _typing.TYPE_CHECKING:
    pass

logger = logging.getLogger("mcp_multiplexer")
_DELEGATE = "mcp:delegate"
#: The one right that a refusal names, where several would do.
_RIGHT_OF = _MappingProxyType({"discover": "mcp:discover", "manage": "mcp:admin"})
# The SOLE handle on the MCP protocol types in this module, for two reasons that
# both bite here. (1) MCP SDK v2 re-homed the whole `mcp.types` namespace into the
# standalone `mcp_types` distribution, so `import mcp.types` raises ImportError at
# module scope on an SDK v2 image — and this module is the fleet loader, so that
# takes every child server down with it. `mcp_types_module()` binds whichever the
# installed SDK ships. (2) `mcp` is also a common PARAMETER name in this file (see
# `_register_forwarder`), where it shadows the package outright; a `mcp_types.X`
# attribute chain there resolves against the parameter, not the SDK.
mcp_types = mcp_types_module()


def _stdio_capabilities() -> frozenset[str]:
    """Capabilities for a local stdio caller: the process's own verified
    actor context (the same context the serving host binds for every stdio
    tool call), read through its already-resolved effective capability set
    (``roles`` — role ∪ scope ∪ group-derived capabilities). An unbound or
    unauthenticated actor is refused exactly like an unauthenticated remote
    caller — stdio carries no implicit trust.
    """
    from arbora.security.actor_context import current_actor

    try:
        actor = current_actor()
    except Exception:
        logger.warning("_stdio_capabilities failed", exc_info=True)
        raise _fastmcp_exceptions.ToolError(
            "Authenticated local process context required"
        ) from None
    if actor.authenticated is not True:
        raise _fastmcp_exceptions.ToolError(
            "Authenticated local process context required"
        ) from None
    return frozenset(str(role).strip() for role in actor.roles if str(role).strip())


def _session_rights(session: _typing.Any) -> frozenset[str]:
    """The rights a verified session was given when its caller was named."""
    from arbora.security.anonymous import admitted_actor

    actor = session.actor
    if actor.authenticated is not True and not admitted_actor(actor):
        raise _fastmcp_exceptions.ToolError("Verified caller session required")
    session.ensure_authority_current()
    return frozenset(session.scopes)


def _request_capabilities() -> frozenset[str]:
    """The rights of the current caller, decided once and never read again.

    The door that verified the caller settled them in its session: what the store says of
    the person, narrowed by what the token names (``arbora.security.token_rights``). The
    pipeline and the gateway admit by that session, and so does this check. The token
    itself is not read here: without the store it would refuse a person whose token says
    nothing about rights. A request over the network without a session has no rights.
    """
    from arbora.security.session import current_session

    session = current_session()
    if session is not None:
        return _session_rights(session)
    try:
        from fastmcp.server.dependencies import get_http_request

        get_http_request()
    except RuntimeError:
        return _stdio_capabilities()
    except Exception:
        logger.warning("_request_capabilities failed", exc_info=True)
        raise _fastmcp_exceptions.ToolError(
            "Authenticated HTTP context required"
        ) from None
    raise _fastmcp_exceptions.ToolError("Verified caller session required")


def fleet_required_capabilities(kind: str) -> set[str]:
    """Capability alternatives for one bounded fleet operation kind.

    ``manage`` has no narrower fleet-specific scope, so an administrative
    grant is its exact requirement. ``discover`` and ``delegate`` each have
    their own dedicated fleet scope; a generic ``admin``/``kg:admin``/
    ``mcp:admin`` grant is a different capability entirely and is never
    accepted in its place — the exact fleet scope is always required.
    """
    administrative = {"admin", "kg:admin", "mcp:admin"}
    return {
        "discover": {"mcp:discover", "mcp:delegate"},
        "manage": administrative,
        "delegate": {"mcp:delegate"},
    }.get(kind, {"mcp:delegate"})


class FleetRightMissing(_fastmcp_exceptions.ToolError, FleetScopeRequired):
    """The refusal of this check: a tool error for a client, typed for the pipeline."""

    def __init__(self, sentence: str, missing: _collections_abc.Iterable[str]) -> None:
        self.missing = tuple(sorted(missing))
        super().__init__(
            f"SCOPE_REQUIRED: {sentence}. Missing: {', '.join(self.missing)}. "
            "Nothing was sent."
        )


def require_fleet_capability(kind: str, extra_scopes: list[str] | None = None) -> None:
    """Authorize fleet discovery/delegation for every transport, local stdio
    included: the exact same capability check applies regardless of how the
    caller connected.

    Raises:
        FleetRightMissing: the caller does not hold the right; nothing was sent.
    """
    held = _request_capabilities()
    if not held.intersection(fleet_required_capabilities(kind)):
        raise FleetRightMissing(
            f"MCP fleet {kind} capability required", [_RIGHT_OF.get(kind, _DELEGATE)]
        )
    if absent := set(extra_scopes or ()) - held:
        raise FleetRightMissing("Child MCP capability scope required", absent)
