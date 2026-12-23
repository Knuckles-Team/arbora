"""The address at which the web interface's host reaches the arbora that serves it."""

# Row: ARBORA-IDENTITY-R009.3
from __future__ import annotations

import ipaddress

from arbora.core.environment import default_env

#: Where the web interface's host sends a chat message.
API_URL_ENV = "ARBORA_API_URL"


def own_api_url(host: str, port: int, *, tls: bool = False) -> str:
    """Arbora's own API as a caller on this machine reaches it."""
    scheme = "https" if tls else "http"
    bare = host.strip("[]") or "127.0.0.1"
    try:
        address = ipaddress.ip_address(bare)
    except ValueError:
        return f"{scheme}://{bare}:{port}/api/v1"
    if address.is_unspecified:
        return f"{scheme}://127.0.0.1:{port}/api/v1"
    shown = f"[{address}]" if address.version == 6 else str(address)
    return f"{scheme}://{shown}:{port}/api/v1"


def announce_own_address(host: str, port: int, *, tls: bool = False) -> None:
    """Tell the web interface where this arbora listens; a configured address stays."""
    default_env(API_URL_ENV, own_api_url(host, port, tls=tls))
