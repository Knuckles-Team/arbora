"""Typed model for the loopback bootstrap principal (ARBORA-IDENTITY-R004).

The typed model and its construction validation. The Host and Origin checks
live in ``arbora.security.anonymous.validate_request`` and the unsecured-mode
indicator in ``arbora.security.anonymous.indicator``.
"""

from __future__ import annotations

from dataclasses import dataclass

from arbora.security.anonymous import loopback

from .engine import IdentityUnavailable


@dataclass(frozen=True, slots=True)
class LoopbackBootstrapPrincipal:
    """The unauthenticated-mode principal, refused outside a loopback bind.

    ``bind_host`` is the socket's actual bind address, not a client-supplied
    header. It must be a literal loopback address, the same check
    ``arbora.security.anonymous.validate_startup`` applies to the listener.
    A non-loopback bind is always refused: no exposure acknowledgment or other
    setting admits one.
    """

    bind_host: str

    def __post_init__(self) -> None:
        if not isinstance(self.bind_host, str) or not self.bind_host:
            raise IdentityUnavailable("bootstrap principal requires a bind host")
        if not loopback(self.bind_host):
            raise IdentityUnavailable(
                "bootstrap principal requires a literal loopback bind host"
            )
