"""Credential reads as ``security_audit`` events (ARBORA-OPS-R960.7).

The secrets client reports the key of each credential read to its registered observers; this
module registers the one that emits ``{action: secret_read}``. The event holds the key and never
the value.
"""

from __future__ import annotations

from arbora.observer.emit import ObserverKind, emit

__all__ = ["install", "secret_read"]


def secret_read(key: str) -> None:
    emit(
        ObserverKind.SECURITY_AUDIT,
        f"urn:arbora:secret:{key}",
        "allow",
        attrs={"action": "secret_read"},
    )


def install() -> None:
    """Register :func:`secret_read` with the secrets client; safe to call again."""
    from arbora.security.secrets import register_read_observer

    register_read_observer(secret_read)
